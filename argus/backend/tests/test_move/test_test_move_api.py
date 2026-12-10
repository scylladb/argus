"""Moving a job and its history to another build id.

- ``POST /api/v1/test/{test_id}/move/preview``
- ``POST /api/v1/test/{test_id}/move``
"""

import time
from uuid import UUID, uuid4

import jenkins
import pytest

from argus.backend.service.jenkins_service import JenkinsService
from argus.backend.service import test_move
from argus.backend.tests.jenkins_service.fake_jenkins import FakeJenkinsTree, job_url
from argus.backend.tests.util import client_post
from argus.client.generic_result import ColumnMetadata, ResultType, Status, StaticGenericResultTable

ADMIN_PREFIX = "/admin/api/v1"
API_PREFIX = "/api/v1"
SCT = "scylla-cluster-tests"


class MoveResultTable(StaticGenericResultTable):
    class Meta:
        name = "Move Table"
        description = "Move Table Description"
        Columns = [ColumnMetadata(name="metric", unit="ms", type=ResultType.FLOAT, higher_is_better=False)]


class FailingRenameJenkins(FakeJenkinsTree):
    def rename_job(self, from_name, to_name):
        raise jenkins.JenkinsException("permission denied")


class FailingDeleteJenkins(FakeJenkinsTree):
    def delete_job(self, name):
        raise jenkins.JenkinsException("permission denied")


def _unique(prefix: str) -> str:
    return f"{prefix}_{time.time_ns()}"


def _mark_editable(api_client, release, user_editable=True):
    resp = client_post(api_client, f"{ADMIN_PREFIX}/release/set_user_editable",
                       {"release_id": str(release.id), "user_editable": user_editable})
    assert resp.json()["status"] == "ok", resp.text


async def _make_release(release_manager_service, api_client, editable=True):
    name = _unique("move_rel")
    release = await release_manager_service.create_release(name, name, False)
    _mark_editable(api_client, release, editable)
    group_name = _unique("grp")
    group = await release_manager_service.create_group(group_name, group_name, f"{name}/{group_name}", release.id)
    return release, group


async def _make_test(release_manager_service, release, group, plugin_name=SCT, name=None):
    name = name or f"job_{uuid4().hex[:12]}"
    build_id = f"{group.build_system_id}/{name}"
    return await release_manager_service.create_test(name, name, build_id, job_url(build_id), group.id, release.id,
                                                     plugin_name)


@pytest.fixture
async def editable(release_manager_service, api_client):
    return await _make_release(release_manager_service, api_client)


@pytest.fixture(autouse=True)
def fake_jenkins(monkeypatch):
    fake = FakeJenkinsTree()

    def factory():
        service = object.__new__(JenkinsService)
        service._jenkins = fake
        return service

    monkeypatch.setattr("argus.backend.service.test_move.JenkinsService", factory)
    return fake


def _register_jobs(fake: FakeJenkinsTree, *build_ids: str):
    for build_id in build_ids:
        parts = build_id.split("/")
        fake.items.update("/".join(parts[:depth]) for depth in range(1, len(parts) + 1))


def _submit_sct_run(api_client, test, build_number=1) -> str:
    run_id = str(uuid4())
    payload = {
        "run_id": run_id,
        "job_name": test.build_system_id,
        "job_url": f"{test.build_system_url}{build_number}/",
        "started_by": "move_user",
        "commit_id": "deadbeef",
        "origin_url": "http://example.com/repo.git",
        "branch_name": "main",
        "sct_config": {"cluster_backend": "aws", "n_db_nodes": "3"},
        "schema_version": "v8",
    }
    resp = api_client.post(f"{API_PREFIX}/client/testrun/{SCT}/submit", json=payload)
    assert resp.json()["status"] == "ok", resp.text
    return run_id


def _submit_generic_run(api_client, test, build_number=1) -> str:
    run_id = str(uuid4())
    payload = {
        "run_id": run_id,
        "build_id": test.build_system_id,
        "build_url": f"{test.build_system_url}{build_number}/",
        "started_by": "move_user",
        "scylla_version": None,
        "sub_type": "pytest",
    }
    resp = api_client.post(f"{API_PREFIX}/client/testrun/generic/submit", json=payload)
    assert resp.json()["status"] == "ok", resp.text
    return run_id


