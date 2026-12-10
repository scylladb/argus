import xml.etree.ElementTree as ET

import jenkins
import pytest

from argus.backend.error_handlers import DataValidationError
from argus.backend.service.jenkins_service import JenkinsService, JenkinsServiceError
from argus.backend.tests.jenkins_service.fake_jenkins import FakeJenkinsTree, job_url


CONFIG_WITH_CHOICES = """<?xml version='1.1' encoding='UTF-8'?>
<flow-definition plugin="workflow-job">
  <properties>
    <hudson.model.ParametersDefinitionProperty>
      <parameterDefinitions>
        <hudson.model.ChoiceParameterDefinition>
          <name>billing_project</name>
          <description>GCP billing project</description>
          <choices class="java.util.Arrays$ArrayList">
            <a class="string-array">
              <string>sct</string>
              <string>qa</string>
              <string>perf</string>
            </a>
          </choices>
        </hudson.model.ChoiceParameterDefinition>
        <hudson.model.StringParameterDefinition>
          <name>scylla_version</name>
          <description>Scylla version</description>
          <defaultValue>master:latest</defaultValue>
        </hudson.model.StringParameterDefinition>
      </parameterDefinitions>
    </hudson.model.ParametersDefinitionProperty>
  </properties>
</flow-definition>
"""

CONFIG_FLAT_CHOICES = """<?xml version='1.1' encoding='UTF-8'?>
<flow-definition>
  <properties>
    <hudson.model.ParametersDefinitionProperty>
      <parameterDefinitions>
        <hudson.model.ChoiceParameterDefinition>
          <name>billing_project</name>
          <choices>
            <string>sct</string>
            <string>qa</string>
          </choices>
        </hudson.model.ChoiceParameterDefinition>
      </parameterDefinitions>
    </hudson.model.ParametersDefinitionProperty>
  </properties>
</flow-definition>
"""

CONFIG_NO_CHOICES = """<?xml version='1.1' encoding='UTF-8'?>
<flow-definition>
  <properties>
    <hudson.model.ParametersDefinitionProperty>
      <parameterDefinitions>
        <hudson.model.StringParameterDefinition>
          <name>scylla_version</name>
        </hudson.model.StringParameterDefinition>
      </parameterDefinitions>
    </hudson.model.ParametersDefinitionProperty>
  </properties>
</flow-definition>
"""


def test_extract_choice_parameters_nested_arraylist():
    config = ET.fromstring(CONFIG_WITH_CHOICES)
    choices = JenkinsService._extract_choice_parameters(config)
    assert choices == {"billing_project": ["sct", "qa", "perf"]}


def test_extract_choice_parameters_flat():
    config = ET.fromstring(CONFIG_FLAT_CHOICES)
    choices = JenkinsService._extract_choice_parameters(config)
    assert choices == {"billing_project": ["sct", "qa"]}


def test_extract_choice_parameters_none():
    config = ET.fromstring(CONFIG_NO_CHOICES)
    choices = JenkinsService._extract_choice_parameters(config)
    assert choices == {}


def _apply(params, choices, descriptions=None):
    JenkinsService._apply_choice_defaults(params, choices, descriptions or {})
    return params


def test_optional_choice_param_defaults_to_empty():
    # billing_project with no value must default to empty, not the first project.
    params = [{"name": "billing_project", "value": ""}]
    _apply(params, {"billing_project": ["sct", "qa", "perf"]})
    assert params[0]["value"] == ""
    assert params[0]["choices"] == ["", "sct", "qa", "perf"]


def test_optional_choice_param_unknown_value_resets_to_empty():
    params = [{"name": "billing_project", "value": "stale"}]
    _apply(params, {"billing_project": ["sct", "qa"]})
    assert params[0]["value"] == ""


def test_optional_choice_param_preserves_explicit_selection():
    # A real prior selection (e.g. cloned run) is kept.
    params = [{"name": "billing_project", "value": "qa"}]
    _apply(params, {"billing_project": ["sct", "qa", "perf"]})
    assert params[0]["value"] == "qa"
    assert params[0]["choices"] == ["", "sct", "qa", "perf"]


def test_regular_choice_param_defaults_to_first():
    # Non-optional choice params keep the old first-choice fallback.
    params = [{"name": "region", "value": "unknown"}]
    _apply(params, {"region": ["us-east-1", "eu-west-1"]})
    assert params[0]["value"] == "us-east-1"
    assert params[0]["choices"] == ["us-east-1", "eu-west-1"]


