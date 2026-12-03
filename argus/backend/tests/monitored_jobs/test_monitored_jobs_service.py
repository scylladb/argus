import time
import uuid
from dataclasses import asdict

import pytest

from argus.backend.error_handlers import DataValidationError
from argus.backend.models.web import ArgusGroup, ArgusRelease, ArgusTest
from argus.backend.service.monitored_jobs import MonitoredJobsException, MonitoredJobsService
from argus.backend.service.release_manager import ReleaseManagerService
from argus.backend.tests.conftest import g
from argus.backend.tests.util import get_fake_test_run
from argus.backend.util.config import Config


@pytest.fixture
async def own_group(release_manager_service: ReleaseManagerService, release: ArgusRelease) -> ArgusGroup:
    name = f"mon_group_{time.time_ns()}"
    return await release_manager_service.create_group(name, name, build_system_id=f"{release.name}/{name}",
                                                      release_id=release.id)


async def make_test(service: ReleaseManagerService, group: ArgusGroup, build_url: str = "") -> ArgusTest:
    name = f"mon_test_{time.time_ns()}"
    return await service.create_test(name, name, f"{group.build_system_id}/{name}", build_url,
                                     group_id=group.id, release_id=group.release_id,
                                     plugin_name="scylla-cluster-tests")


def create_plan(api_client, release: ArgusRelease, tests: list[ArgusTest], groups: list[ArgusGroup]) -> dict:
    payload = {
        "name": f"mon_plan_{uuid.uuid4().hex[:8]}",
        "description": "monitored jobs",
        "owner": str(g.user.id),
        "participants": [],
        "target_version": "9.9",
        "release_id": str(release.id),
        "tests": [str(test.id) for test in tests],
        "groups": [str(group.id) for group in groups],
        "assignments": {},
    }
    body = api_client.post("/api/v1/planning/plan/create", json=payload).json()
    assert body["status"] == "ok", body
    return body["response"]


def monitored_ids(items: list[dict]) -> set[str]:
    return {str(item["test_id"]) for item in items}


async def listed(service: MonitoredJobsService, group: ArgusGroup) -> set[str]:
    page = await service.list_items(query=group.name, release_id=None, offset=0, limit=200)
    return monitored_ids(page["items"])


def add_kwargs(**kwargs) -> dict:
    return {"test_ids": [], "group_ids": [], "plan_ids": [], "view_ids": [], "source": "grid"} | kwargs


async def zeus_ids(service: MonitoredJobsService) -> set[str]:
    return monitored_ids(await service.monitored_items())


async def test_group_add_stores_the_group_and_follows_new_tests(release_manager_service, own_group):
    service = MonitoredJobsService()
    first = await make_test(release_manager_service, own_group)

    result = await service.add(g.user, **add_kwargs(group_ids=[own_group.id]))
    later = await make_test(release_manager_service, own_group)

    assert result == {"tests": 0, "groups": 1, "already": 0, "skipped_disabled": 0}
    assert await listed(service, own_group) == {str(first.id), str(later.id)}
    assert (await service.state(later.id))["through_group"] is True


async def test_disabled_tests_and_groups_stay_out(release_manager_service, own_group):
    service = MonitoredJobsService()
    enabled = await make_test(release_manager_service, own_group)
    disabled = await make_test(release_manager_service, own_group)
    await release_manager_service.toggle_test_enabled(disabled.id, False)
    await service.add(g.user, **add_kwargs(group_ids=[own_group.id]))
    await release_manager_service.toggle_group_enabled(own_group.id, False)

    again = await service.add(g.user, **add_kwargs(test_ids=[disabled.id]))

    assert again["skipped_disabled"] == 1
    assert str(enabled.id) in await zeus_ids(service)
    assert str(disabled.id) not in await zeus_ids(service)


async def test_disabled_group_is_skipped(release_manager_service, own_group):
    await release_manager_service.toggle_group_enabled(own_group.id, False)

    result = await MonitoredJobsService().add(g.user, **add_kwargs(group_ids=[own_group.id]))

    assert result == {"tests": 0, "groups": 0, "already": 0, "skipped_disabled": 1}


async def test_second_add_counts_what_is_monitored(release_manager_service, own_group):
    service = MonitoredJobsService()
    test = await make_test(release_manager_service, own_group)
    await service.add(g.user, **add_kwargs(test_ids=[test.id], group_ids=[own_group.id]))

    result = await service.add(g.user, **add_kwargs(test_ids=[test.id], group_ids=[own_group.id]))

    assert result == {"tests": 0, "groups": 0, "already": 2, "skipped_disabled": 0}