async def _submit_results(client_service, run_id):
    table = MoveResultTable()
    table.sut_timestamp = 123
    table.add_result(column="metric", row="row1", value=1.5, status=Status.UNSET)
    response = await client_service.submit_results(SCT, UUID(run_id), table.as_dict())
    assert response["status"] == "ok", response


def _post_comment(api_client, test, run_id):
    resp = client_post(api_client, f"{API_PREFIX}/test/{test.id}/run/{run_id}/comments/submit",
                       {"message": "moves along", "reactions": {}, "mentions": []})
    assert resp.json()["status"] == "ok", resp.text


def _ok(resp):
    body = resp.json()
    assert body["status"] == "ok", resp.text
    return body["response"]


def _preview(api_client, test, **body):
    return _ok(client_post(api_client, f"{API_PREFIX}/test/{test.id}/move/preview", body))


def _move(api_client, test, **body):
    return client_post(api_client, f"{API_PREFIX}/test/{test.id}/move", body).json()


def _runs(api_client, test_id) -> dict[str, dict]:
    return {run["id"]: run for run in _ok(api_client.get(f"{API_PREFIX}/test/{test_id}/runs?limit=100"))}


def _by_build(api_client, build_id, build_number) -> set[str]:
    body = api_client.get(f"{API_PREFIX}/test/{build_id}/{build_number}").json()
    if body["status"] != "ok":
        return set()
    return {run["run_id"] for run in body["response"]["runs"]}


def _test_details(api_client, test_id):
    return api_client.get(f"{API_PREFIX}/test/{test_id}/details").json()


def _references(preview) -> dict[str, dict]:
    return {reference["table"]: reference for reference in preview["references"]}


def _create_plan(api_client, release, tests):
    payload = {
        "name": _unique("move_plan"),
        "description": "move plan",
        "owner": str(uuid4()),
        "participants": [],
        "target_version": "1.0",
        "release_id": str(release.id),
        "tests": [str(test.id) for test in tests],
        "groups": [],
        "assignments": {},
    }
    return _ok(client_post(api_client, f"{API_PREFIX}/planning/plan/create", payload))


def _plan(api_client, plan_id):
    return _ok(api_client.get(f"{API_PREFIX}/planning/plan/{plan_id}/get"))


def _create_view(api_client, tests):
    return _ok(client_post(api_client, f"{API_PREFIX}/views/create", {
        "name": _unique("move_view"), "items": [f"test:{test.id}" for test in tests], "settings": "[]"}))


def _view(api_client, view_id):
    return _ok(api_client.get(f"{API_PREFIX}/views/get?viewId={view_id}"))


async def test_preview_of_a_merge_lists_runs_references_and_collisions(api_client, release_manager_service, editable,
                                                                       fake_jenkins):
    release, group = editable
    source = await _make_test(release_manager_service, release, group)
    target = await _make_test(release_manager_service, release, group)
    _register_jobs(fake_jenkins, source.build_system_id)
    source_runs = [_submit_sct_run(api_client, source, n) for n in (1, 2)]
    _submit_sct_run(api_client, target, 1)
    _post_comment(api_client, source, source_runs[0])

    preview = _preview(api_client, source, targetTestId=str(target.id))

    assert preview["mode"] == "merge"
    assert preview["blockers"] == []
    assert preview["target"]["id"] == str(target.id)
    assert {run["id"] for run in preview["runs"]} == set(source_runs)
    assert preview["build_number_collisions"] == [1]
    assert preview["jenkins"] == {"action": "delete", "source": source.build_system_id, "target": None, "note": None}
    assert any("deletes its builds" in warning for warning in preview["warnings"])
    references = _references(preview)
    assert references["cost rollups"]["count"] == 2
    assert references["run comments"]["count"] == 1
    assert references["events"]["count"] >= 1


async def test_a_typed_build_id_of_an_existing_job_resolves_to_a_merge(api_client, release_manager_service, editable):
    release, group = editable
    source = await _make_test(release_manager_service, release, group)
    target = await _make_test(release_manager_service, release, group)

    preview = _preview(api_client, source, buildId=f" {target.build_system_id} ")

    assert preview["mode"] == "merge"
    assert preview["target"]["id"] == str(target.id)
    assert preview["jenkins"]["action"] == "skip-missing"