class _FakeJenkins:
    """Minimal stand-in for the python-jenkins client so next_build_number can
    be tested without a real Jenkins connection."""

    def __init__(self, job_info=None, error=None, job_config=None, build_info=None):
        self._job_info = job_info or {}
        self._error = error
        self._job_config = job_config
        self._build_info = build_info or {}
        self.requested_builds = []

    def get_job_info(self, name):  # noqa: ARG002 - signature parity
        if self._error is not None:
            raise self._error
        return self._job_info

    def get_job_config(self, name):  # noqa: ARG002 - signature parity
        return self._job_config

    def get_build_info(self, name, number):  # noqa: ARG002 - signature parity
        self.requested_builds.append(number)
        return self._build_info


def _service_with(fake):
    # Bypass __init__ (which opens a real Jenkins connection) and inject the fake.
    service = object.__new__(JenkinsService)
    service._jenkins = fake
    return service


async def test_next_build_number_returns_next():
    service = _service_with(_FakeJenkins(job_info={"nextBuildNumber": 43}))
    assert await service.next_build_number("scylla-2026.2/longevity/longevity-100gb") == 43


async def test_next_build_number_missing_is_minus_one():
    # A job Jenkins reports without nextBuildNumber yields the sentinel -1.
    service = _service_with(_FakeJenkins(job_info={}))
    assert await service.next_build_number("scylla-2026.2/longevity/longevity-100gb") == -1


async def test_next_build_number_jenkins_error_is_non_fatal():
    # A Jenkins error must not propagate: the trigger already succeeded.
    service = _service_with(_FakeJenkins(error=jenkins.JenkinsException("boom")))
    assert await service.next_build_number("scylla-2026.2/longevity/longevity-100gb") == -1


def test_validate_sct_version_source_accepts_single_source():
    # Exactly one family set (with other keys empty) is valid.
    JenkinsService.validate_sct_version_source({"scylla_version": "master:latest", "scylla_repo": ""})


def test_validate_sct_version_source_accepts_image_variant():
    # Any single key of the image family counts as one source.
    JenkinsService.validate_sct_version_source({"gce_image_db": "https://www.googleapis.com/compute/v1/x"})


def test_validate_sct_version_source_accepts_rolling_upgrade_on_an_image():
    # A rolling upgrade job sets the base OS image and the repository to upgrade to.
    JenkinsService.validate_sct_version_source({
        "gce_image_db": "https://www.googleapis.com/compute/v1/projects/debian-cloud/global/images/family/debian-13",
        "new_scylla_repo": "https://downloads.scylladb.com/unstable/scylla/master/deb/unified/latest/scylla.list",
    })


def test_validate_sct_version_source_rejects_rolling_upgrade_on_an_image_with_a_version():
    with pytest.raises(DataValidationError) as exc:
        JenkinsService.validate_sct_version_source({
            "gce_image_db": "https://www.googleapis.com/compute/v1/projects/debian-cloud/global/images/family/debian-13",
            "new_scylla_repo": "https://downloads.scylladb.com/unstable/scylla/master/deb/unified/latest/scylla.list",
            "scylla_version": "master:latest",
        })
    assert "scylla_version" in str(exc.value)
    assert "rolling_upgrade" in str(exc.value)


def test_validate_sct_version_source_accepts_a_unified_package_alone_or_on_an_image():
    package = "https://downloads.scylladb.com/unstable/scylla/master/relocatable/latest/scylla-unified.tar.gz"
    JenkinsService.validate_sct_version_source({"unified_package": package, "scylla_version": ""})
    JenkinsService.validate_sct_version_source({"unified_package": package, "scylla_ami_id": "ami-1234"})


def test_validate_sct_version_source_rejects_a_unified_package_with_a_version():
    with pytest.raises(DataValidationError) as exc:
        JenkinsService.validate_sct_version_source({
            "unified_package": "https://downloads.scylladb.com/scylla-unified.tar.gz", "scylla_version": "master:latest"})
    assert "unified_package" in str(exc.value)


def test_validate_sct_version_source_rejects_none_set():
    with pytest.raises(DataValidationError):
        JenkinsService.validate_sct_version_source({"scylla_version": "", "scylla_repo": "  "})


def test_validate_sct_version_source_rejects_missing_keys_entirely():
    # No source keys present at all is also invalid.
    with pytest.raises(DataValidationError):
        JenkinsService.validate_sct_version_source({"backend": "aws"})


def test_validate_sct_version_source_rejects_multiple_families():
    with pytest.raises(DataValidationError) as exc:
        JenkinsService.validate_sct_version_source(
            {"scylla_version": "master:latest", "scylla_ami_id": "ami-1234"}
        )
    # The message should name the conflicting families.
    assert "scylla_version" in str(exc.value)
    assert "scylla_image" in str(exc.value)


