import json
import logging
from dataclasses import dataclass, field
from datetime import datetime
from typing import Literal
from uuid import UUID

from coodie.exceptions import DocumentNotFound
from pydantic import BaseModel

from argus.backend.error_handlers import APIException, DataValidationError
from argus.backend.models.github_issue import IssueLink
from argus.backend.models.plan import ArgusReleasePlan
from argus.backend.models.pytest import PytestResultTable, PytestResultTableOld
from argus.backend.models.result import (
    ArgusBestResultData,
    ArgusGenericResultData,
    ArgusGenericResultMetadata,
    ArgusGraphView,
)
from argus.backend.models.web import (
    ArgusEvent,
    ArgusGroup,
    ArgusRelease,
    ArgusTest,
    ArgusTestRunComment,
    ArgusUserView,
    ReleasePlannerComment,
    User,
    invalidate_release_snapshots,
)
from argus.backend.plugins.core import PluginInfoBase, PluginModelBase
from argus.backend.plugins.sct.testrun import SCTTestRun
from argus.backend.service.jenkins_service import JenkinsService, JenkinsServiceError
from argus.backend.service.release_cleanup import gather_test_runs
from argus.backend.service.release_manager import ReleaseManagerService
from argus.backend.service.run_cost_service import RunCostService
from argus.backend.util.common import gather_limited

LOGGER = logging.getLogger(__name__)
WRITE_CONCURRENCY = 20


class TestMoveError(APIException):
    pass


class MoveTestRef(BaseModel):
    id: UUID | None
    build_id: str
    name: str
    release: str
    group: str
    plugin_name: str | None


class MoveRun(BaseModel):
    id: UUID
    plugin_name: str
    build_number: int | None
    start_time: datetime


class MoveReference(BaseModel):
    table: str
    count: int
    names: list[str] = []


class MoveJenkins(BaseModel):
    action: Literal["rename", "relocate", "delete", "already-moved", "skip-missing", "none"]
    source: str | None
    target: str | None
    note: str | None = None


class MovePreview(BaseModel):
    mode: Literal["merge", "rename"]
    source: MoveTestRef
    target: MoveTestRef
    runs: list[MoveRun]
    references: list[MoveReference]
    build_number_collisions: list[int]
    jenkins: MoveJenkins
    warnings: list[str]
    blockers: list[str]


class MoveResult(BaseModel):
    mode: Literal["merge", "rename"]
    test_id: UUID
    build_id: str
    runs_moved: int


@dataclass
class _MergeRows:
    issue_links: list[IssueLink] = field(default_factory=list)
    comments: list[ArgusTestRunComment] = field(default_factory=list)
    events: list[ArgusEvent] = field(default_factory=list)
    pytest_results: list[PytestResultTable] = field(default_factory=list)
    pytest_results_old: list[PytestResultTableOld] = field(default_factory=list)
    result_tables: list[ArgusGenericResultMetadata] = field(default_factory=list)
    target_result_names: set[str] = field(default_factory=set)
    graph_views: list[ArgusGraphView] = field(default_factory=list)
    views: list[ArgusUserView] = field(default_factory=list)
    plans: list[ArgusReleasePlan] = field(default_factory=list)
    planner_comment: ReleasePlannerComment | None = None


@dataclass
class _MovePlan:
    preview: MovePreview
    source: ArgusTest
    target: ArgusTest | None
    build_id: str
    runs: list[tuple[PluginInfoBase, PluginModelBase]]
    releases: dict[UUID, ArgusRelease]
    merge_rows: _MergeRows | None
    target_job_url: str | None


def _normalize_build_id(build_id: str) -> str:
    build_id = build_id.strip()
    if not build_id or build_id.startswith("/") or build_id.endswith("/") or "//" in build_id:
        raise DataValidationError(f"'{build_id}' is not a build id: use the job path, as in release/group/job")
    return build_id


def _replace_id(ids: list[UUID], old: UUID, new: UUID | None) -> list[UUID]:
    replaced: list[UUID] = []
    for item in ids:
        value = new if item == old else item
        if value is not None and value not in replaced:
            replaced.append(value)
    return replaced