async def test_the_moved_job_can_be_addressed_by_its_build_id(api_client, release_manager_service, editable):
    release, group = editable
    source = await _make_test(release_manager_service, release, group)
    target = await _make_test(release_manager_service, release, group)
    run_id = _submit_sct_run(api_client, source)
    path = f"{API_PREFIX}/test/{source.build_system_id}/move"
    body = {"buildId": target.build_system_id}

    preview = _ok(client_post(api_client, f"{path}/preview", body))
    result = _ok(client_post(api_client, path, body))

    assert preview["source"]["id"] == str(source.id)
    assert result["test_id"] == str(target.id)
    assert set(_runs(api_client, target.id)) == {run_id}
    missing = client_post(api_client, f"{API_PREFIX}/test/{group.build_system_id}/nothing/move/preview", body).json()
    assert missing["status"] == "error"
    assert "does not exist" in missing["response"]["message"]


async def test_merge_moves_runs_and_references_and_deletes_the_source(api_client, release_manager_service,
                                                                      client_service, editable, fake_jenkins):
    release, group = editable
    source = await _make_test(release_manager_service, release, group)
    target = await _make_test(release_manager_service, release, group)
    _register_jobs(fake_jenkins, source.build_system_id, target.build_system_id)
    source_runs = [_submit_sct_run(api_client, source, n) for n in (1, 2)]
    target_run = _submit_sct_run(api_client, target, 1)
    _post_comment(api_client, source, source_runs[0])
    await _submit_results(client_service, source_runs[0])
    plan = _create_plan(api_client, release, [source, target])
    view = _create_view(api_client, [source])
    _ok(client_post(api_client, f"{API_PREFIX}/release/schedules/comment/update", {
        "releaseId": str(release.id), "groupId": str(group.id), "testId": str(source.id),
        "newComment": "planner note"}))
    preview = _preview(api_client, source, targetTestId=str(target.id))

    result = _move(api_client, source, targetTestId=str(target.id))

    assert result["status"] == "ok", result
    assert result["response"] == {"mode": "merge", "test_id": str(target.id), "build_id": target.build_system_id,
                                  "runs_moved": 2}
    assert _test_details(api_client, source.id)["status"] == "error"
    assert fake_jenkins.calls == [("delete", source.build_system_id)]
    assert target.build_system_id in fake_jenkins.items
    runs = _runs(api_client, target.id)
    assert set(runs) == {*source_runs, target_run}
    assert {runs[run_id]["test_id"] for run_id in source_runs} == {str(target.id)}
    assert {run["build_id"] for run in runs.values()} == {target.build_system_id}
    assert runs[source_runs[0]]["build_job_url"] == f"{source.build_system_url}1/"
    assert _by_build(api_client, target.build_system_id, 1) == {source_runs[0], target_run}
    assert _by_build(api_client, source.build_system_id, 1) == set()
    comments = _ok(api_client.get(f"{API_PREFIX}/run/{source_runs[0]}/comments"))
    assert [comment["test_id"] for comment in comments] == [str(target.id)]
    tables = api_client.get(f"{API_PREFIX}/run/{target.id}/{source_runs[0]}/fetch_results").json()["tables"]
    assert len(tables) == 1
    assert _plan(api_client, plan["id"])["tests"] == [str(target.id)]
    assert _view(api_client, view["id"])["tests"] == [str(target.id)]
    assert _ok(api_client.get(f"{API_PREFIX}/release/planner/comment/get/test?id={target.id}")) == "planner note"
    references = _references(preview)
    assert references["release plans"]["names"] == [plan["name"]]
    assert view["display_name"] in references["views"]["names"]
    assert references["result tables"]["names"] == ["Move Table"]


async def test_merge_into_another_release_moves_runs_there_and_drops_the_job_from_its_plans(
        api_client, release_manager_service, editable):
    release, group = editable
    other_release, other_group = await _make_release(release_manager_service, api_client)
    source = await _make_test(release_manager_service, release, group)
    target = await _make_test(release_manager_service, other_release, other_group)
    run_id = _submit_sct_run(api_client, source)
    plan = _create_plan(api_client, release, [source])

    preview = _preview(api_client, source, targetTestId=str(target.id))
    result = _move(api_client, source, targetTestId=str(target.id))

    assert result["status"] == "ok", result
    assert _references(preview)["release plans losing the job"]["names"] == [plan["name"]]
    run = _runs(api_client, target.id)[run_id]
    assert (run["release_id"], run["group_id"]) == (str(other_release.id), str(other_group.id))
    assert _plan(api_client, plan["id"])["tests"] == []