# job_info whose configured defaults (scylla_version=master:latest) differ from
# the last build's actual parameters, so the two fetch modes are distinguishable.
_JOB_INFO_WITH_DEFAULTS = {
    "nextBuildNumber": 6,
    "property": [
        {
            "_class": "hudson.model.ParametersDefinitionProperty",
            "parameterDefinitions": [
                {"name": "scylla_version", "defaultParameterValue": {"value": "master:latest"}},
                {"name": "billing_project", "defaultParameterValue": {"value": "sct"}},
                {"name": "requested_by_user", "defaultParameterValue": {"value": "seed"}},
            ],
        }
    ],
}

_BUILD_INFO_WITH_PARAMS = {
    "actions": [
        {
            "_class": "hudson.model.ParametersAction",
            "parameters": [
                {"name": "scylla_version", "value": "5.4:latest"},
                {"name": "billing_project", "value": "qa"},
                {"name": "requested_by_user", "value": "someone"},
            ],
        }
    ],
}


def _params_by_name(params):
    return {p["name"]: p for p in params}


def _params_service():
    fake = _FakeJenkins(
        job_info=_JOB_INFO_WITH_DEFAULTS,
        job_config=CONFIG_WITH_CHOICES,
        build_info=_BUILD_INFO_WITH_PARAMS,
    )
    return _service_with(fake)


async def test_retrieve_job_parameters_from_defaults_uses_job_config():
    # from_defaults ignores the last build and returns the configured defaults.
    params = await _params_service().retrieve_job_parameters("job", None, from_defaults=True)
    by_name = _params_by_name(params)
    assert by_name["scylla_version"]["value"] == "master:latest"
    # requested_by_user is always stripped from the returned set.
    assert "requested_by_user" not in by_name
    # billing_project is an optional choice: it defaults to empty with a blank
    # option prepended, regardless of its configured default.
    assert by_name["billing_project"]["value"] == ""
    assert by_name["billing_project"]["choices"] == ["", "sct", "qa", "perf"]


async def test_retrieve_job_parameters_from_defaults_ignores_missing_builds():
    # A fresh job with no builds still yields its defaults (no build lookup).
    fake = _FakeJenkins(
        job_info={"property": _JOB_INFO_WITH_DEFAULTS["property"]},
        job_config=CONFIG_WITH_CHOICES,
    )
    params = await _service_with(fake).retrieve_job_parameters("job", None, from_defaults=True)
    assert _params_by_name(params)["scylla_version"]["value"] == "master:latest"


async def test_retrieve_job_parameters_rebuild_uses_last_build():
    # Default mode (from_defaults=False) seeds from the last build's parameters.
    params = await _params_service().retrieve_job_parameters("job", None, from_defaults=False)
    by_name = _params_by_name(params)
    assert by_name["scylla_version"]["value"] == "5.4:latest"
    assert by_name["billing_project"]["value"] == "qa"
    assert "requested_by_user" not in by_name


async def test_retrieve_job_parameters_rebuild_specific_build():
    # A specific build number reads that build, not the last one (nextBuildNumber - 1 = 5).
    fake = _FakeJenkins(
        job_info=_JOB_INFO_WITH_DEFAULTS,
        job_config=CONFIG_WITH_CHOICES,
        build_info=_BUILD_INFO_WITH_PARAMS,
    )
    params = await _service_with(fake).retrieve_job_parameters("job", 3, from_defaults=False)
    assert fake.requested_builds == [3]
    assert _params_by_name(params)["scylla_version"]["value"] == "5.4:latest"


async def test_retrieve_job_parameters_rebuild_accepts_a_definition_without_a_default():
    job_info = {
        "nextBuildNumber": 6,
        "property": [
            {
                "_class": "hudson.model.ParametersDefinitionProperty",
                "parameterDefinitions": [
                    {"_class": "hudson.model.StringParameterDefinition", "name": "scylla_version",
                     "defaultParameterValue": None},
                    {"_class": "hudson.model.StringParameterDefinition", "name": "region",
                     "defaultParameterValue": None},
                ],
            }
        ],
    }
    fake = _FakeJenkins(job_info=job_info, job_config=CONFIG_NO_CHOICES, build_info=_BUILD_INFO_WITH_PARAMS)

    params = await _service_with(fake).retrieve_job_parameters("job", 5, from_defaults=False)

    by_name = _params_by_name(params)
    assert by_name["scylla_version"]["value"] == "5.4:latest"
    assert by_name["region"]["value"] == ""


