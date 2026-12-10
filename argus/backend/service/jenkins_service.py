import asyncio
import re
import requests
from typing import Any, NotRequired, TypedDict
from uuid import UUID
import xml.etree.ElementTree as ET
import jenkins
import logging


from argus.backend.error_handlers import DataValidationError
from argus.backend.models.web import ArgusGroup, ArgusRelease, ArgusTest, User
from argus.backend.util.config import Config

LOGGER = logging.getLogger(__name__)
GITHUB_REPO_RE = r"(?P<http>^https?:\/\/(www\.)?github\.com\/(?P<user>[\w\d\-]+)\/(?P<repo>[\w\d\-]+)(\.git)?$)|(?P<ssh>git@github\.com:(?P<ssh_user>[\w\d\-]+)\/(?P<ssh_repo>[\w\d\-]+)(\.git)?)"

# The mutually-exclusive Scylla "version source" families for scylla-cluster-tests
# jobs, mirroring the SCTParameterWizard front-end. Exactly one family must carry
# a non-empty value for a build to start correctly. The image family groups the
# per-backend image parameters (only one is ever relevant for a given backend).
SCT_VERSION_SOURCE_FAMILIES: dict[str, list[str]] = {
    "scylla_version": ["scylla_version"],
    "scylla_repo": ["scylla_repo"],
    "scylla_image": ["scylla_ami_id", "gce_image_db", "azure_image_db", "oci_image_db"],
    "rolling_upgrade": ["new_scylla_repo"],
    "scylla_byo": ["byo_scylla_repo"],
    "unified_package": ["unified_package"],
}
# Families that install Scylla on top of the image, so the image is their base OS rather than a second source.
SCT_ON_BASE_IMAGE = ("rolling_upgrade", "unified_package")


class Parameter(TypedDict):
    _class: str
    name: str
    description: str
    value: Any
    choices: NotRequired[list[str]]


class JenkinsServiceError(Exception):
    pass