async def test_merge_keeps_the_target_result_table_when_both_have_one_of_that_name(
        api_client, release_manager_service, client_service, editable):
    release, group = editable
    source = await _make_test(release_manager_service, release, group)
    target = await _make_test(release_manager_service, release, group)
    source_run = _submit_sct_run(api_client, source)
    target_run = _submit_sct_run(api_client, target, 2)
    await _submit_results(client_service, source_run)
    await _submit_results(client_service, target_run)

    preview = _preview(api_client, source, targetTestId=str(target.id))
    result = _move(api_client, source, targetTestId=str(target.id))

    assert result["status"] == "ok", result
    assert _references(preview)["result tables kept from the target"]["names"] == ["Move Table"]
    for run_id in (source_run, target_run):
        tables = api_client.get(f"{API_PREFIX}/run/{target.id}/{run_id}/fetch_results").json()["tables"]
        assert len(tables) == 1


async def test_merge_of_generic_jobs_moves_their_pytest_results(api_client, release_manager_service, editable):
    release, group = editable
    source = await _make_test(release_manager_service, release, group, plugin_name="generic")
    target = await _make_test(release_manager_service, release, group, plugin_name="generic")
    run_id = _submit_generic_run(api_client, source)
    now = time.time()
    _ok(api_client.post(f"{API_PREFIX}/client/testrun/pytest/result/submit", json={
        "name": f"move.py::test_{uuid4().hex}", "timestamp": now, "session_timestamp": now, "test_type": "pytest",
        "run_id": run_id, "status": "passed", "markers": [], "user_fields": {}}))

    preview = _preview(api_client, source, targetTestId=str(target.id))
    result = _move(api_client, source, targetTestId=str(target.id))

    assert result["status"] == "ok", result
    assert _references(preview)["pytest results"]["count"] == 1
    assert set(_runs(api_client, target.id)) == {run_id}
    results = _ok(api_client.get(f"{API_PREFIX}/run/{run_id}/pytest/results"))
    assert [row["test_id"] for row in results] == [str(target.id)]


async def test_a_failed_jenkins_delete_keeps_the_source_until_the_move_runs_again(
        api_client, release_manager_service, editable, monkeypatch):
    release, group = editable
    source = await _make_test(release_manager_service, release, group)
    target = await _make_test(release_manager_service, release, group)
    run_id = _submit_sct_run(api_client, source)
    failing = FailingDeleteJenkins()
    _register_jobs(failing, source.build_system_id)

    def factory():
        service = object.__new__(JenkinsService)
        service._jenkins = failing
        return service

    monkeypatch.setattr("argus.backend.service.test_move.JenkinsService", factory)

    failed = _move(api_client, source, targetTestId=str(target.id))

    assert failed["status"] == "error"
    assert "run the move again" in failed["response"]["message"]
    assert _test_details(api_client, source.id)["status"] == "ok"
    assert set(_runs(api_client, target.id)) == {run_id}

    failing.items.discard(source.build_system_id)
    preview = _preview(api_client, source, targetTestId=str(target.id))
    result = _move(api_client, source, targetTestId=str(target.id))

    assert preview["runs"] == []
    assert preview["jenkins"]["action"] == "skip-missing"
    assert result["status"] == "ok", result
    assert _test_details(api_client, source.id)["status"] == "error"


@pytest.mark.parametrize("plugin_name,submit", [(SCT, _submit_sct_run), ("generic", _submit_generic_run)])
async def test_rename_inside_the_folder_keeps_the_test_and_moves_its_runs(
        api_client, release_manager_service, editable, fake_jenkins, plugin_name, submit):
    release, group = editable
    source = await _make_test(release_manager_service, release, group, plugin_name=plugin_name)
    _register_jobs(fake_jenkins, source.build_system_id)
    run_ids = [submit(api_client, source, n) for n in (1, 2)]
    new_build_id = f"{group.build_system_id}/renamed_{uuid4().hex[:8]}"

    preview = _preview(api_client, source, buildId=new_build_id)
    result = _move(api_client, source, buildId=new_build_id)

    assert preview["mode"] == "rename"
    assert preview["jenkins"]["action"] == "rename"
    assert result["status"] == "ok", result
    assert result["response"]["test_id"] == str(source.id)
    assert fake_jenkins.calls == [("rename", source.build_system_id, new_build_id)]
    details = _test_details(api_client, source.id)["response"]
    assert (details["build_system_id"], details["build_system_url"]) == (new_build_id, job_url(new_build_id))
    runs = _runs(api_client, source.id)
    assert set(runs) == set(run_ids)
    assert {run["build_id"] for run in runs.values()} == {new_build_id}
    assert {run["build_job_url"] for run in runs.values()} == {f"{job_url(new_build_id)}{n}/" for n in (1, 2)}
    assert _by_build(api_client, new_build_id, 1) == {run_ids[0]}
    assert _by_build(api_client, source.build_system_id, 1) == set()