def _rekey(mapping: dict, old, new):
    mapping = dict(mapping)
    if old in mapping:
        value = mapping.pop(old)
        if new is not None:
            mapping.setdefault(new, value)
    return mapping


class TestMoveService:
    def __init__(self) -> None:
        self.release_manager = ReleaseManagerService()

    async def preview(self, test_ref: str, target_test_id: UUID | None, build_id: str | None) -> MovePreview:
        return (await self._plan(test_ref, target_test_id, build_id)).preview

    async def move(self, test_ref: str, target_test_id: UUID | None, build_id: str | None, user: User) -> MoveResult:
        plan = await self._plan(test_ref, target_test_id, build_id)
        if plan.preview.blockers:
            raise TestMoveError(f"Cannot move {plan.source.build_system_id}: {'; '.join(plan.preview.blockers)}")
        if plan.target:
            result = await self._merge(plan)
        else:
            result = await self._rename(plan)
        for release_id in plan.releases:
            await invalidate_release_snapshots(release_id)
        LOGGER.info("Test %s (%s) moved to %s (%s) by %s, %d runs moved", plan.source.build_system_id,
                    plan.source.id, result.build_id, result.mode, user.username, result.runs_moved)
        return result

    async def _plan(self, test_ref: str, target_test_id: UUID | None, build_id: str | None) -> _MovePlan:
        if (target_test_id is None) == (build_id is None):
            raise DataValidationError("Give either a target test or a build id")
        source = await self._resolve_source(test_ref)
        target = await self._resolve_target(target_test_id, build_id)
        target_build_id = (target.build_system_id or "") if target else _normalize_build_id(build_id)

        source_release = await ArgusRelease.get(id=source.release_id)
        source_group = await ArgusGroup.get(id=source.group_id)
        target_release, target_group = source_release, source_group
        if target:
            target_release = await ArgusRelease.get(id=target.release_id)
            target_group = await ArgusGroup.get(id=target.group_id)
        releases = {source_release.id: source_release, target_release.id: target_release}

        blockers = [f"Release {release.name} is not user editable"
                    for release in releases.values() if not release.user_editable]
        if target and not target.build_system_id:
            blockers.append(f"The job {target.name} has no build id to move into")
        if target and target.id == source.id:
            blockers.append("The target is the job itself")
        if target and source.plugin_name and target.plugin_name and source.plugin_name != target.plugin_name:
            blockers.append(f"The jobs report to different plugins: {source.plugin_name} and {target.plugin_name}")
        if not target and target_build_id == source.build_system_id:
            blockers.append(f"The job already has the build id {target_build_id}")

        runs = sorted(await gather_test_runs(source), key=lambda pair: pair[1].start_time, reverse=True)
        collisions: list[int] = []
        if target:
            source_run_ids = {run.id for _, run in runs}
            target_numbers = {run.build_number for _, run in await gather_test_runs(target, "id", "build_number")
                              if run.id not in source_run_ids}
            collisions = sorted({run.build_number for _, run in runs
                                 if run.build_number is not None and run.build_number in target_numbers})

        warnings: list[str] = []
        target_job_url = None
        if target:
            jenkins = await self._jenkins_delete_plan(source.build_system_id, blockers, warnings)
        else:
            jenkins, target_job_url = await self._jenkins_plan(source.build_system_id, target_build_id, blockers)
        if collisions:
            warnings.append(f"{len(collisions)} build numbers exist in both jobs. A link by build number "
                            "lists every run with that number.")

        merge_rows = await self._merge_rows(source, target) if target else None
        preview = MovePreview(
            mode="merge" if target else "rename",
            source=MoveTestRef(id=source.id, build_id=source.build_system_id or "", name=source.name,
                               release=source_release.name, group=source_group.name, plugin_name=source.plugin_name),
            target=MoveTestRef(id=target.id if target else None, build_id=target_build_id,
                               name=target.name if target else target_build_id.rpartition("/")[2],
                               release=target_release.name, group=target_group.name,
                               plugin_name=target.plugin_name if target else source.plugin_name),
            runs=[MoveRun(id=run.id, plugin_name=plugin.name, build_number=run.build_number,
                          start_time=run.start_time) for plugin, run in runs],
            references=self._references(runs, releases, source, target, merge_rows),
            build_number_collisions=collisions,
            jenkins=jenkins,
            warnings=warnings,
            blockers=blockers,
        )
        return _MovePlan(preview=preview, source=source, target=target, build_id=target_build_id, runs=runs,
                         releases=releases, merge_rows=merge_rows, target_job_url=target_job_url)

    @staticmethod
    async def _resolve_source(test_ref: str) -> ArgusTest:
        try:
            lookup = {"id": UUID(test_ref)}
        except ValueError:
            lookup = {"build_system_id": _normalize_build_id(test_ref)}
        try:
            return await ArgusTest.get(**lookup)
        except DocumentNotFound as exc:
            raise TestMoveError(f"Test {test_ref} does not exist") from exc

    @staticmethod
    async def _resolve_target(target_test_id: UUID | None, build_id: str | None) -> ArgusTest | None:
        if target_test_id is not None:
            try:
                return await ArgusTest.get(id=target_test_id)
            except DocumentNotFound as exc:
                raise TestMoveError(f"Test {target_test_id} does not exist") from exc
        try:
            return await ArgusTest.get(build_system_id=_normalize_build_id(build_id))
        except DocumentNotFound:
            return None

    @staticmethod
    async def _jenkins_plan(source_build_id: str | None, target_build_id: str,
                            blockers: list[str]) -> tuple[MoveJenkins, str | None]:
        if not source_build_id:
            return MoveJenkins(action="skip-missing", source=None, target=target_build_id,
                               note="The job has no Jenkins path, only Argus changes"), None
        parent = target_build_id.rpartition("/")[0]
        try:
            jenkins = JenkinsService()
            source_exists = await jenkins.job_exists(source_build_id)
            target_exists = await jenkins.job_exists(target_build_id)
            parent_exists = not parent or await jenkins.job_exists(parent)
            target_url = await jenkins.job_url(target_build_id) if target_exists and not source_exists else None
        except JenkinsServiceError as exc:
            blockers.append(str(exc))
            return MoveJenkins(action="none", source=source_build_id, target=target_build_id,
                               note="Jenkins could not be reached"), None

        if source_exists and target_exists:
            blockers.append(f"Jenkins has jobs at both {source_build_id} and {target_build_id}")
            action = "none"
            note = None
        elif target_exists:
            action = "already-moved"
            note = f"The job is already at {target_build_id} in Jenkins, run links follow it"
        elif not source_exists:
            action = "skip-missing"
            note = f"No job at {source_build_id} in Jenkins, only Argus changes"
        else:
            if not parent_exists:
                blockers.append(f"Jenkins has no folder {parent}")
            action = "rename" if source_build_id.rpartition("/")[0] == parent else "relocate"
            note = None
        return MoveJenkins(action=action, source=source_build_id, target=target_build_id, note=note), target_url

    @staticmethod
    async def _jenkins_delete_plan(source_build_id: str | None, blockers: list[str],
                                   warnings: list[str]) -> MoveJenkins:
        if not source_build_id:
            return MoveJenkins(action="skip-missing", source=None, target=None,
                               note="The job has no Jenkins path, only Argus changes")
        try:
            exists = await JenkinsService().job_exists(source_build_id)
        except JenkinsServiceError as exc:
            blockers.append(str(exc))
            return MoveJenkins(action="none", source=source_build_id, target=None,
                               note="Jenkins could not be reached")
        if not exists:
            return MoveJenkins(action="skip-missing", source=source_build_id, target=None,
                               note=f"No job at {source_build_id} in Jenkins, only Argus changes")
        warnings.append(f"Deleting the Jenkins job {source_build_id} deletes its builds and their logs in Jenkins. "
                        "Links from the moved runs to those builds stop working.")
        return MoveJenkins(action="delete", source=source_build_id, target=None)

    async def _merge_rows(self, source: ArgusTest, target: ArgusTest) -> _MergeRows:
        plans = await ArgusReleasePlan.find(release_id=source.release_id).all()
        return _MergeRows(
            issue_links=await IssueLink.find(test_id=source.id).only("run_id", "issue_id").all(),
            comments=await ArgusTestRunComment.find(test_id=source.id).only("id", "posted_at").all(),
            events=await ArgusEvent.find(test_id=source.id).only("id").all(),
            pytest_results=await PytestResultTable.find(test_id=source.id).only("name", "status", "id").all(),
            pytest_results_old=await PytestResultTableOld.find(test_id=source.id).only("name", "id").all(),
            result_tables=await ArgusGenericResultMetadata.find(test_id=source.id).all(),
            target_result_names={meta.name for meta in
                                 await ArgusGenericResultMetadata.find(test_id=target.id).only("name").all()},
            graph_views=await ArgusGraphView.find(test_id=source.id).all(),
            views=await ArgusUserView.find(tests__contains=source.id).allow_filtering().all(),
            plans=[plan for plan in plans if source.id in plan.tests],
            planner_comment=await ReleasePlannerComment.find(
                release=source.release_id, group=source.group_id, test=source.id).first(),
        )

    @staticmethod
    def _references(runs, releases: dict[UUID, ArgusRelease], source: ArgusTest, target: ArgusTest | None,
                    rows: _MergeRows | None) -> list[MoveReference]:
        references = [
            MoveReference(table="cost rollups", count=len(runs)),
            MoveReference(table="release snapshots", count=len(releases),
                          names=[release.name for release in releases.values()]),
        ]
        if not rows:
            return references
        same_release = source.release_id == target.release_id
        collisions = sorted(meta.name for meta in rows.result_tables if meta.name in rows.target_result_names)
        references += [
            MoveReference(table="issue links", count=len(rows.issue_links)),
            MoveReference(table="run comments", count=len(rows.comments)),
            MoveReference(table="events", count=len(rows.events)),
            MoveReference(table="pytest results", count=len(rows.pytest_results) + len(rows.pytest_results_old)),
            MoveReference(table="result tables", count=len(rows.result_tables),
                          names=[meta.name for meta in rows.result_tables]),
            MoveReference(table="result tables kept from the target", count=len(collisions), names=collisions),
            MoveReference(table="graph views", count=len(rows.graph_views)),
            MoveReference(table="views", count=len(rows.views), names=[view.display_name for view in rows.views]),
            MoveReference(table="release plans" if same_release else "release plans losing the job",
                          count=len(rows.plans), names=[plan.name for plan in rows.plans]),
            MoveReference(table="planner comments", count=1 if rows.planner_comment else 0),
        ]
        if not same_release:
            references.append(MoveReference(table="version and image index", count=len(runs),
                                            names=[releases[target.release_id].name]))
        return [reference for reference in references if reference.count]

    async def _move_runs(self, plan: _MovePlan, changes: dict, url_prefixes: tuple[str, str] | None) \
            -> list[PluginModelBase]:
        cost = RunCostService()

        async def move_one(plugin: PluginInfoBase, run: PluginModelBase) -> PluginModelBase:
            update = {"build_id": plan.build_id, **changes}
            if url_prefixes and run.build_job_url and run.build_job_url.startswith(url_prefixes[0]):
                update["build_job_url"] = url_prefixes[1] + run.build_job_url[len(url_prefixes[0]):]
            moved = run.model_copy(update=update)
            await moved.save()
            await plugin.model.find(build_id=run.build_id, start_time=run.start_time).delete()
            await cost.relocate_rollup_guarded(run.id, run.release_id)
            return moved

        pending = [(plugin, run) for plugin, run in plan.runs if run.build_id != plan.build_id]
        return await gather_limited((move_one(plugin, run) for plugin, run in pending), limit=WRITE_CONCURRENCY)

    async def _rename(self, plan: _MovePlan) -> MoveResult:
        source = plan.source
        new_url = plan.target_job_url
        if plan.preview.jenkins.action in ("rename", "relocate"):
            try:
                new_url = (await JenkinsService().move_job(source.build_system_id, plan.build_id))["url"]
            except JenkinsServiceError as exc:
                raise TestMoveError(str(exc)) from exc
        url_prefixes = (source.build_system_url, new_url) if new_url and source.build_system_url else None
        moved = await self._move_runs(plan, {}, url_prefixes)
        await source.update(build_system_id=plan.build_id, build_system_url=new_url or source.build_system_url)
        return MoveResult(mode="rename", test_id=source.id, build_id=plan.build_id, runs_moved=len(moved))

    async def _merge(self, plan: _MovePlan) -> MoveResult:
        source, target, rows = plan.source, plan.target, plan.merge_rows
        ids = {"test_id": target.id, "group_id": target.group_id, "release_id": target.release_id}
        moved = await self._move_runs(plan, ids, None)
        await gather_limited((row.update(**ids) for row in [*rows.issue_links, *rows.events]),
                             limit=WRITE_CONCURRENCY)
        test_and_release = {"test_id": target.id, "release_id": target.release_id}
        await gather_limited((row.update(**test_and_release) for row in
                              [*rows.comments, *rows.pytest_results, *rows.pytest_results_old]),
                             limit=WRITE_CONCURRENCY)
        await self._merge_results(source, target, rows)
        await self._merge_lists(source, target, rows)
        if source.release_id != target.release_id:
            for run in moved:
                await run.index_version()
                if isinstance(run, SCTTestRun):
                    await SCTTestRun.index_image(run)
        if not target.plugin_name and source.plugin_name:
            await target.update(plugin_name=source.plugin_name)
        if plan.preview.jenkins.action == "delete":
            try:
                await JenkinsService().delete_job(source.build_system_id)
            except JenkinsServiceError as exc:
                message = f"{exc}. The runs and references moved: run the move again to finish it"
                raise TestMoveError(message) from exc
        await self.release_manager.delete_test(source.id)
        return MoveResult(mode="merge", test_id=target.id, build_id=plan.build_id, runs_moved=len(moved))

    @staticmethod
    async def _merge_results(source: ArgusTest, target: ArgusTest, rows: _MergeRows) -> None:
        for meta in rows.result_tables:
            if meta.name not in rows.target_result_names:
                await meta.model_copy(update={"test_id": target.id}).save()
            for model in (ArgusGenericResultData, ArgusBestResultData):
                data = await model.find(test_id=source.id, name=meta.name).all()
                await gather_limited((row.model_copy(update={"test_id": target.id}).save() for row in data),
                                     limit=WRITE_CONCURRENCY)
                await model.find(test_id=source.id, name=meta.name).delete()
        await ArgusGenericResultMetadata.find(test_id=source.id).delete()
        for graph_view in rows.graph_views:
            await graph_view.model_copy(update={"test_id": target.id}).save()
        await ArgusGraphView.find(test_id=source.id).delete()

    @staticmethod
    async def _merge_lists(source: ArgusTest, target: ArgusTest, rows: _MergeRows) -> None:
        for view in rows.views:
            await view.update(tests=_replace_id(view.tests, source.id, target.id))
        replacement = target.id if source.release_id == target.release_id else None
        for plan in rows.plans:
            options = plan.options
            if options:
                options = json.dumps(_rekey(json.loads(options), str(source.id),
                                            str(replacement) if replacement else None))
            await plan.update(tests=_replace_id(plan.tests, source.id, replacement),
                              assignee_mapping=_rekey(plan.assignee_mapping, source.id, replacement),
                              options=options)
        if comment := rows.planner_comment:
            existing = await ReleasePlannerComment.find(
                release=target.release_id, group=target.group_id, test=target.id).first()
            if not existing:
                await ReleasePlannerComment(release=target.release_id, group=target.group_id, test=target.id,
                                            comment=comment.comment).save()
            await comment.delete()