async def test_plan_add_stores_its_tests_and_groups(api_client, release_manager_service, release, own_group):
    service = MonitoredJobsService()
    other_group = await release_manager_service.create_group(f"mon_other_{time.time_ns()}", "other",
                                                             build_system_id=f"{release.name}/other",
                                                             release_id=release.id)
    single = await make_test(release_manager_service, other_group)
    in_group = await make_test(release_manager_service, own_group)
    plan = create_plan(api_client, release, tests=[single], groups=[own_group])

    result = await service.add(g.user, **add_kwargs(plan_ids=[uuid.UUID(plan["id"])], source=f"plan:{plan['id']}"))

    assert result == {"tests": 1, "groups": 1, "already": 0, "skipped_disabled": 0}
    assert await listed(service, own_group) == {str(in_group.id)}
    assert await listed(service, other_group) == {str(single.id)}


async def test_view_add_stores_its_groups_and_other_tests(api_client, release_manager_service, release, own_group):
    service = MonitoredJobsService()
    other_group = await release_manager_service.create_group(f"mon_view_{time.time_ns()}", "view",
                                                             build_system_id=f"{release.name}/view",
                                                             release_id=release.id)
    single = await make_test(release_manager_service, other_group)
    await make_test(release_manager_service, own_group)
    plan = create_plan(api_client, release, tests=[single], groups=[own_group])

    result = await service.add(g.user, **add_kwargs(view_ids=[uuid.UUID(plan["view_id"])], source="view"))

    assert result == {"tests": 1, "groups": 1, "already": 0, "skipped_disabled": 0}


async def test_unknown_plan_is_refused():
    with pytest.raises(DataValidationError):
        await MonitoredJobsService().add(g.user, **add_kwargs(plan_ids=[uuid.uuid1()], source="plan"))


async def test_excluding_a_test_of_a_monitored_group(release_manager_service, own_group):
    service = MonitoredJobsService()
    kept = await make_test(release_manager_service, own_group)
    left_out = await make_test(release_manager_service, own_group)
    await service.add(g.user, **add_kwargs(group_ids=[own_group.id]))

    state = await service.set_state(g.user, left_out.id, monitored=False)

    assert state == {"monitored": False, "through_group": True, "excluded": True,
                     "group": {"id": own_group.id, "name": own_group.name, "pretty_name": own_group.pretty_name}}
    assert str(left_out.id) not in await zeus_ids(service)
    assert str(kept.id) in await zeus_ids(service)
    page = await service.list_items(own_group.name, None, 0, 10)
    assert {item["test_id"]: item["excluded"] for item in page["items"]} == {kept.id: False, left_out.id: True}


async def test_switching_an_excluded_test_on_clears_the_exclusion(release_manager_service, own_group):
    service = MonitoredJobsService()
    test = await make_test(release_manager_service, own_group)
    await service.add(g.user, **add_kwargs(group_ids=[own_group.id]))
    await service.set_state(g.user, test.id, monitored=False)

    state = await service.set_state(g.user, test.id, monitored=True)
    await service.remove(test_ids=[], group_ids=[own_group.id])

    assert state["monitored"] is True and state["excluded"] is False
    assert (await service.state(test.id))["monitored"] is False


async def test_switching_a_test_without_a_group(release_manager_service, own_group):
    service = MonitoredJobsService()
    test = await make_test(release_manager_service, own_group)

    on = await service.set_state(g.user, test.id, monitored=True)
    off = await service.set_state(g.user, test.id, monitored=False)

    assert (on["monitored"], on["through_group"]) == (True, False)
    assert (off["monitored"], off["excluded"]) == (False, False)


async def test_remove_by_group_drops_the_group_its_tests_and_exclusions(release_manager_service, own_group):
    service = MonitoredJobsService()
    direct = await make_test(release_manager_service, own_group)
    excluded = await make_test(release_manager_service, own_group)
    await service.add(g.user, **add_kwargs(test_ids=[direct.id]))
    await service.add(g.user, **add_kwargs(group_ids=[own_group.id]))
    await service.set_state(g.user, excluded.id, monitored=False)

    removed = await service.remove(test_ids=[], group_ids=[own_group.id])

    assert removed == {"tests": 2, "groups": 1}
    assert await listed(service, own_group) == set()


async def test_deleting_a_test_forgets_it(release_manager_service, own_group):
    service = MonitoredJobsService()
    kept = await make_test(release_manager_service, own_group)
    deleted = await make_test(release_manager_service, own_group)
    await service.add(g.user, **add_kwargs(test_ids=[kept.id, deleted.id]))

    await release_manager_service.delete_test(deleted.id)

    assert await service.remove(test_ids=[deleted.id], group_ids=[]) == {"tests": 0, "groups": 0}
    assert await listed(service, own_group) == {str(kept.id)}


async def test_deleting_a_group_forgets_it(release_manager_service, own_group):
    service = MonitoredJobsService()
    await make_test(release_manager_service, own_group)
    await service.add(g.user, **add_kwargs(group_ids=[own_group.id]))

    await release_manager_service.delete_group(own_group.id)

    assert await service.remove(test_ids=[], group_ids=[own_group.id]) == {"tests": 0, "groups": 0}