async def test_rename_into_another_folder_relocates_the_jenkins_job(api_client, release_manager_service, editable,
                                                                    fake_jenkins):
    release, group = editable
    source = await _make_test(release_manager_service, release, group)
    folder = f"{release.name}/other"
    _register_jobs(fake_jenkins, source.build_system_id, folder)
    _submit_sct_run(api_client, source)
    new_build_id = f"{folder}/{source.name}"

    assert _preview(api_client, source, buildId=new_build_id)["jenkins"]["action"] == "relocate"
    result = _move(api_client, source, buildId=new_build_id)

    assert result["status"] == "ok", result
    assert fake_jenkins.calls == [("relocate", source.build_system_id, f"/{folder}")]
    assert _test_details(api_client, source.id)["response"]["build_system_url"] == job_url(new_build_id)


async def test_rename_without_a_jenkins_job_changes_only_argus(api_client, release_manager_service, editable,
                                                               fake_jenkins):
    release, group = editable
    source = await _make_test(release_manager_service, release, group)
    _register_jobs(fake_jenkins, group.build_system_id)
    run_id = _submit_sct_run(api_client, source)
    new_build_id = f"{group.build_system_id}/renamed_{uuid4().hex[:8]}"

    assert _preview(api_client, source, buildId=new_build_id)["jenkins"]["action"] == "skip-missing"
    result = _move(api_client, source, buildId=new_build_id)

    assert result["status"] == "ok", result
    assert fake_jenkins.calls == []
    run = _runs(api_client, source.id)[run_id]
    assert (run["build_id"], run["build_job_url"]) == (new_build_id, f"{source.build_system_url}1/")


async def test_rename_follows_a_job_already_renamed_in_jenkins(api_client, release_manager_service, editable,
                                                               fake_jenkins):
    release, group = editable
    source = await _make_test(release_manager_service, release, group)
    new_build_id = f"{group.build_system_id}/renamed_{uuid4().hex[:8]}"
    _register_jobs(fake_jenkins, new_build_id)
    run_id = _submit_sct_run(api_client, source)

    assert _preview(api_client, source, buildId=new_build_id)["jenkins"]["action"] == "already-moved"
    result = _move(api_client, source, buildId=new_build_id)

    assert result["status"] == "ok", result
    assert fake_jenkins.calls == []
    assert _runs(api_client, source.id)[run_id]["build_job_url"] == f"{job_url(new_build_id)}1/"


async def test_a_failed_jenkins_rename_changes_nothing_in_argus(api_client, release_manager_service, editable,
                                                                monkeypatch):
    release, group = editable
    source = await _make_test(release_manager_service, release, group)
    fake = FailingRenameJenkins()
    _register_jobs(fake, source.build_system_id)

    def factory():
        service = object.__new__(JenkinsService)
        service._jenkins = fake
        return service

    monkeypatch.setattr("argus.backend.service.test_move.JenkinsService", factory)
    run_id = _submit_sct_run(api_client, source)

    result = _move(api_client, source, buildId=f"{group.build_system_id}/renamed")

    assert result["status"] == "error"
    assert "permission denied" in result["response"]["message"]
    assert _test_details(api_client, source.id)["response"]["build_system_id"] == source.build_system_id
    assert _runs(api_client, source.id)[run_id]["build_id"] == source.build_system_id


async def test_a_partial_rename_finishes_when_the_move_runs_again(api_client, release_manager_service, editable,
                                                                  fake_jenkins):
    release, group = editable
    source = await _make_test(release_manager_service, release, group)
    _register_jobs(fake_jenkins, group.build_system_id)
    run_ids = [_submit_sct_run(api_client, source, n) for n in (1, 2, 3)]
    new_build_id = f"{group.build_system_id}/renamed_{uuid4().hex[:8]}"
    service = test_move.TestMoveService()
    plan = await service._plan(str(source.id), None, new_build_id)
    plan.runs = plan.runs[:1]
    await service._move_runs(plan, {}, None)

    result = _move(api_client, source, buildId=new_build_id)

    assert result["status"] == "ok", result
    assert result["response"]["runs_moved"] == 2
    runs = _runs(api_client, source.id)
    assert set(runs) == set(run_ids)
    assert {run["build_id"] for run in runs.values()} == {new_build_id}


