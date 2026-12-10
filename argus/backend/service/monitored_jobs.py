import asyncio
import logging
import math
from datetime import UTC, date, datetime, timedelta
from uuid import UUID, uuid1

from cassandra.util import datetime_from_uuid1, min_uuid_from_time
from coodie.exceptions import DocumentNotFound

from argus.backend.error_handlers import APIException, DataValidationError
from argus.backend.models.monitored import ArgusInvestigationQueue, ArgusMonitoredGroup, ArgusMonitoredTest
from argus.backend.models.plan import ArgusReleasePlan
from argus.backend.models.web import ArgusGroup, ArgusRelease, ArgusTest, ArgusUserView, User
from argus.backend.plugins.core import PluginModelBase
from argus.backend.plugins.loader import AVAILABLE_PLUGINS
from argus.backend.util.common import chunk
from argus.backend.util.config import Config
from argus.common.enums import TestStatus

LOGGER = logging.getLogger(__name__)

MAX_SUMMARY_BUILD_IDS = 100
MAX_SUMMARY_RUNS = 20
RUN_COLUMNS = ("build_id", "start_time", "id", "build_number", "status", "investigation_status", "end_time")
QUEUED_STATUSES = frozenset({TestStatus.FAILED.value, TestStatus.TEST_ERROR.value, TestStatus.ERROR.value,
                             TestStatus.ABORTED.value})
QUEUE_TTL_SECONDS = 7 * 24 * 3600
QUEUE_KEEP = timedelta(seconds=QUEUE_TTL_SECONDS)
QUEUE_DEFAULT_WINDOW = timedelta(hours=1)
QUEUE_SETTLE = timedelta(seconds=30)
MAX_QUEUE_LIMIT = 500

TestRows = dict[UUID, ArgusMonitoredTest]
GroupRows = dict[UUID, ArgusMonitoredGroup]


class MonitoredJobsException(APIException):
    pass


def _queue_day(moment: datetime | date) -> str:
    return moment.strftime("%Y-%m-%d")


def _parse_cursor(after: str) -> UUID:
    try:
        cursor = UUID(after)
    except ValueError as exc:
        raise DataValidationError(f"after is not a UUID: {after}") from exc
    if cursor.version != 1:
        raise DataValidationError(f"after is not a time UUID: {after}")
    return cursor


async def _find_in(model, column: str, ids: list[UUID], filtering: bool = False) -> list:
    queries = []
    for batch in chunk(dict.fromkeys(ids)):
        query = model.find(**{f"{column}__in": batch})
        queries.append(query.allow_filtering().all() if filtering else query.all())
    batches = await asyncio.gather(*queries)
    return [row for batch in batches for row in batch]


def _status(row: ArgusMonitoredTest | None, group_row: ArgusMonitoredGroup | None) -> dict[str, bool]:
    through_group = group_row is not None
    direct = row is not None and not row.excluded
    excluded = through_group and row is not None and row.excluded
    return {"monitored": direct or (through_group and not excluded), "through_group": through_group,
            "excluded": excluded}