async def test_item_derives_the_jenkins_url_without_a_build_url(monkeypatch, release_manager_service, own_group):
    monkeypatch.setitem(Config.load_yaml_config(), "JENKINS_URL", "https://jenkins.example.com/")
    service = MonitoredJobsService(base_url="https://argus.example.com/")
    derived = await make_test(release_manager_service, own_group)
    given = await make_test(release_manager_service, own_group, build_url="https://ci.example.com/job/given/")
    await service.add(g.user, **add_kwargs(group_ids=[own_group.id]))

    items = {item["test_id"]: item for item in (await service.list_items(own_group.name, None, 0, 10))["items"]}

    expected = "https://jenkins.example.com" + "".join(f"/job/{part}" for part in derived.build_system_id.split("/"))
    assert items[derived.id]["jenkins_url"] == expected + "/"
    assert items[given.id]["jenkins_url"] == "https://ci.example.com/job/given/"
    assert items[derived.id]["argus_url"] == f"https://argus.example.com/test/{derived.id}/runs"
    assert items[derived.id]["group"]["id"] == own_group.id
    assert items[derived.id]["monitored"] is True


async def test_list_pages_and_filters(release_manager_service, release, own_group):
    service = MonitoredJobsService()
    tests = [await make_test(release_manager_service, own_group) for _ in range(3)]
    await service.add(g.user, **add_kwargs(group_ids=[own_group.id]))

    first = await service.list_items(own_group.name, release.id, 0, 2)
    second = await service.list_items(own_group.name, release.id, 2, 2)
    by_name = await service.list_items(tests[1].name, None, 0, 10)
    other_release = await service.list_items(own_group.name, uuid.uuid4(), 0, 10)

    assert first["total"] == 3
    assert [item["name"] for item in first["items"] + second["items"]] == sorted(test.name for test in tests)
    assert [item["test_id"] for item in by_name["items"]] == [tests[1].id]
    assert other_release["total"] == 0


async def test_monitored_items_skip_a_disabled_test(release_manager_service, own_group):
    service = MonitoredJobsService()
    kept = await make_test(release_manager_service, own_group)
    disabled = await make_test(release_manager_service, own_group)
    await service.add(g.user, **add_kwargs(group_ids=[own_group.id]))
    await release_manager_service.toggle_test_enabled(disabled.id, False)

    ids = {item["test_id"] for item in await service.monitored_items()}

    assert kept.id in ids
    assert disabled.id not in ids


async def test_summary_returns_last_runs_and_missing(client_service, release_manager_service, own_group):
    service = MonitoredJobsService(base_url="https://argus.example.com")
    test = await make_test(release_manager_service, own_group)
    run_type, run = get_fake_test_run(test=test, job_url="https://jenkins.example.com/job/x/7")
    await client_service.submit_run(run_type, asdict(run))

    summary = await service.summary([test.build_system_id, "no/such/job"], runs=5)

    assert summary["missing"] == ["no/such/job"]
    [job] = summary["jobs"]
    assert job["monitored"] is False
    [last] = job["last_runs"]
    assert str(last["run_id"]) == run.run_id
    assert last["build_number"] == 7
    assert last["url"] == f"https://argus.example.com/test/{test.build_system_id}/7"


async def test_summary_refuses_too_many_build_ids():
    with pytest.raises(DataValidationError):
        await MonitoredJobsService().summary([f"job/{index}" for index in range(101)], runs=5)


async def test_by_build_finds_a_test_and_refuses_an_unknown_one(release_manager_service, own_group):
    service = MonitoredJobsService()
    test = await make_test(release_manager_service, own_group)

    item = await service.by_build(test.build_system_id)

    assert item["test_id"] == test.id
    with pytest.raises(MonitoredJobsException):
        await service.by_build("no/such/job")


async def test_a_test_named_with_its_group_keeps_its_own_entry(release_manager_service, own_group):
    service = MonitoredJobsService()
    named = await make_test(release_manager_service, own_group)

    result = await service.add(g.user, **add_kwargs(test_ids=[named.id], group_ids=[own_group.id]))
    await service.remove(test_ids=[], group_ids=[own_group.id])

    assert result == {"tests": 1, "groups": 1, "already": 0, "skipped_disabled": 0}
    assert (await service.state(named.id))["monitored"] is False


async def test_moving_tests_out_of_a_deleted_group_clears_their_exclusions(release_manager_service, release,
                                                                          own_group):
    service = MonitoredJobsService()
    target = await release_manager_service.create_group(f"mon_target_{time.time_ns()}", "target",
                                                        build_system_id=f"{release.name}/target",
                                                        release_id=release.id)
    excluded = await make_test(release_manager_service, own_group)
    direct = await make_test(release_manager_service, own_group)
    await service.add(g.user, **add_kwargs(test_ids=[direct.id]))
    await service.add(g.user, **add_kwargs(group_ids=[own_group.id, target.id]))
    await service.set_state(g.user, excluded.id, monitored=False)

    await release_manager_service.delete_group(own_group.id, delete_tests=False, new_group_id=target.id)

    moved = await service.state(excluded.id)
    assert (moved["monitored"], moved["excluded"], moved["group"]["id"]) == (True, False, target.id)
    assert (await service.state(direct.id))["monitored"] is True