async def test_blockers_refuse_the_move(api_client, release_manager_service, editable, fake_jenkins):
    release, group = editable
    locked_release, locked_group = await _make_release(release_manager_service, api_client, editable=False)
    source = await _make_test(release_manager_service, release, group)
    run_id = _submit_sct_run(api_client, source)
    locked_target = await _make_test(release_manager_service, locked_release, locked_group)
    generic_target = await _make_test(release_manager_service, release, group, plugin_name="generic")
    taken = f"{group.build_system_id}/taken"
    _register_jobs(fake_jenkins, source.build_system_id, taken)
    cases = {
        "not user editable": {"targetTestId": str(locked_target.id)},
        "the job itself": {"targetTestId": str(source.id)},
        "different plugins": {"targetTestId": str(generic_target.id)},
        "has no folder": {"buildId": f"{release.name}/missing/{source.name}"},
        "jobs at both": {"buildId": taken},
    }

    for expected, body in cases.items():
        preview = _preview(api_client, source, **body)
        result = _move(api_client, source, **body)

        assert any(expected in blocker for blocker in preview["blockers"]), (expected, preview["blockers"])
        assert result["status"] == "error"
        assert expected in result["response"]["message"]
    assert _runs(api_client, source.id)[run_id]["build_id"] == source.build_system_id
    assert fake_jenkins.calls == []


async def test_a_job_without_a_build_id_cannot_be_merged_into(api_client, release_manager_service, editable):
    release, group = editable
    source = await _make_test(release_manager_service, release, group)
    run_id = _submit_sct_run(api_client, source)
    target = await release_manager_service.create_test("no_build_id", "no_build_id", None, None, group.id,
                                                       release.id, SCT)

    preview = _preview(api_client, source, targetTestId=str(target.id))
    result = _move(api_client, source, targetTestId=str(target.id))

    assert any("has no build id" in blocker for blocker in preview["blockers"])
    assert result["status"] == "error"
    assert _runs(api_client, source.id)[run_id]["build_id"] == source.build_system_id


async def test_runs_without_a_build_number_are_no_collision(api_client, release_manager_service, editable):
    release, group = editable
    source = await _make_test(release_manager_service, release, group)
    target = await _make_test(release_manager_service, release, group)
    for test in (source, target):
        resp = api_client.post(f"{API_PREFIX}/client/testrun/{SCT}/submit", json={
            "run_id": str(uuid4()), "job_name": test.build_system_id, "job_url": test.build_system_url,
            "started_by": "move_user", "commit_id": "deadbeef", "origin_url": "http://example.com/repo.git",
            "branch_name": "main", "sct_config": {"cluster_backend": "aws"}, "schema_version": "v8"})
        assert resp.json()["status"] == "ok", resp.text
    _submit_sct_run(api_client, source, 3)
    _submit_sct_run(api_client, target, 3)

    preview = _preview(api_client, source, targetTestId=str(target.id))

    assert preview["build_number_collisions"] == [3]


async def test_a_move_from_a_locked_release_is_refused(api_client, release_manager_service, editable):
    locked_release, locked_group = await _make_release(release_manager_service, api_client, editable=False)
    release, group = editable
    source = await _make_test(release_manager_service, locked_release, locked_group)
    target = await _make_test(release_manager_service, release, group)

    result = _move(api_client, source, targetTestId=str(target.id))

    assert result["status"] == "error"
    assert f"Release {locked_release.name} is not user editable" in result["response"]["message"]
    assert _test_details(api_client, source.id)["status"] == "ok"


@pytest.mark.parametrize("body", [{}, {"buildId": "a/b", "targetTestId": "0f8f2f4e-5f7e-4d2a-9d64-2b9c2b1d6a10"}, {"buildId": "a//b"},
                                  {"buildId": " "}, {"buildId": "a/b/"}])
async def test_a_malformed_request_answers_the_error_envelope(api_client, release_manager_service, editable, body):
    release, group = editable
    source = await _make_test(release_manager_service, release, group)

    resp = client_post(api_client, f"{API_PREFIX}/test/{source.id}/move/preview", body)

    assert resp.status_code == 200
    assert resp.json()["status"] == "error"
