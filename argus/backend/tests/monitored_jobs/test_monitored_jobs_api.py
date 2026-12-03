import time

import pytest

from argus.backend.models.web import ArgusGroup, ArgusRelease, ArgusTest
from argus.backend.service.release_manager import ReleaseManagerService
from argus.backend.tests.conftest import g
from argus.backend.tests.util import client_post

ADMIN = "/admin/api/v1/monitored"
JOBS = "/api/v1/jobs"


@pytest.fixture
async def own_group(release_manager_service: ReleaseManagerService, release: ArgusRelease) -> ArgusGroup:
    name = f"mon_api_group_{time.time_ns()}"
    return await release_manager_service.create_group(name, name, build_system_id=f"{release.name}/{name}",
                                                      release_id=release.id)


@pytest.fixture
async def own_test(release_manager_service: ReleaseManagerService, own_group: ArgusGroup) -> ArgusTest:
    name = f"mon_api_test_{time.time_ns()}"
    return await release_manager_service.create_test(name, name, f"{own_group.build_system_id}/{name}", "",
                                                     group_id=own_group.id, release_id=own_group.release_id,
                                                     plugin_name="scylla-cluster-tests")


@pytest.fixture
def normal_user_identity():
    previous_roles = list(g.user.roles)
    g.user.roles = ["ROLE_USER"]
    yield
    g.user.roles = previous_roles


def ok(response) -> dict | list:
    assert response.status_code == 200, response.content
    body = response.json()
    assert body["status"] == "ok", body
    return body["response"]


def test_admin_adds_lists_and_removes_a_group(api_client, own_group, own_test):
    added = ok(client_post(api_client, f"{ADMIN}/add", {"group_ids": [str(own_group.id)], "source": "grid"}))
    assert added == {"tests": 0, "groups": 1, "already": 0, "skipped_disabled": 0}

    page = ok(api_client.get(ADMIN, params={"query": own_group.name, "offset": 0, "limit": 1}))
    assert page["total"] == 1
    assert page["items"][0]["test_id"] == str(own_test.id)

    removed = ok(client_post(api_client, f"{ADMIN}/remove", {"group_ids": [str(own_group.id)]}))
    assert removed == {"tests": 0, "groups": 1}
    assert ok(api_client.get(ADMIN, params={"query": own_group.name}))["total"] == 0


def test_zeus_reads_the_list_a_job_and_a_summary(api_client, own_group, own_test):
    ok(client_post(api_client, f"{ADMIN}/add", {"test_ids": [str(own_test.id)], "source": "search"}))

    items = ok(api_client.get(f"{JOBS}/monitored"))["items"]
    [item] = [item for item in items if item["test_id"] == str(own_test.id)]
    assert item["build_id"] == own_test.build_system_id
    assert item["argus_url"] == f"http://testserver/test/{own_test.id}/runs"

    job = ok(api_client.get(f"{JOBS}/by-build/{own_test.build_system_id}"))
    assert job["test_id"] == str(own_test.id)
    assert job["monitored"] is True

    summary = ok(client_post(api_client, f"{JOBS}/summary", {"build_ids": [own_test.build_system_id, "no/such"]}))
    assert [job["test_id"] for job in summary["jobs"]] == [str(own_test.id)]
    assert summary["missing"] == ["no/such"]


def test_unknown_build_answers_an_error(api_client):
    body = api_client.get(f"{JOBS}/by-build/no/such/job").json()
    assert body["status"] == "error"


@pytest.mark.parametrize("method,path", [("get", ADMIN), ("post", f"{ADMIN}/add"), ("post", f"{ADMIN}/remove")])
def test_admin_routes_refuse_a_normal_user(api_client, normal_user_identity, method, path):
    response = api_client.get(path) if method == "get" else client_post(api_client, path, {})
    assert response.status_code == 403


def test_jobs_routes_need_a_user(anon_client):
    assert anon_client.get(f"{JOBS}/monitored").status_code == 403


def test_a_normal_user_switches_a_test(api_client, normal_user_identity, own_test):
    on = ok(client_post(api_client, f"{JOBS}/monitor/{own_test.id}", {"monitored": True}))
    read = ok(api_client.get(f"{JOBS}/monitor/{own_test.id}"))
    off = ok(client_post(api_client, f"{JOBS}/monitor/{own_test.id}", {"monitored": False}))

    assert (on["monitored"], on["through_group"]) == (True, False)
    assert read == on
    assert off["monitored"] is False


def test_a_normal_user_excludes_a_test_of_a_monitored_group(api_client, own_group, own_test):
    ok(client_post(api_client, f"{ADMIN}/add", {"group_ids": [str(own_group.id)], "source": "grid"}))
    g.user.roles, previous = ["ROLE_USER"], list(g.user.roles)
    try:
        state = ok(client_post(api_client, f"{JOBS}/monitor/{own_test.id}", {"monitored": False}))
    finally:
        g.user.roles = previous

    assert (state["monitored"], state["excluded"]) == (False, True)
    assert state["group"]["id"] == str(own_group.id)


def test_monitor_routes_need_a_user(anon_client, own_test):
    assert anon_client.get(f"{JOBS}/monitor/{own_test.id}").status_code == 403
