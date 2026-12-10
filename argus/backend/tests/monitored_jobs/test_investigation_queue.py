import time
from dataclasses import asdict
from types import SimpleNamespace
from datetime import timedelta
from unittest.mock import patch
from uuid import UUID, uuid4

import pytest
from cassandra.cluster import NoHostAvailable
from cassandra.util import datetime_from_uuid1, min_uuid_from_time

from argus.backend.error_handlers import DataValidationError
from argus.backend.models.monitored import ArgusInvestigationQueue
from argus.backend.models.web import ArgusGroup, ArgusRelease, ArgusTest
from argus.backend.service import monitored_jobs
from argus.backend.service.client_service import ClientService
from argus.backend.service.monitored_jobs import MonitoredJobsService
from argus.backend.service.release_manager import ReleaseManagerService
from argus.backend.tests.conftest import g
from argus.backend.tests.util import get_fake_test_run

JOBS = "/api/v1/jobs"


async def make_test(service: ReleaseManagerService, group: ArgusGroup) -> ArgusTest:
    name = f"queue_test_{time.time_ns()}"
    return await service.create_test(name, name, f"{group.build_system_id}/{name}", "", group_id=group.id,
                                     release_id=group.release_id, plugin_name="scylla-cluster-tests")


@pytest.fixture(autouse=True)
def no_settle(monkeypatch):
    monkeypatch.setattr(monitored_jobs, "QUEUE_SETTLE", timedelta(0))


@pytest.fixture
async def own_group(release_manager_service: ReleaseManagerService, release: ArgusRelease) -> ArgusGroup:
    name = f"queue_group_{time.time_ns()}"
    return await release_manager_service.create_group(name, name, build_system_id=f"{release.name}/{name}",
                                                      release_id=release.id)


@pytest.fixture
async def own_test(release_manager_service: ReleaseManagerService, own_group: ArgusGroup) -> ArgusTest:
    return await make_test(release_manager_service, own_group)


async def finalize(client_service: ClientService, test: ArgusTest, status: str, build_number: int = 42) -> str:
    run_type, run = get_fake_test_run(test=test, job_url=f"https://jenkins.example.com/job/x/{build_number}/")
    await client_service.submit_run(run_type, asdict(run))
    await client_service.update_run_status(run_type, UUID(run.run_id), status)
    assert await client_service.finish_run(run_type, UUID(run.run_id)) == "Finalized"
    return run.run_id


async def queued(since: float, run_ids: set[str]) -> list[dict]:
    page = await MonitoredJobsService().queue_items(after=None, since=since, limit=500)
    return [item for item in page["items"] if str(item["run_id"]) in run_ids]


async def test_a_failed_run_of_a_monitored_test_is_queued_at_finalize(client_service, own_test):
    since = time.time() - 1
    await MonitoredJobsService().set_state(g.user, own_test.id, True)

    run_id = await finalize(client_service, own_test, "failed")

    [item] = await queued(since, {run_id})
    assert item["test_id"] == own_test.id
    assert item["build_id"] == own_test.build_system_id
    assert item["build_url"] == "https://jenkins.example.com/job/x/42/"
    assert item["build_number"] == 42
    assert item["status"] == "failed"
    assert item["run_type"] == "scylla-cluster-tests"


async def test_passed_unmonitored_and_excluded_runs_stay_out(client_service, release_manager_service, release,
                                                              own_group, own_test):
    since = time.time() - 1
    service = MonitoredJobsService()
    other_name = f"queue_other_{time.time_ns()}"
    other_group = await release_manager_service.create_group(other_name, other_name,
                                                             build_system_id=f"{release.name}/{other_name}",
                                                             release_id=release.id)
    excluded = await make_test(release_manager_service, own_group)
    unmonitored = await make_test(release_manager_service, other_group)
    await service.add(g.user, test_ids=[], group_ids=[own_group.id], plan_ids=[], view_ids=[], source="grid")
    await service.set_state(g.user, excluded.id, False)

    run_ids = {
        await finalize(client_service, own_test, "passed"),
        await finalize(client_service, excluded, "failed"),
        await finalize(client_service, unmonitored, "failed"),
    }
    through_group = await finalize(client_service, own_test, "test_error")

    assert [str(item["run_id"]) for item in await queued(since, run_ids | {through_group})] == [through_group]