class JenkinsService:
    RESERVED_PARAMETER_NAME = "requested_by_user"
    # Choice parameters that must default to an explicit "unset" (empty) value
    # instead of silently selecting the first option from the Jenkins job.
    OPTIONAL_CHOICE_PARAMETERS = frozenset({"billing_project"})

    SETTINGS_CONFIG_MAP = {
        "scylla-cluster-tests": {
            "gitRepo": "*//scm/userRemoteConfigs/hudson.plugins.git.UserRemoteConfig/url",
            "gitBranch": "*//scm/branches/hudson.plugins.git.BranchSpec/name",
            "pipelineFile": "*//scriptPath",
        },
        "driver-matrix-tests": {
            "gitRepo": "*//scm/userRemoteConfigs/hudson.plugins.git.UserRemoteConfig/url",
            "gitBranch": "*//scm/branches/hudson.plugins.git.BranchSpec/name",
            "pipelineFile": "*//scriptPath",
        },
        "sirenada": {
            "gitRepo": "*//scm/userRemoteConfigs/hudson.plugins.git.UserRemoteConfig/url",
            "gitBranch": "*//scm/branches/hudson.plugins.git.BranchSpec/name",
            "pipelineFile": "*//scriptPath",
        }
    }

    def __init__(self, timeout: float = jenkins.DEFAULT_TIMEOUT) -> None:
        config = Config.load_yaml_config()
        self._jenkins = jenkins.Jenkins(url=config["JENKINS_URL"],
                                        username=config["JENKINS_USER"],
                                        password=config["JENKINS_API_TOKEN"],
                                        timeout=timeout)

    @staticmethod
    def _extract_choice_parameters(config: ET.Element) -> dict[str, list[str]]:
        """Map each ChoiceParameterDefinition name to its list of choices.

        Handles both the nested ArrayList form
        (<choices class="..."><a><string>..) and the flat form
        (<choices><string>..).
        """
        choices: dict[str, list[str]] = {}
        for define in config.iterfind(".//hudson.model.ChoiceParameterDefinition"):
            name = define.findtext("name")
            if not name:
                continue
            choices[name] = [s.text for s in define.findall("choices//string") if s.text is not None]
        return choices

    def _default_params_from_job_info(self, job_info: dict) -> list[Parameter]:
        """Build the parameter list from the job's configured default values
        (its "initial" parameters), independent of any past build. Optional
        choice parameters default to empty rather than their first option."""
        default_params = next((prop for prop in job_info["property"] if prop.get(
            "_class", "") == "hudson.model.ParametersDefinitionProperty"), {}).get("parameterDefinitions", {})
        return [{"_class": param.get("_class", ""),
                 "name": param["name"],
                 "value": "" if param["name"] in self.OPTIONAL_CHOICE_PARAMETERS
                 else (param.get("defaultParameterValue") or {}).get("value", "")}
                for param in default_params if param["name"] != self.RESERVED_PARAMETER_NAME]

    async def retrieve_job_parameters(self, build_id: str, build_number: int | None,
                                from_defaults: bool = False) -> list[Parameter]:
        """Return a job's parameters with their default values. When from_defaults
        is False the values that a past build recorded replace the defaults: the
        given build_number, or the last build when build_number is falsy (the
        rebuild/clone behaviour).
        Default values:
        Cli: True
        Frontend: False
        """
        job_info = await asyncio.to_thread(self._jenkins.get_job_info, name=build_id)
        raw_config = await asyncio.to_thread(self._jenkins.get_job_config, name=build_id)
        config = ET.fromstring(raw_config)
        parameter_defs = config.find("*//parameterDefinitions")
        if parameter_defs:
            descriptions = {
                define.findtext("name"): f"{define.findtext('description', '')}" + f" (default: <span class=\"fw-bold\">{define.findtext('defaultValue')}</span>)" if define.findtext('defaultValue') else ""
                for define in parameter_defs.iterfind("hudson.model.StringParameterDefinition")
            }
        else:
            descriptions = {}
        choices = self._extract_choice_parameters(config)

        if from_defaults:
            params = self._default_params_from_job_info(job_info)
        else:
            if not build_number:
                next_build_number = job_info.get("nextBuildNumber")
                if not next_build_number:
                    raise JenkinsServiceError("#noBuildsAvailable")
                try:
                    build_info = await asyncio.to_thread(
                        self._jenkins.get_build_info, name=build_id, number=next_build_number - 1
                    )
                except jenkins.JenkinsException:
                    raise JenkinsServiceError("#noBuildsAvailable")
            else:
                build_info = await asyncio.to_thread(self._jenkins.get_build_info, name=build_id, number=build_number)
            action = next((a for a in build_info["actions"] if a.get(
                "_class", "#NONE") == "hudson.model.ParametersAction"), {})
            # A build records only the parameters that its trigger passed. Jenkins takes the others
            # from the job defaults, so the defaults fill the gaps and the recorded values win.
            defaults = {param["name"]: param for param in self._default_params_from_job_info(job_info)}
            recorded = {param["name"]: param for param in action.get("parameters", [])
                        if param["name"] != self.RESERVED_PARAMETER_NAME}
            params = list((defaults | recorded).values())
        self._apply_choice_defaults(params, choices, descriptions)

        return params

    @classmethod
    def _apply_choice_defaults(cls, params: list[Parameter], choices: dict[str, list[str]],
                               descriptions: dict[str, str]) -> None:
        """Attach descriptions/choices to params and resolve each default value.

        Regular choice parameters fall back to the first choice when their value
        is unknown. Optional choice parameters (e.g. billing_project) instead get
        an explicit empty option and default to it, so a run is never silently
        charged to the first project in the list.
        """
        for idx, param in enumerate(params):
            params[idx]["description"] = descriptions.get(param["name"], "")
            if param["name"] not in choices:
                continue
            param_choices = choices[param["name"]]
            if param["name"] in cls.OPTIONAL_CHOICE_PARAMETERS:
                if "" not in param_choices:
                    param_choices = ["", *param_choices]
                params[idx]["choices"] = param_choices
                if param.get("value") not in param_choices:
                    params[idx]["value"] = ""
            else:
                params[idx]["choices"] = param_choices
                if param_choices and param.get("value") not in param_choices:
                    params[idx]["value"] = param_choices[0]

    async def latest_build(self, build_id: str) -> int:
        try:
            job_info = await asyncio.to_thread(self._jenkins.get_job_info, name=build_id)
            last_build = job_info.get("lastBuild")
            if not last_build:
                return -1
            return last_build["number"]
        except jenkins.JenkinsException:
            raise JenkinsServiceError("Job doesn't exist", build_id)

    async def next_build_number(self, build_id: str) -> int:
        """Best-effort guess of the build number Jenkins will assign to the next
        build of ``build_id``. Used to hand out a stable Argus run link right
        after triggering, before the build leaves the queue. Returns ``-1`` when
        the number can't be determined (the trigger itself already succeeded, so
        this must never be fatal)."""
        try:
            job_info = await asyncio.to_thread(self._jenkins.get_job_info, name=build_id)
            return job_info.get("nextBuildNumber", -1)
        except jenkins.JenkinsException:
            return -1

    @staticmethod
    def validate_sct_version_source(params: dict) -> None:
        """Ensure a scylla-cluster-tests build specifies exactly one Scylla
        version source (see SCT_VERSION_SOURCE_FAMILIES). Raises
        DataValidationError when none or more than one family carries a value, so
        the trigger is aborted before Jenkins schedules a doomed build."""
        set_families = [
            family
            for family, keys in SCT_VERSION_SOURCE_FAMILIES.items()
            if any(str(params.get(key) or "").strip() for key in keys)
        ]
        if "scylla_image" in set_families and any(family in set_families for family in SCT_ON_BASE_IMAGE):
            set_families.remove("scylla_image")
        if not set_families:
            options = ", ".join(
                key for keys in SCT_VERSION_SOURCE_FAMILIES.values() for key in keys
            )
            raise DataValidationError(
                f"A Scylla version source must be set: one of {options}."
            )
        if len(set_families) > 1:
            raise DataValidationError(
                "Only one Scylla version source may be set, but multiple were "
                f"provided: {', '.join(set_families)}."
            )

    async def get_releases_for_clone(self, test_id: UUID):
        # TODO: Filtering based on origin location / user preferences
        _: ArgusTest = await ArgusTest.get(id=test_id)

        releases = await ArgusRelease.find().all()

        return sorted(releases, key=lambda r: r.pretty_name if r.pretty_name else r.name)

    async def get_groups_for_release(self, release_id: UUID):
        groups = await ArgusGroup.find(release_id=release_id).all()

        return sorted(groups, key=lambda g: g.pretty_name if g.pretty_name else g.name)

    async def _verify_sct_settings(self, new_settings: dict[str, str]) -> tuple[bool, str]:
        if not (match := re.match(GITHUB_REPO_RE, new_settings["gitRepo"])):
            return (False, "Repository doesn't conform to GitHub schema")

        git_info = match.groupdict()
        if git_info.get("ssh"):
            repo = git_info["ssh_repo"]
            user = git_info["ssh_user"]
        else:
            repo = git_info["repo"]
            user = git_info["user"]

        token = Config.load_yaml_config().get("GITHUB_ACCESS_TOKEN")
        response = await asyncio.to_thread(
            requests.get,
            url=f"https://api.github.com/repos/{user}/{repo}/contents/{new_settings['pipelineFile']}?ref={new_settings['gitBranch']}",
            headers={
                "Accept": "application/vnd.github+json",
                "Authorization": f"Bearer {token}",
            },
            timeout=60
        )

        if response.status_code == 404:
            return (False, f"Pipeline file not found in the <a href=\"https://github.com/{user}/{repo}/tree/{new_settings['gitBranch']}\"> target repository</a>, please check the repository before continuing")

        if response.status_code == 403:
            return (True, "No access to this repository using your token. The pipeline file cannot be verified.")

        if response.status_code == 200:
            return (True, "")

        return (False, "Generic Error")

    async def verify_job_settings(self, build_id: str, new_settings: dict[str, str]) -> tuple[bool, str]:
        PLUGIN_MAP = {
            "scylla-cluster-tests": self._verify_sct_settings,
            # for now they match
            "sirenada": self._verify_sct_settings,
            "driver-matrix-tests": self._verify_sct_settings,
        }
        test: ArgusTest = await ArgusTest.get(build_system_id=build_id)
        plugin_name = test.plugin_name

        verifier = PLUGIN_MAP.get(plugin_name)
        validated, message = await verifier(new_settings) if verifier else (True, "")

        return {
            "validated": validated,
            "message": message,
        }

    async def get_advanced_settings(self, build_id: str):
        test: ArgusTest = await ArgusTest.get(build_system_id=build_id)
        plugin_name = test.plugin_name

        if not (plugin_settings := self.SETTINGS_CONFIG_MAP.get(plugin_name)):
            return {}

        settings = {}
        raw_config = await asyncio.to_thread(self._jenkins.get_job_config, name=build_id)
        config = ET.fromstring(raw_config)

        for setting, xpath in plugin_settings.items():
            value = config.find(xpath)
            settings[setting] = value.text

        return settings

    async def adjust_job_settings(self, build_id: str, plugin_name: str, settings: dict[str, str]):
        xpath_map = self.SETTINGS_CONFIG_MAP.get(plugin_name)
        if not xpath_map:
            return

        config = await asyncio.to_thread(self._jenkins.get_job_config, name=build_id)
        xml = ET.fromstring(config)
        for setting, value in settings.items():
            element = xml.find(xpath_map[setting])
            element.text = value

        adjusted_config = ET.tostring(xml, encoding="unicode")
        await asyncio.to_thread(self._jenkins.reconfig_job, name=build_id, config_xml=adjusted_config)

    async def clone_job(
        self, current_test_id: UUID, new_name: str, target: UUID, group: UUID, advanced_settings: bool | dict[str, str]
    ):
        cloned_test: ArgusTest = await ArgusTest.get(id=current_test_id)
        target_release: ArgusRelease = await ArgusRelease.get(id=target)
        target_group: ArgusGroup = await ArgusGroup.get(id=group)

        if target_group.id == cloned_test.group_id and new_name == cloned_test.name:
            raise JenkinsServiceError("Unable to clone: source and destination are the same")

        if not target_group.build_system_id:
            raise JenkinsServiceError("Unable to clone: target group is missing jenkins folder path")

        jenkins_new_build_id = f"{target_group.build_system_id}/{new_name}"

        new_test = ArgusTest.model_construct()
        new_test.name = new_name
        new_test.build_system_id = jenkins_new_build_id
        new_test.group_id = target_group.id
        new_test.release_id = target_release.id
        new_test.plugin_name = cloned_test.plugin_name
        await new_test.validate_build_system_id()

        old_config = await asyncio.to_thread(self._jenkins.get_job_config, name=cloned_test.build_system_id)
        LOGGER.info(old_config)
        xml = ET.fromstring(old_config)
        display_name = xml.find("displayName")
        if display_name is not None:
            display_name.text = new_name
        new_config = ET.tostring(xml, encoding="unicode")
        await asyncio.to_thread(self._jenkins.create_job, name=jenkins_new_build_id, config_xml=new_config)
        new_job_info = await asyncio.to_thread(self._jenkins.get_job_info, name=jenkins_new_build_id)
        new_test.build_system_url = new_job_info["url"]
        await new_test.save()

        if advanced_settings:
            await self.adjust_job_settings(build_id=jenkins_new_build_id,
                                     plugin_name=new_test.plugin_name, settings=advanced_settings)

        return {
            "new_job": new_job_info,
            "new_entity": new_test,
        }

    async def job_exists(self, name: str) -> bool:
        try:
            return bool(await asyncio.to_thread(self._jenkins.job_exists, name))
        except (jenkins.JenkinsException, requests.RequestException) as exc:
            raise JenkinsServiceError(f"Could not reach Jenkins to look up {name}") from exc

    async def job_url(self, name: str) -> str:
        try:
            return (await asyncio.to_thread(self._jenkins.get_job_info, name=name))["url"]
        except (jenkins.JenkinsException, requests.RequestException) as exc:
            raise JenkinsServiceError(f"Could not reach Jenkins to look up {name}") from exc

    async def move_job(self, old_name: str, new_name: str) -> dict:
        """Rename a job inside its folder, or relocate it to another folder (Folders plugin), keeping its builds."""
        old_parent, _, old_leaf = old_name.rpartition("/")
        new_parent, _, new_leaf = new_name.rpartition("/")
        try:
            current = old_name
            if old_parent != new_parent:
                job_info = await asyncio.to_thread(self._jenkins.get_job_info, name=old_name)
                relocate = requests.Request("POST", f"{job_info['url']}move/move", params={"destination": f"/{new_parent}"})
                await asyncio.to_thread(self._jenkins.jenkins_open, relocate)
                current = f"{new_parent}/{old_leaf}" if new_parent else old_leaf
            if old_leaf != new_leaf:
                await asyncio.to_thread(self._jenkins.rename_job, current, new_name)
            return await asyncio.to_thread(self._jenkins.get_job_info, name=new_name)
        except (jenkins.JenkinsException, requests.RequestException) as exc:
            raise JenkinsServiceError(f"Could not move Jenkins job {old_name} to {new_name}: {exc}") from exc

    async def delete_job(self, name: str) -> None:
        try:
            await asyncio.to_thread(self._jenkins.delete_job, name)
        except jenkins.NotFoundException:
            return
        except (jenkins.JenkinsException, requests.RequestException) as exc:
            raise JenkinsServiceError(f"Could not delete Jenkins job {name}: {exc}") from exc

    async def clone_build_job(self, build_id: str, params: dict[str, str], requested_by: User | None = None):
        queue_item = await self.build_job(build_id=build_id, params=params, requested_by=requested_by)
        return {
            "queueItem": queue_item,
        }

    async def build_job(self, build_id: str, params: dict, user_override: str = None, requested_by: User | None = None):
        queue_number = await asyncio.to_thread(self._jenkins.build_job, build_id, {
            **params,
            # use the user's email as the default value for the requested by user parameter,
            # so it would align with how SCT default works, on runs not trigger by argus
            self.RESERVED_PARAMETER_NAME: requested_by.email.split('@')[0] if not user_override else user_override
        })
        return queue_number

    async def get_queue_info(self, queue_item: int):
        build_info = await asyncio.to_thread(self._jenkins.get_queue_item, queue_item)
        LOGGER.info("%s", build_info)
        executable = build_info.get("executable")
        if executable:
            return executable
        else:
            return {
                "why": build_info["why"],
                "inQueueSince": build_info["inQueueSince"],
                "taskUrl": build_info["task"]["url"],
            }

    async def get_requested_by_user(self, build_id: str, build_number: int) -> str | None:
        """Return the value of the REQUESTED_BY_USER parameter for a specific build, or None."""
        try:
            build_info = await asyncio.to_thread(self._jenkins.get_build_info, name=build_id, number=build_number)
        except jenkins.JenkinsException:
            LOGGER.warning("Could not retrieve build info for %s #%s", build_id, build_number)
            return None
        params_action = next(
            (a for a in build_info.get("actions", []) if a.get("_class") == "hudson.model.ParametersAction"),
            None,
        )
        if not params_action:
            return None
        for param in params_action.get("parameters", []):
            if param.get("name") == self.RESERVED_PARAMETER_NAME:
                return param.get("value") or None
        return None