async def test_retrieve_job_parameters_rebuild_adds_parameters_the_build_did_not_record():
    # A trigger passes only some parameters, so the build records only those.
    # The job defaults fill the others, and the order follows the job definitions.
    job_info = {
        "nextBuildNumber": 6,
        "property": [
            {
                "_class": "hudson.model.ParametersDefinitionProperty",
                "parameterDefinitions": [
                    {"_class": "hudson.model.StringParameterDefinition", "name": "scylla_version",
                     "defaultParameterValue": {"value": "master:latest"}},
                    {"_class": "hudson.model.TextParameterDefinition", "name": "extra_environment_variables",
                     "defaultParameterValue": {"value": "SCT_FORCE_RUN_IOTUNE=true"}},
                    {"_class": "hudson.model.StringParameterDefinition", "name": "requested_by_user",
                     "defaultParameterValue": {"value": "seed"}},
                ],
            }
        ],
    }
    build_info = {
        "actions": [
            {
                "_class": "hudson.model.ParametersAction",
                "parameters": [
                    {"_class": "hudson.model.StringParameterValue", "name": "scylla_version", "value": "5.4:latest"},
                    {"_class": "hudson.model.StringParameterValue", "name": "region", "value": "eu-west-1"},
                ],
            }
        ],
    }
    fake = _FakeJenkins(job_info=job_info, job_config=CONFIG_NO_CHOICES, build_info=build_info)

    params = await _service_with(fake).retrieve_job_parameters("job", 5, from_defaults=False)

    assert [p["name"] for p in params] == ["scylla_version", "extra_environment_variables", "region"]
    by_name = _params_by_name(params)
    assert by_name["scylla_version"]["value"] == "5.4:latest"
    assert by_name["extra_environment_variables"]["value"] == "SCT_FORCE_RUN_IOTUNE=true"
    assert by_name["extra_environment_variables"]["_class"] == "hudson.model.TextParameterDefinition"
    assert by_name["region"]["value"] == "eu-west-1"


async def test_move_job_inside_its_folder_renames_it():
    fake = FakeJenkinsTree({"rel", "rel/grp", "rel/grp/old"})

    info = await _service_with(fake).move_job("rel/grp/old", "rel/grp/new")

    assert fake.calls == [("rename", "rel/grp/old", "rel/grp/new")]
    assert info["url"] == job_url("rel/grp/new")
    assert "rel/grp/old" not in fake.items


async def test_move_job_to_another_folder_relocates_it():
    fake = FakeJenkinsTree({"rel", "rel/grp", "rel/other", "rel/grp/job"})

    info = await _service_with(fake).move_job("rel/grp/job", "rel/other/job")

    assert fake.calls == [("relocate", "rel/grp/job", "/rel/other")]
    assert info["url"] == job_url("rel/other/job")


async def test_move_job_to_another_folder_and_name_relocates_then_renames():
    fake = FakeJenkinsTree({"rel", "rel/grp", "rel/other", "rel/grp/job"})

    await _service_with(fake).move_job("rel/grp/job", "rel/other/renamed")

    assert fake.calls == [("relocate", "rel/grp/job", "/rel/other"), ("rename", "rel/other/job", "rel/other/renamed")]
    assert fake.items == {"rel", "rel/grp", "rel/other", "rel/other/renamed"}


async def test_move_job_to_the_root_relocates_to_slash():
    fake = FakeJenkinsTree({"rel", "rel/job"})

    await _service_with(fake).move_job("rel/job", "job")

    assert fake.calls == [("relocate", "rel/job", "/")]
    assert "job" in fake.items


async def test_move_job_failure_raises_a_service_error():
    fake = FakeJenkinsTree({"rel", "rel/grp", "rel/grp/old", "rel/grp/new"})

    with pytest.raises(JenkinsServiceError, match="Could not move Jenkins job rel/grp/old"):
        await _service_with(fake).move_job("rel/grp/old", "rel/grp/new")


async def test_job_exists_tells_present_from_missing():
    service = _service_with(FakeJenkinsTree({"rel", "rel/job"}))

    assert await service.job_exists("rel/job") is True
    assert await service.job_exists("rel/missing") is False


async def test_job_exists_raises_when_jenkins_is_unreachable():
    service = _service_with(FakeJenkinsTree(error=jenkins.JenkinsException("connection refused")))

    with pytest.raises(JenkinsServiceError):
        await service.job_exists("rel/job")


async def test_delete_job_removes_the_job_and_accepts_one_already_gone():
    fake = FakeJenkinsTree({"rel", "rel/job"})
    service = _service_with(fake)

    await service.delete_job("rel/job")
    await service.delete_job("rel/job")

    assert fake.calls == [("delete", "rel/job"), ("delete", "rel/job")]
    assert fake.items == {"rel"}


async def test_delete_job_failure_raises_a_service_error():
    service = _service_with(FakeJenkinsTree({"rel/job"}, error=jenkins.JenkinsException("permission denied")))

    with pytest.raises(JenkinsServiceError, match="Could not delete Jenkins job rel/job"):
        await service.delete_job("rel/job")