async def test_a_read_after_the_cursor_returns_only_newer_runs(client_service, own_test):
    service = MonitoredJobsService()
    await service.set_state(g.user, own_test.id, True)
    first = await finalize(client_service, own_test, "failed", build_number=1)
    page = await service.queue_items(after=None, since=time.time() - 60, limit=500)
    assert first in {str(item["run_id"]) for item in page["items"]}

    second = await finalize(client_service, own_test, "error", build_number=2)
    after = await service.queue_items(after=str(page["cursor"]), since=None, limit=500)

    ids = [str(item["run_id"]) for item in after["items"]]
    assert second in ids and first not in ids
    assert datetime_from_uuid1(after["cursor"]) >= datetime_from_uuid1(after["items"][-1]["cursor"])


async def test_a_full_page_ends_on_its_last_item_and_a_short_one_on_the_window(client_service, own_test):
    service = MonitoredJobsService()
    await service.set_state(g.user, own_test.id, True)
    await finalize(client_service, own_test, "failed", build_number=1)
    await finalize(client_service, own_test, "aborted", build_number=2)
    since = time.time() - 60

    full = await service.queue_items(after=None, since=since, limit=1)
    short = await service.queue_items(after=str(full["cursor"]), since=None, limit=500)

    assert full["cursor"] == full["items"][-1]["cursor"]
    assert "aborted" in {item["status"] for item in short["items"]}
    empty = await service.queue_items(after=str(short["cursor"]), since=None, limit=500)
    assert empty["items"] == []
    assert datetime_from_uuid1(empty["cursor"]) >= datetime_from_uuid1(short["cursor"])


async def test_finalize_survives_a_database_failure_in_the_queue(client_service, own_test):
    with patch.object(MonitoredJobsService, "queue_run", side_effect=NoHostAvailable("down", {})):
        await finalize(client_service, own_test, "failed")


@pytest.mark.parametrize("kwargs", [
    {"after": "not-a-uuid", "since": None, "limit": 10},
    {"after": str(uuid4()), "since": None, "limit": 10},
    {"after": None, "since": None, "limit": 0},
    {"after": None, "since": None, "limit": 501},
    {"after": None, "since": float("nan"), "limit": 10},
])
async def test_a_bad_read_is_refused(kwargs):
    with pytest.raises(DataValidationError):
        await MonitoredJobsService().queue_items(**kwargs)


@pytest.mark.parametrize("old", [
    {"after": None, "since": time.time() - 30 * 24 * 3600},
    {"after": str(min_uuid_from_time(time.time() - 30 * 24 * 3600)), "since": None},
    {"after": None, "since": 1e20},
])
async def test_an_old_or_far_read_spans_at_most_eight_days(client_service, own_test, old):
    await MonitoredJobsService().set_state(g.user, own_test.id, True)
    run_id = await finalize(client_service, own_test, "failed")

    with patch.object(ArgusInvestigationQueue, "find", side_effect=ArgusInvestigationQueue.find) as find:
        page = await MonitoredJobsService().queue_items(**old, limit=500)

    assert find.call_count <= 8
    if old["since"] != 1e20:
        assert run_id in {str(item["run_id"]) for item in page["items"]}


async def test_a_run_queued_within_the_settle_window_waits_for_the_next_read(client_service, own_test,
                                                                              monkeypatch):
    since = time.time() - 1
    await MonitoredJobsService().set_state(g.user, own_test.id, True)
    run_id = await finalize(client_service, own_test, "failed")

    monkeypatch.setattr(monitored_jobs, "QUEUE_SETTLE", timedelta(seconds=30))
    assert await queued(since, {run_id}) == []
    monkeypatch.setattr(monitored_jobs, "QUEUE_SETTLE", timedelta(0))
    assert [str(item["run_id"]) for item in await queued(since, {run_id})] == [run_id]


async def test_a_run_without_a_build_url_is_not_queued(own_test):
    await MonitoredJobsService().set_state(g.user, own_test.id, True)
    run = SimpleNamespace(status="failed", test_id=own_test.id, build_job_url=None)

    assert await MonitoredJobsService().queue_run(run) is False


def test_zeus_reads_the_queue(api_client):
    body = api_client.get(f"{JOBS}/queue", params={"since": time.time() - 60, "limit": 5}).json()

    assert body["status"] == "ok", body
    assert set(body["response"]) == {"items", "cursor"}