class MonitoredJobsService:
    def __init__(self, base_url: str = "") -> None:
        self._base_url = base_url.rstrip("/")

    async def add(self, user: User, test_ids: list[UUID], group_ids: list[UUID], plan_ids: list[UUID],
                  view_ids: list[UUID], source: str) -> dict[str, int]:
        test_ids = list(test_ids)
        group_ids = list(group_ids)
        plans = await _find_in(ArgusReleasePlan, "id", plan_ids)
        self._check_found("Plan", plan_ids, [plan.id for plan in plans])
        for plan in plans:
            test_ids.extend(plan.tests)
            group_ids.extend(plan.groups)
        views = await _find_in(ArgusUserView, "id", view_ids)
        self._check_found("View", view_ids, [view.id for view in views])
        view_groups = {group_id for view in views for group_id in view.group_ids or []}
        group_ids.extend(view_groups)
        view_tests = await _find_in(ArgusTest, "id", [test_id for view in views for test_id in view.tests])
        test_ids.extend(test.id for test in view_tests if test.group_id not in view_groups)

        counts = {"tests": 0, "groups": 0, "already": 0, "skipped_disabled": 0}
        tests = await _find_in(ArgusTest, "id", test_ids)
        enabled_tests = [test for test in tests if test.enabled]
        counts["skipped_disabled"] += len(tests) - len(enabled_tests)
        rows, group_rows = await self._rows_for(enabled_tests)
        changed = await asyncio.gather(*(
            self._switch(user, test, True, source, rows.get(test.id), group_rows.get(test.group_id))
            for test in enabled_tests))
        counts["tests"] = sum(changed)
        counts["already"] += len(changed) - sum(changed)

        groups = await _find_in(ArgusGroup, "id", group_ids)
        enabled_groups = [group.id for group in groups if group.enabled]
        counts["skipped_disabled"] += len(groups) - len(enabled_groups)
        present = {row.group_id for row in await _find_in(ArgusMonitoredGroup, "group_id", enabled_groups)}
        new_groups = [group_id for group_id in enabled_groups if group_id not in present]
        await asyncio.gather(*(ArgusMonitoredGroup(group_id=group_id, added_by=user.id, source=source).save()
                               for group_id in new_groups))
        counts["groups"] = len(new_groups)
        counts["already"] += len(present)
        return counts

    async def remove(self, test_ids: list[UUID], group_ids: list[UUID]) -> dict[str, int]:
        group_rows = await _find_in(ArgusMonitoredGroup, "group_id", group_ids)
        group_tests = await _find_in(ArgusTest, "group_id", group_ids, filtering=True)
        test_rows = await _find_in(ArgusMonitoredTest, "test_id", [test.id for test in group_tests])
        await asyncio.gather(*(row.delete() for row in [*group_rows, *test_rows]))

        removed_groups = set(group_ids)
        tests = [test for test in await _find_in(ArgusTest, "id", test_ids) if test.group_id not in removed_groups]
        rows, remaining_group_rows = await self._rows_for(tests)
        changed = await asyncio.gather(*(
            self._switch(None, test, False, "", rows.get(test.id), remaining_group_rows.get(test.group_id))
            for test in tests))
        return {"tests": len(test_rows) + sum(changed), "groups": len(group_rows)}

    async def state(self, test_id: UUID) -> dict:
        test = await self._test(test_id)
        rows, group_rows = await self._rows_for([test])
        group = await ArgusGroup.find(id=test.group_id).first()
        return {
            **_status(rows.get(test.id), group_rows.get(test.group_id)),
            "group": {
                "id": test.group_id,
                "name": group.name if group else "",
                "pretty_name": group.pretty_name if group else "",
            },
        }

    async def set_state(self, user: User, test_id: UUID, monitored: bool) -> dict:
        test = await self._test(test_id)
        rows, group_rows = await self._rows_for([test])
        await self._switch(user, test, monitored, "runs", rows.get(test.id), group_rows.get(test.group_id))
        return await self.state(test_id)

    async def forget_tests(self, test_ids: list[UUID]) -> None:
        rows = await _find_in(ArgusMonitoredTest, "test_id", test_ids)
        await asyncio.gather(*(row.delete() for row in rows))

    async def forget_exclusions(self, test_ids: list[UUID]) -> None:
        rows = await _find_in(ArgusMonitoredTest, "test_id", test_ids)
        await asyncio.gather(*(row.delete() for row in rows if row.excluded))

    async def forget_groups(self, group_ids: list[UUID]) -> None:
        rows = await _find_in(ArgusMonitoredGroup, "group_id", group_ids)
        await asyncio.gather(*(row.delete() for row in rows))

    async def list_items(self, query: str, release_id: UUID | None, offset: int, limit: int) -> dict:
        items = [item for item in await self._all_items() if item["monitored"] or item["excluded"]]
        if release_id:
            items = [item for item in items if item["release"]["id"] == release_id]
        if needle := query.strip().lower():
            items = [item for item in items if needle in self._haystack(item)]
        return {"items": items[offset:offset + limit], "total": len(items)}

    async def monitored_items(self) -> list[dict]:
        return [item for item in await self._all_items() if item["monitored"] and item["enabled"]]

    async def by_build(self, build_id: str) -> dict:
        try:
            test = await ArgusTest.get(build_system_id=build_id)
        except DocumentNotFound as exc:
            raise MonitoredJobsException(f"No test has the build id {build_id}") from exc
        return (await self._items([test], *await self._rows_for([test])))[0]

    async def summary(self, build_ids: list[str], runs: int) -> dict:
        if len(build_ids) > MAX_SUMMARY_BUILD_IDS:
            raise DataValidationError(f"At most {MAX_SUMMARY_BUILD_IDS} build ids per request")
        if not 1 <= runs <= MAX_SUMMARY_RUNS:
            raise DataValidationError(f"runs must be between 1 and {MAX_SUMMARY_RUNS}")
        build_ids = list(dict.fromkeys(build_ids))
        found = await asyncio.gather(*(ArgusTest.find(build_system_id=build_id).first() for build_id in build_ids))
        tests = [test for test in found if test]
        items = await self._items(tests, *await self._rows_for(tests))
        last_runs = await asyncio.gather(*(self._last_runs(test, runs) for test in tests))
        for item, item_runs in zip(items, last_runs):
            item["last_runs"] = item_runs
        return {
            "jobs": items,
            "missing": [build_id for build_id, test in zip(build_ids, found) if not test],
        }

    async def queue_run(self, run: PluginModelBase) -> bool:
        if run.status not in QUEUED_STATUSES or not run.test_id or not run.build_job_url:
            return False
        test = await ArgusTest.find(id=run.test_id).first()
        if not test or not test.enabled:
            return False
        row, group_row = await asyncio.gather(ArgusMonitoredTest.find(test_id=test.id).first(),
                                              ArgusMonitoredGroup.find(group_id=test.group_id).first())
        if not _status(row, group_row)["monitored"]:
            return False
        queued_at = uuid1()
        await ArgusInvestigationQueue(
            day=_queue_day(datetime_from_uuid1(queued_at)),
            queued_at=queued_at,
            run_id=run.id,
            run_type=run._plugin_name,
            test_id=test.id,
            build_id=run.build_id,
            build_url=run.build_job_url,
            build_number=run.build_number,
            status=run.status,
            end_time=run.end_time,
        ).save(ttl=QUEUE_TTL_SECONDS)
        return True

    async def queue_items(self, after: str | None, since: float | None, limit: int) -> dict:
        if not 1 <= limit <= MAX_QUEUE_LIMIT:
            raise DataValidationError(f"limit must be between 1 and {MAX_QUEUE_LIMIT}")
        now = datetime.now(UTC)
        floor = now - QUEUE_KEEP
        if since is not None and not math.isfinite(since):
            raise DataValidationError(f"since is not a time: {since}")
        if after:
            lower = _parse_cursor(after)
            start = datetime_from_uuid1(lower).replace(tzinfo=UTC)
        else:
            start = (datetime.fromtimestamp(min(max(since, floor.timestamp()), now.timestamp()), UTC)
                     if since is not None else now - QUEUE_DEFAULT_WINDOW)
            lower = min_uuid_from_time(start.timestamp())
        if start < floor:
            start, lower = floor, min_uuid_from_time(floor.timestamp())
        upper = min_uuid_from_time((now - QUEUE_SETTLE).timestamp())
        rows = []
        day = start.date()
        while day <= now.date() and len(rows) < limit:
            rows += await (ArgusInvestigationQueue.find(day=_queue_day(day), queued_at__gt=lower, queued_at__lt=upper)
                           .limit(limit - len(rows)).all())
            day += timedelta(days=1)
        return {
            "items": [self._queue_item(row) for row in rows],
            "cursor": rows[-1].queued_at if len(rows) == limit else max(lower, upper, key=datetime_from_uuid1),
        }

    @staticmethod
    def _queue_item(row: ArgusInvestigationQueue) -> dict:
        return {
            "cursor": row.queued_at,
            "queued_at": datetime_from_uuid1(row.queued_at).replace(tzinfo=UTC),
            "run_id": row.run_id,
            "run_type": row.run_type,
            "test_id": row.test_id,
            "build_id": row.build_id,
            "build_url": row.build_url,
            "build_number": row.build_number,
            "status": row.status,
            "end_time": row.end_time,
        }

    async def _switch(self, user: User | None, test: ArgusTest, on: bool, source: str,
                      row: ArgusMonitoredTest | None, group_row: ArgusMonitoredGroup | None) -> bool:
        added_by = user.id if user else None
        if on:
            if group_row:
                if row and row.excluded:
                    await row.delete()
                    return True
                return False
            if row and not row.excluded:
                return False
            await ArgusMonitoredTest(test_id=test.id, added_by=added_by, source=source).save()
            return True
        if group_row:
            if row and row.excluded:
                return False
            await ArgusMonitoredTest(test_id=test.id, added_by=added_by, source=source, excluded=True).save()
            return True
        if row:
            await row.delete()
            return not row.excluded
        return False

    async def _test(self, test_id: UUID) -> ArgusTest:
        try:
            return await ArgusTest.get(id=test_id)
        except DocumentNotFound as exc:
            raise MonitoredJobsException(f"Test {test_id} does not exist") from exc

    async def _rows_for(self, tests: list[ArgusTest]) -> tuple[TestRows, GroupRows]:
        rows, group_rows = await asyncio.gather(
            _find_in(ArgusMonitoredTest, "test_id", [test.id for test in tests]),
            _find_in(ArgusMonitoredGroup, "group_id", [test.group_id for test in tests]),
        )
        return {row.test_id: row for row in rows}, {row.group_id: row for row in group_rows}

    async def _all_items(self) -> list[dict]:
        test_rows = {row.test_id: row for row in await ArgusMonitoredTest.find().all()}
        group_rows = {row.group_id: row for row in await ArgusMonitoredGroup.find().all()}
        tests = {test.id: test for test in await _find_in(ArgusTest, "group_id", list(group_rows), filtering=True)}
        loose = [test_id for test_id in test_rows if test_id not in tests]
        tests.update({test.id: test for test in await _find_in(ArgusTest, "id", loose)})
        items = await self._items(list(tests.values()), test_rows, group_rows)
        return sorted(items, key=lambda item: (item["release"]["name"], item["group"]["name"], item["name"]))

    async def _last_runs(self, test: ArgusTest, runs: int) -> list[dict]:
        plugin = AVAILABLE_PLUGINS.get(test.plugin_name)
        if not plugin:
            return []
        rows = await plugin.model.find(build_id=test.build_system_id).only(*RUN_COLUMNS).limit(runs).all()
        return [{
            "run_id": row.id,
            "build_number": row.build_number,
            "status": row.status,
            "investigation_status": row.investigation_status,
            "start_time": row.start_time,
            "end_time": row.end_time,
            "url": f"{self._base_url}/test/{row.build_id}/{row.build_number}" if row.build_number else None,
        } for row in rows]

    async def _items(self, tests: list[ArgusTest], test_rows: TestRows, group_rows: GroupRows) -> list[dict]:
        groups = {group.id: group for group in await _find_in(ArgusGroup, "id", [test.group_id for test in tests])}
        releases = {release.id: release
                    for release in await _find_in(ArgusRelease, "id", [test.release_id for test in tests])}
        jenkins_base = (Config.load_yaml_config().get("JENKINS_URL") or "").rstrip("/")
        return [self._item(test, groups.get(test.group_id), releases.get(test.release_id), test_rows.get(test.id),
                           group_rows.get(test.group_id), jenkins_base) for test in tests]

    def _item(self, test: ArgusTest, group: ArgusGroup | None, release: ArgusRelease | None,
              row: ArgusMonitoredTest | None, group_row: ArgusMonitoredGroup | None, jenkins_base: str) -> dict:
        origin = row or group_row
        return {
            "test_id": test.id,
            "build_id": test.build_system_id,
            "name": test.name,
            "pretty_name": test.pretty_name,
            "plugin_name": test.plugin_name,
            "enabled": test.enabled,
            "test_metadata": test.test_metadata,
            "group": {
                "id": test.group_id,
                "name": group.name if group else "",
                "pretty_name": group.pretty_name if group else "",
            },
            "release": {"id": test.release_id, "name": release.name if release else ""},
            "argus_url": f"{self._base_url}/test/{test.id}/runs",
            "jenkins_url": self._jenkins_url(test, jenkins_base),
            **_status(row, group_row),
            "added_by": origin.added_by if origin else None,
            "added_at": origin.added_at if origin else None,
        }

    @staticmethod
    def _jenkins_url(test: ArgusTest, jenkins_base: str) -> str | None:
        if test.build_system_url:
            return test.build_system_url
        if not jenkins_base or not test.build_system_id:
            return None
        return jenkins_base + "".join(f"/job/{part}" for part in test.build_system_id.split("/")) + "/"

    @staticmethod
    def _haystack(item: dict) -> str:
        return " ".join((item["name"], item["pretty_name"] or "", item["build_id"] or "",
                         item["group"]["name"], item["group"]["pretty_name"] or "")).lower()

    @staticmethod
    def _check_found(kind: str, wanted: list[UUID], found: list[UUID]) -> None:
        if missing := set(wanted) - set(found):
            raise DataValidationError(f"{kind} not found: {', '.join(str(entity_id) for entity_id in missing)}")
