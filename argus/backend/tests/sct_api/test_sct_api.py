import asyncio
import base64
import datetime
import json
import time
from unittest.mock import MagicMock, patch
from uuid import UUID, uuid4
import pytest

from argus.backend.models.run_config import RunConfigParam
from argus.backend.models.web import ArgusEventTypes
from argus.backend.plugins.sct.service import SCTService
from argus.backend.plugins.sct.testrun import SCTResource, SCTNemesis, SCTTestRun
from argus.backend.tests.issues.test_issues import fake_remote_github_issue
from argus.common.utils import clamp_ts_to_milliseconds

API_PREFIX = "/api/v1/client/sct"


@pytest.fixture
def sct_run_id(api_client, fake_test):
    return _submit_sct_run(api_client, fake_test)


def _submit_sct_run(api_client, fake_test) -> str:
    run_id = str(uuid4())
    payload = {
        "run_id": run_id,
        "job_name": fake_test.build_system_id,
        "job_url": "http://example.com/job/1",
        "started_by": "test_user",
        "commit_id": "deadbeef",
        "origin_url": "http://example.com/repo.git",
        "branch_name": "main",
        "sct_config": {"cluster_backend": "aws"},
        "schema_version": "v8",
    }
    resp = api_client.post(
        "/api/v1/client/testrun/scylla-cluster-tests/submit",
        json=payload,
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["status"] == "ok"
    return run_id


def _run_response(api_client, run_id: str) -> dict:
    resp = api_client.get(f"/api/v1/run/scylla-cluster-tests/{run_id}")
    assert resp.json()["status"] == "ok", resp.text
    return resp.json()["response"]


def _run_packages(api_client, run_id: str) -> list[tuple[str, str]]:
    return [(p["name"], p["version"]) for p in _run_response(api_client, run_id)["packages"]]


def _submit_packages(api_client, run_id: str, packages: list[dict]):
    resp = api_client.post(f"{API_PREFIX}/{run_id}/packages/submit",
                           json={"packages": packages, "schema_version": "v8"})
    assert resp.status_code == 200
    assert resp.json()["status"] == "ok", resp.text


async def test_submit_packages(api_client, sct_run_id):
    _submit_packages(api_client, sct_run_id, [
        {"name": "scylla-server", "version": "6.0.0", "commit_id": "deadbeef", "origin": "scylla"},
    ])

    assert _run_packages(api_client, sct_run_id) == [("scylla-server", "6.0.0")]


async def test_get_packages_returns_the_run_packages(api_client, sct_run_id):
    _submit_packages(api_client, sct_run_id, [{"name": "scylla-server", "version": "6.0.0", "date": "20260101"}])

    resp = api_client.get(f"{API_PREFIX}/{sct_run_id}/packages/get")

    assert resp.json()["status"] == "ok", resp.text
    assert resp.json()["response"] == [{"run_id": sct_run_id, "name": "scylla-server", "version": "6.0.0",
                                        "date": "20260101", "revision_id": None, "build_id": None}]


async def test_submit_packages_keeps_one_row_per_name(api_client, sct_run_id):
    kernel = {"name": "kernel", "version": "5.15.0"}
    _submit_packages(api_client, sct_run_id, [kernel, {"name": "scylla-server", "version": "6.0.0"}])
    _submit_packages(api_client, sct_run_id, [kernel, {"name": "scylla-server", "version": "6.0.1"}])

    assert _run_packages(api_client, sct_run_id) == [("kernel", "5.15.0"), ("scylla-server", "6.0.1")]


async def test_submit_packages_concurrent_submissions_keep_every_package(api_client, sct_run_id):
    java_driver = {"name": "java-driver", "version": "3.11.5.7"}
    scylla_bench = {"name": "scylla-bench", "version": "0.1.0"}

    await asyncio.gather(
        SCTService.submit_packages(UUID(sct_run_id), [java_driver]),
        SCTService.submit_packages(UUID(sct_run_id), [scylla_bench]),
    )

    assert _run_packages(api_client, sct_run_id) == [("java-driver", "3.11.5.7"), ("scylla-bench", "0.1.0")]


async def test_heartbeat_saved_after_a_submission_keeps_the_packages(api_client, sct_run_id, monkeypatch):
    original_load = SCTTestRun.load_test_run.__func__

    async def load_then_submit(cls, run_id):
        run = await original_load(cls, run_id)
        await SCTService.submit_packages(UUID(sct_run_id), [{"name": "scylla-server", "version": "6.0.0"}])
        return run

    monkeypatch.setattr(SCTTestRun, "load_test_run", classmethod(load_then_submit))
    resp = api_client.post(f"/api/v1/client/testrun/scylla-cluster-tests/{sct_run_id}/heartbeat")
    assert resp.json()["status"] == "ok", resp.text
    monkeypatch.undo()

    assert _run_packages(api_client, sct_run_id) == [("scylla-server", "6.0.0")]


async def test_submit_target_package_sets_the_run_version(api_client, sct_run_id):
    _submit_packages(api_client, sct_run_id, [{"name": "scylla-server-target", "version": "2026.2.0"}])

    run = _run_response(api_client, sct_run_id)
    assert run["scylla_version"] == "2026.2.0"
    assert run["version_source"] == "scylla-server-target"


async def test_kernel_report_counts_kernels_per_scylla_version(api_client, release_manager_service):
    name = f"kernels_{time.time_ns()}"
    release = await release_manager_service.create_release(name, name, False)
    group = await release_manager_service.create_group(name, name, build_system_id=name, release_id=release.id)
    test = await release_manager_service.create_test(name, name, name, name, group_id=group.id,
                                                     release_id=release.id, plugin_name="scylla-cluster-tests")
    scylla = {"name": "scylla-server", "version": "2026.1.0", "date": "20261102", "revision_id": "a1b2c3",
              "build_id": "b1"}
    for kernel, status in (("5.15.0", "passed"), ("6.8.0", "failed")):
        run_id = _submit_sct_run(api_client, test)
        resp = api_client.post(f"{API_PREFIX}/{run_id}/packages/submit", json={
            "packages": [scylla, {"name": "kernel", "version": kernel}], "schema_version": "v8"})
        assert resp.json()["status"] == "ok"
        resp = api_client.post(f"/api/v1/client/testrun/scylla-cluster-tests/{run_id}/set_status",
                               json={"new_status": status})
        assert resp.json()["status"] == "ok"

    resp = api_client.get(f"{API_PREFIX}/release/{name}/kernels")

    assert resp.json()["status"] == "ok", resp.text
    report = resp.json()["response"]
    assert sorted(report["versions"]["2026.1.0-20261102.a1b2c3"]) == ["5.15.0", "6.8.0"]
    assert report["metadata"] == {
        "5.15.0": {"passed": 1, "failed": 0, "aborted": 0, "test_error": 0},
        "6.8.0": {"passed": 0, "failed": 1, "aborted": 0, "test_error": 0},
    }


async def test_submit_screenshots(api_client, sct_run_id):
    payload = {
        "screenshot_links": ["https://grafana/snap/1", "https://grafana/snap/2"],
        "schema_version": "v8",
    }
    resp = api_client.post(
        f"{API_PREFIX}/{sct_run_id}/screenshots/submit",
        json=payload,
    )
    assert resp.status_code == 200
    assert resp.json()["status"] == "ok"

    # Verify screenshots stored
    run = await SCTTestRun.get(id=UUID(sct_run_id))
    assert "https://grafana/snap/1" in run.screenshots
    assert "https://grafana/snap/2" in run.screenshots


async def test_set_runner(api_client, sct_run_id):
    payload = {
        "public_ip": "1.2.3.4",
        "private_ip": "10.0.0.1",
        "region": "us-east-1",
        "backend": "aws",
        "name": "runner-1",
        "schema_version": "v8",
    }
    resp = api_client.post(
        f"{API_PREFIX}/{sct_run_id}/sct_runner/set",
        json=payload,
    )
    assert resp.status_code == 200
    assert resp.json()["status"] == "ok"

    # Verify runner details persisted
    run = await SCTTestRun.get(id=UUID(sct_run_id))
    assert run.sct_runner_host is not None
    assert run.sct_runner_host.provider == "aws"
    assert run.sct_runner_host.public_ip == "1.2.3.4"
    assert any(res.resource_type == "sct-runner" and res.name ==
               "runner-1" for res in await SCTResource.find(run_id=UUID(sct_run_id)).all())


def _create_resource(api_client, sct_run_id, resource_name="node-1", resource_type="db_node",
                     instance_type="i3.4xlarge"):
    payload = {
        "resource": {
            "name": resource_name,
            "state": "running",
            "resource_type": resource_type,
            "instance_details": {
                "instance_type": instance_type,
                "provider": "aws",
                "region": "us-east-1",
                "dc_name": "us-east",
                "rack_name": "rack-1",
                "public_ip": "1.2.3.4",
                "private_ip": "10.0.0.1",
                "shards_amount": 8,
            },
        },
        "schema_version": "v8",
    }
    return api_client.post(
        f"{API_PREFIX}/{sct_run_id}/resource/create",
        json=payload,
    )


async def test_resource_create(api_client, sct_run_id):
    resp = _create_resource(api_client, sct_run_id)
    assert resp.status_code == 200
    assert resp.json()["status"] == "ok"

    # Verify resource persisted
    res = await SCTResource.get(run_id=UUID(sct_run_id), name="node-1")
    assert res.resource_type == "db_node"
    assert res.instance_info.shards_amount == 8
    assert res.state == "running"

    # Non-xcloud backends keep whatever the config said, they are not derived from resources
    run = await SCTTestRun.get(id=UUID(sct_run_id))
    assert run.cloud_setup.backend == "aws"
    assert run.cloud_setup.db_node.instance_type is None
    assert run.cloud_setup.db_node.node_amount is None


XCLOUD_SCALING_CONFIG = {
    "InstanceFamilies": ["i8g"],
    "Mode": "xcloud",
    "Policies": {"Storage": {"Min": 0, "TargetUtilization": 0.8}, "VCPU": {"Min": 0}},
}


def _submit_xcloud_run(api_client, fake_test, sct_config: dict) -> str:
    run_id = str(uuid4())
    payload = {
        "run_id": run_id,
        "job_name": fake_test.build_system_id,
        "job_url": "http://example.com/job/2",
        "started_by": "test_user",
        "commit_id": "deadbeef",
        "origin_url": "http://example.com/repo.git",
        "branch_name": "main",
        "sct_config": {"cluster_backend": "xcloud", **sct_config},
        "schema_version": "v8",
    }
    resp = api_client.post("/api/v1/client/testrun/scylla-cluster-tests/submit", json=payload)
    assert resp.status_code == 200, resp.text
    assert resp.json()["status"] == "ok"
    return run_id


def _submit_sct_config(api_client, run_id: str, sct_config: dict) -> None:
    """Mirror SCT's ``sct_submit_config(name="sct_config", content=params.model_dump_json())``."""
    content = base64.encodebytes(json.dumps(sct_config).encode("utf-8")).decode("utf-8")
    resp = api_client.post(f"/api/v1/client/{run_id}/config/submit", json={"name": "sct_config", "content": content})
    assert resp.status_code == 200, resp.text
    assert resp.json()["status"] == "ok"


async def test_xcloud_scaling_run_derives_db_node_setup_from_resources(api_client, fake_test):
    run_id = _submit_xcloud_run(api_client, fake_test, {
        "xcloud_provider": "gce",
        "gce_datacenter": "us-east1",
        "scylla_version": "2025.3.0",
        "xcloud_scaling_config": XCLOUD_SCALING_CONFIG,
        "xcloud_vpc_peering": {"enabled": True},
        "n_db_nodes": 3,
    })

    run = await SCTTestRun.get(id=UUID(run_id))
    assert run.cloud_setup.backend == "xcloud"
    assert run.cloud_setup.db_node.image_id == "2025.3.0"
    assert run.cloud_setup.db_node.instance_type is None
    assert run.cloud_setup.db_node.node_amount is None
    assert run.region_name == ["us-east1"]

    # loaders do not influence the DB node shape
    _create_resource(api_client, run_id, resource_name="loader-node-1", resource_type="loader",
                     instance_type="e2-standard-8")
    run = await SCTTestRun.get(id=UUID(run_id))
    assert run.cloud_setup.db_node.instance_type is None
    assert run.cloud_setup.db_node.node_amount is None

    # Scylla Cloud picked i8g.large for the two DB nodes it provisioned
    _create_resource(api_client, run_id, resource_name="db-node-0-1", resource_type="scylla-db",
                     instance_type="i8g.large")
    _create_resource(api_client, run_id, resource_name="db-node-0-2", resource_type="scylla-db",
                     instance_type="i8g.large")
    run = await SCTTestRun.get(id=UUID(run_id))
    assert run.cloud_setup.db_node.instance_type == "i8g.large"
    assert run.cloud_setup.db_node.node_amount == 2

    # a scale-out with a different instance type is reflected too
    _create_resource(api_client, run_id, resource_name="db-node-0-3", resource_type="scylla-db",
                     instance_type="i8g.xlarge")
    run = await SCTTestRun.get(id=UUID(run_id))
    assert run.cloud_setup.db_node.instance_type == "i8g.large, i8g.xlarge"
    assert run.cloud_setup.db_node.node_amount == 3

    # re-registering an existing resource is a no-op
    _create_resource(api_client, run_id, resource_name="db-node-0-3", resource_type="scylla-db",
                     instance_type="i8g.xlarge")
    assert (await SCTTestRun.get(id=UUID(run_id))).cloud_setup.db_node.node_amount == 3

    response = await SCTTestRun.get_run_response(UUID(run_id))
    assert response["cloud_setup"]["db_node"]["instance_type"] == "i8g.large, i8g.xlarge"
    assert response["cloud_setup"]["db_node"]["node_amount"] == 3


async def test_xcloud_standard_run_uses_configured_db_node_setup(api_client, fake_test):
    run_id = _submit_xcloud_run(api_client, fake_test, {
        "xcloud_provider": "aws",
        "region_name": "eu-west-1",
        "scylla_version": "2025.3.0",
        "xcloud_scaling_config": {},
        "xcloud_vpc_peering": {"enabled": False},
        "n_db_nodes": 3,
        "instance_type_db": "i4i.large",
    })

    run = await SCTTestRun.get(id=UUID(run_id))
    assert run.cloud_setup.db_node.instance_type == "i4i.large"
    assert run.cloud_setup.db_node.node_amount == 3
    assert run.region_name == ["eu-west-1"]


async def test_xcloud_details_are_built_from_run_config_params_at_read_time(api_client, fake_test):
    sct_config = {
        "cluster_backend": "xcloud",
        "xcloud_provider": "gce",
        "xcloud_env": "lab",
        "gce_datacenter": "us-east1",
        "scylla_version": "2025.3.0",
        "xcloud_scaling_config": XCLOUD_SCALING_CONFIG,
        "xcloud_vpc_peering": {"enabled": True, "cidr_pool_base": "172.31.0.0/16"},
    }
    run_id = _submit_xcloud_run(api_client, fake_test, sct_config)

    # SCT submits the run first and its config right after; until then the descriptors are unknown
    response = await SCTTestRun.get_run_response(UUID(run_id))
    assert response["cloud_setup"]["backend"] == "xcloud"
    assert response["cloud_setup"]["cluster_type"] is None
    assert response["cloud_setup"]["network_type"] is None
    assert response["cloud_setup"]["xcloud_provider"] is None
    assert not hasattr((await SCTTestRun.get(id=UUID(run_id))).cloud_setup, "cluster_type")

    _submit_sct_config(api_client, run_id, sct_config)
    params = await (await SCTTestRun.get(id=UUID(run_id))).get_config_params()
    assert params["sct_config.cluster_backend"] == "xcloud"
    assert params["sct_config.xcloud_vpc_peering.enabled"] == "True"
    assert await RunConfigParam.find(name="sct_config.xcloud_scaling_config.Mode", value="xcloud", run_id=run_id).count() == 1

    response = await SCTTestRun.get_run_response(UUID(run_id))
    assert response["cloud_setup"]["cluster_type"] == "xcloud"
    assert response["cloud_setup"]["network_type"] == "private-vpc"
    assert response["cloud_setup"]["xcloud_provider"] == "gce"
    assert response["cloud_setup"]["xcloud_env"] == "lab"

    # a standard, public cluster on another run: params of one run do not leak into another
    other_config = {**sct_config, "xcloud_scaling_config": {}, "xcloud_vpc_peering": {"enabled": False}}
    other_run_id = _submit_xcloud_run(api_client, fake_test, other_config)
    _submit_sct_config(api_client, other_run_id, other_config)
    response = await SCTTestRun.get_run_response(UUID(other_run_id))
    assert response["cloud_setup"]["cluster_type"] == "standard"
    assert response["cloud_setup"]["network_type"] == "public"


async def test_non_xcloud_run_response_has_no_xcloud_descriptors(api_client, sct_run_id):
    response = await SCTTestRun.get_run_response(UUID(sct_run_id))
    assert response["cloud_setup"]["backend"] == "aws"
    assert "cluster_type" not in response["cloud_setup"]
    assert "network_type" not in response["cloud_setup"]
    assert "xcloud_provider" not in response["cloud_setup"]


async def test_run_response_marks_minicloud_runs(api_client, fake_test):
    minicloud_run_id = _submit_sct_run(api_client, fake_test)
    _submit_sct_config(api_client, minicloud_run_id,
                       {"cluster_backend": "aws", "minicloud_endpoint_url": "http://localhost:5000"})
    empty_run_id = _submit_sct_run(api_client, fake_test)
    _submit_sct_config(api_client, empty_run_id, {"cluster_backend": "aws", "minicloud_endpoint_url": ""})
    none_run_id = _submit_sct_run(api_client, fake_test)
    _submit_sct_config(api_client, none_run_id, {"cluster_backend": "aws", "minicloud_endpoint_url": None})

    assert (await SCTTestRun.get_run_response(UUID(minicloud_run_id)))["minicloud"] is True
    assert (await SCTTestRun.get_run_response(UUID(empty_run_id)))["minicloud"] is False
    assert (await SCTTestRun.get_run_response(UUID(none_run_id)))["minicloud"] is False
    assert (await SCTTestRun.get_run_response(UUID(_submit_sct_run(api_client, fake_test))))["minicloud"] is False


async def test_resource_update_shards(api_client, sct_run_id):
    # Ensure resource exists
    _create_resource(api_client, sct_run_id, resource_name="node-2")
    payload = {
        "shards": 16,
        "schema_version": "v8"
    }
    resp = api_client.post(
        f"{API_PREFIX}/{sct_run_id}/resource/node-2/shards",
        json=payload,
    )
    assert resp.status_code == 200
    assert resp.json()["status"] == "ok"

    # Verify shards updated
    res = await SCTResource.get(run_id=UUID(sct_run_id), name="node-2")
    assert res.instance_info.shards_amount == 16


async def test_resource_update(api_client, sct_run_id):
    # Ensure resource exists
    _create_resource(api_client, sct_run_id, resource_name="node-3")
    payload = {"update_data": {"instance_info": {
        "shards_amount": 12}}, "schema_version": "v8"}
    resp = api_client.post(
        f"{API_PREFIX}/{sct_run_id}/resource/node-3/update",
        json=payload,
    )
    assert resp.status_code == 200
    assert resp.json()["status"] == "ok"

    # Verify update applied
    res = await SCTResource.get(run_id=UUID(sct_run_id), name="node-3")
    assert res.instance_info.shards_amount == 12


async def test_resource_terminate(api_client, sct_run_id):
    # Ensure resource exists
    _create_resource(api_client, sct_run_id, resource_name="node-4")
    payload = {"reason": "test-complete", "schema_version": "v8"}
    resp = api_client.post(
        f"{API_PREFIX}/{sct_run_id}/resource/node-4/terminate",
        json=payload,
    )
    assert resp.status_code == 200
    assert resp.json()["status"] == "ok"

    # Verify termination reflected in model
    res = await SCTResource.get(run_id=UUID(sct_run_id), name="node-4")
    assert res.state == "terminated"
    assert res.instance_info.termination_reason == "test-complete"
    assert res.instance_info.termination_time and res.instance_info.termination_time > 0


async def test_nemesis_submit_and_finalize(api_client, sct_run_id):
    submit_payload = {
        "nemesis": {
            "name": "ChaosMonkey",
            "class_name": "NemesisChaosMonkey",
            "start_time": 123456,
            "node_name": "node-1",
            "node_ip": "10.0.0.1",
            "node_shards": 8,
            "description": "Killing nodes randomly",
        },
        "schema_version": "v8"
    }
    resp = api_client.post(
        f"{API_PREFIX}/{sct_run_id}/nemesis/submit",
        json=submit_payload,
    )
    assert resp.status_code == 200
    assert resp.json()["status"] == "ok"

    # Verify nemesis created
    run = await SCTTestRun.get(id=UUID(sct_run_id))
    nemesis_data = await SCTNemesis.find(run_id=run.id).all()
    nem = next(n for n in nemesis_data if n.name ==
               "ChaosMonkey" and n.start_time == 123456)
    assert nem.status == "running"
    assert _nemesis_entry(api_client, sct_run_id, "ChaosMonkey", 123456)["description"] == "Killing nodes randomly"

    finalize_payload = {
        "nemesis": {
            "name": "ChaosMonkey",
            "start_time": 123456,
            "status": "succeeded",
            "message": "done",
        }
    }
    resp = api_client.post(
        f"{API_PREFIX}/{sct_run_id}/nemesis/finalize",
        json=finalize_payload,
    )
    assert resp.status_code == 200
    assert resp.json()["status"] == "ok"

    # Verify nemesis finalized
    run = await SCTTestRun.get(id=UUID(sct_run_id))
    nemesis_data = await SCTNemesis.find(run_id=run.id).all()
    nem = next(n for n in nemesis_data if n.name ==
               "ChaosMonkey" and n.start_time == 123456)
    assert nem.status == "succeeded"
    assert nem.end_time and nem.end_time > 0
    assert nem.stack_trace == "done"
    assert _nemesis_entry(api_client, sct_run_id, "ChaosMonkey", 123456)["description"] == "Killing nodes randomly"
    stats_after_first = dict(run.nemesis_stats or {})
    end_time_after_first = nem.end_time

    resp = api_client.post(
        f"{API_PREFIX}/{sct_run_id}/nemesis/finalize",
        json=finalize_payload,
    )
    assert resp.status_code == 200
    assert resp.json()["status"] == "ok"

    run = await SCTTestRun.get(id=UUID(sct_run_id))
    nemesis_data = await SCTNemesis.find(run_id=run.id).all()
    nem = next(n for n in nemesis_data if n.name ==
               "ChaosMonkey" and n.start_time == 123456)
    assert nem.status == "succeeded"
    assert nem.end_time == end_time_after_first
    assert dict(run.nemesis_stats or {}) == stats_after_first


def _nemesis_submit_payload(name: str, start_time: int, description: str | None = "parallel nemesis") -> dict:
    return {
        "nemesis": {
            "name": name,
            "class_name": "SisyphusMonkey",
            "start_time": start_time,
            "node_name": "node-1",
            "node_ip": "10.0.0.1",
            "node_shards": 8,
            "description": description,
        },
        "schema_version": "v8",
    }


def _nemesis_finalize_payload(name: str, start_time: int, status: str, message: str) -> dict:
    return {"nemesis": {"name": name, "start_time": start_time, "status": status, "message": message}}


def _nemeses_of(api_client, run_id: str) -> list[dict]:
    resp = api_client.get(f"{API_PREFIX}/{run_id}/nemesis/get")
    assert resp.status_code == 200, resp.text
    return resp.json()["response"]


def _run_nemeses(api_client, run_id: str) -> list[dict]:
    resp = api_client.get(f"/api/v1/run/scylla-cluster-tests/{run_id}")
    assert resp.status_code == 200, resp.text
    return resp.json()["response"]["nemesis_data"]


def _nemesis_entry(api_client, run_id: str, name: str, start_time: int) -> dict:
    return next(n for n in _run_nemeses(api_client, run_id) if n["name"] == name and n["start_time"] == start_time)


def test_nemesis_submit_keeps_two_nemeses_with_one_start_time(api_client, sct_run_id):
    start_time = 1779196845
    for name in ("GrowShrinkClusterNemesis", "ModifyTableMaxIndexIntervalMonkey"):
        resp = api_client.post(f"{API_PREFIX}/{sct_run_id}/nemesis/submit",
                               json=_nemesis_submit_payload(name, start_time))
        assert resp.status_code == 200, resp.text

    assert {(n["name"], n["status"]) for n in _nemeses_of(api_client, sct_run_id)} == {
        ("GrowShrinkClusterNemesis", "running"),
        ("ModifyTableMaxIndexIntervalMonkey", "running"),
    }

    for name, status, message in (("GrowShrinkClusterNemesis", "succeeded", ""),
                                  ("ModifyTableMaxIndexIntervalMonkey", "failed", "Traceback: boom")):
        resp = api_client.post(f"{API_PREFIX}/{sct_run_id}/nemesis/finalize",
                               json=_nemesis_finalize_payload(name, start_time, status, message))
        assert resp.status_code == 200, resp.text

    assert {(n["name"], n["status"], n["stack_trace"]) for n in _nemeses_of(api_client, sct_run_id)} == {
        ("GrowShrinkClusterNemesis", "succeeded", ""),
        ("ModifyTableMaxIndexIntervalMonkey", "failed", "Traceback: boom"),
    }
    assert {n["description"] for n in _nemeses_of(api_client, sct_run_id)
            if n["start_time"] == start_time} == {"parallel nemesis"}


def test_nemesis_description_is_dedented_and_stripped(api_client, sct_run_id):
    start_time = 1779200001
    resp = api_client.post(f"{API_PREFIX}/{sct_run_id}/nemesis/submit",
                           json=_nemesis_submit_payload("DocstringMonkey", start_time,
                                                        "\n        Kill a node.\n\n        Then restart it.\n        "))
    assert resp.status_code == 200, resp.text

    assert _nemesis_entry(api_client, sct_run_id, "DocstringMonkey", start_time)["description"] == \
        "Kill a node.\n\nThen restart it."


def test_nemeses_with_equal_descriptions_share_one_digest(api_client, sct_run_id):
    for name, start_time in (("TwinMonkeyA", 1779200101), ("TwinMonkeyB", 1779200102)):
        resp = api_client.post(f"{API_PREFIX}/{sct_run_id}/nemesis/submit",
                               json=_nemesis_submit_payload(name, start_time, "Restart the target node."))
        assert resp.status_code == 200, resp.text

    first = _nemesis_entry(api_client, sct_run_id, "TwinMonkeyA", 1779200101)
    second = _nemesis_entry(api_client, sct_run_id, "TwinMonkeyB", 1779200102)
    assert first["description"] == second["description"] == "Restart the target node."
    assert first["description_digest"] == second["description_digest"]


def test_nemesis_resubmit_keeps_the_first_description(api_client, sct_run_id):
    start_time = 1779200201
    for description in ("first", "second"):
        resp = api_client.post(f"{API_PREFIX}/{sct_run_id}/nemesis/submit",
                               json=_nemesis_submit_payload("RepeatMonkey", start_time, description))
        assert resp.status_code == 200, resp.text

    entry = _nemesis_entry(api_client, sct_run_id, "RepeatMonkey", start_time)
    assert entry["description"] == "first"


@pytest.mark.parametrize("description", [pytest.param(..., id="absent"), None, "  \n   \n"])
def test_nemesis_without_description_returns_null(api_client, sct_run_id, description):
    start_time = 1779200301
    payload = _nemesis_submit_payload("SilentMonkey", start_time, description)
    if description is ...:
        del payload["nemesis"]["description"]
    resp = api_client.post(f"{API_PREFIX}/{sct_run_id}/nemesis/submit", json=payload)
    assert resp.status_code == 200, resp.text

    entry = _nemesis_entry(api_client, sct_run_id, "SilentMonkey", start_time)
    assert entry["description"] is None
    assert entry["description_digest"] is None


async def test_nemesis_submit_concurrent_submissions_keep_every_increment(api_client, sct_run_id, monkeypatch):
    start_time = 1779196845
    original_get = SCTTestRun.get
    interleaved = False

    async def get_then_submit_in_parallel(*args, **kwargs):
        nonlocal interleaved
        run = await original_get(*args, **kwargs)
        if not interleaved:
            interleaved = True
            await SCTService.submit_nemesis(
                UUID(sct_run_id), _nemesis_submit_payload("ModifyTableMaxIndexIntervalMonkey", start_time)["nemesis"])
        return run

    monkeypatch.setattr(SCTTestRun, "get", get_then_submit_in_parallel)
    resp = api_client.post(f"{API_PREFIX}/{sct_run_id}/nemesis/submit",
                           json=_nemesis_submit_payload("GrowShrinkClusterNemesis", start_time))
    assert resp.status_code == 200, resp.text

    resp = api_client.get(f"/api/v1/run/scylla-cluster-tests/{sct_run_id}")
    assert resp.status_code == 200, resp.text
    assert resp.json()["response"]["nemesis_stats"] == {"total": 2}


async def test_stress_commands(api_client, sct_run_id):
    payload = {
        "log_name": "example.log",
        "ts": clamp_ts_to_milliseconds(datetime.datetime.now(tz=datetime.UTC).timestamp()),
        "cmd": "cassandra-stress example --param 1",
        "loader_name": "loader-node-1",
        "schema_version": "v8"
    }
    resp = api_client.post(
        f"{API_PREFIX}/{sct_run_id}/stress_cmd/submit",
        json=payload,
    )
    assert resp.status_code == 200
    assert resp.json()["status"] == "ok"

    run: SCTTestRun = await SCTTestRun.get(id=UUID(sct_run_id))
    stress_cmds = await run.get_stress_commands(run.id)
    assert len(stress_cmds) == 1
    assert stress_cmds[0].cmd == payload["cmd"]
    assert stress_cmds[0].ts.timestamp() == payload["ts"]
    assert stress_cmds[0].log_name == payload["log_name"]
    assert stress_cmds[0].node_name == payload["loader_name"]


def _gemini_payload(gemini_status: str) -> dict:
    return {
        "gemini_data": {
            "oracle_nodes_count": 1,
            "oracle_node_ami_id": "ami-123",
            "oracle_node_instance_type": "i3.large",
            "oracle_node_scylla_version": "6.0.0",
            "gemini_command": "gemini run",
            "gemini_version": "1.0.0",
            "gemini_status": gemini_status,
            "gemini_seed": "42",
            "gemini_write_ops": 100,
            "gemini_write_errors": 0,
            "gemini_read_ops": 50,
            "gemini_read_errors": 0,
        },
        "schema_version": "v8"
    }


def _run_status_and_event_kinds(api_client, run_id: str) -> tuple[str, list[str]]:
    run = api_client.get(f"/api/v1/run/scylla-cluster-tests/{run_id}").json()["response"]
    activity = api_client.get(f"/api/v1/run/{run_id}/activity").json()["response"]
    return run["status"], [event["kind"] for event in activity["raw_events"]]


async def test_submit_gemini_results(api_client, sct_run_id):
    resp = api_client.post(
        f"{API_PREFIX}/{sct_run_id}/gemini/submit",
        json=_gemini_payload("PASSED"),
    )
    assert resp.status_code == 200
    assert resp.json()["status"] == "ok"

    # Verify gemini fields persisted
    run = await SCTTestRun.get(id=UUID(sct_run_id))
    assert run.subtest_name == "gemini"
    assert run.gemini_command == "gemini run"
    assert run.gemini_status == "PASSED"


def test_failed_gemini_status_fails_the_run(api_client, sct_run_id):
    resp = api_client.post(f"{API_PREFIX}/{sct_run_id}/gemini/submit", json=_gemini_payload("FAILED"))

    assert resp.json()["status"] == "ok", resp.text
    status, event_kinds = _run_status_and_event_kinds(api_client, sct_run_id)
    assert status == "failed"
    assert ArgusEventTypes.TestRunStatusChanged.value in event_kinds


def test_events_get_rejects_malformed_run_id(api_client):
    resp = api_client.get(f"{API_PREFIX}/not-a-run-id/events/get")
    assert resp.json()["response"]["exception"] == "RequestValidationError"


def test_submit_and_get_junit_report(api_client, sct_run_id):
    payload = {"file_name": "report.xml",
               "content": "PGp1bml0PjwvanVuaXQ+", "schema_version": "v8"}
    resp = api_client.post(
        f"{API_PREFIX}/{sct_run_id}/junit/submit",
        json=payload,
    )
    assert resp.status_code == 200
    assert resp.json()["status"] == "ok"

    resp = api_client.get(f"/api/v1/run/scylla-cluster-tests/{sct_run_id}")
    assert resp.status_code == 200
    assert resp.json()["status"] == "ok"
    assert isinstance(resp.json()["response"]["junit_reports"], list)
    assert any(item.get("file_name") == "report.xml" for item in resp.json()["response"]["junit_reports"])


# ---------------------------------------------------------------------------
# Iteration 2: SCT controller extensions
# ---------------------------------------------------------------------------
#
# New endpoints exercised below:
#   - POST /<run_id>/event/submit              (new-style event ingest)
#   - GET  /<run_id>/events/get
#   - GET  /<run_id>/events/<severity>/get
#   - GET  /<run_id>/events/<severity>/count
#   - GET  /<run_id>/stress_cmd/get
#   - GET  /<run_id>/similar_events
#   - POST /similar_runs_info


def _submit_event(api_client, run_id: str, severity: str, message: str, ts: float, event_type: str = "DatabaseLogEvent", **extra) -> None:
    """Submit a single new-style event via /event/submit and assert success."""
    payload = {
        "data": {
            "run_id": run_id,
            "severity": severity,
            "ts": ts,
            "message": message,
            "event_type": event_type,
            **extra,
        },
        "schema_version": "v8",
    }
    resp = api_client.post(
        f"{API_PREFIX}/{run_id}/event/submit",
        json=payload,
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["status"] == "ok"
    assert resp.json()["response"] is True


def test_submit_single_event(api_client, sct_run_id):
    ts = clamp_ts_to_milliseconds(datetime.datetime.now(tz=datetime.UTC).timestamp())
    _submit_event(
        api_client, sct_run_id,
        severity="ERROR", message="Something went wrong on node-1", ts=ts,
        node="node-1",
    )

    # Verify via paired GET endpoint.
    resp = api_client.get(f"{API_PREFIX}/{sct_run_id}/events/get")
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["status"] == "ok"
    events = body["response"]
    assert isinstance(events, list)
    assert len(events) == 1
    event = events[0]
    assert {k: event[k] for k in ("severity", "message", "event_type", "node")} == {
        "severity": "ERROR",
        "message": "Something went wrong on node-1",
        "event_type": "DatabaseLogEvent",
        "node": "node-1",
    }


def test_submit_event_batch(api_client, sct_run_id):
    base_ts = clamp_ts_to_milliseconds(datetime.datetime.now(tz=datetime.UTC).timestamp())
    payload = {
        "data": [
            {
                "run_id": sct_run_id,
                "severity": "WARNING",
                "ts": base_ts,
                "message": "Disk usage above 80%",
                "event_type": "DiskUsageEvent",
                "node": "node-2",
            },
            {
                "run_id": sct_run_id,
                "severity": "CRITICAL",
                "ts": base_ts + 1,
                "message": "Process crashed unexpectedly",
                "event_type": "DatabaseLogEvent",
                "node": "node-3",
            },
        ],
        "schema_version": "v8",
    }
    resp = api_client.post(
        f"{API_PREFIX}/{sct_run_id}/event/submit",
        json=payload,
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["status"] == "ok"
    assert resp.json()["response"] is True

    # Both events should be visible via the unfiltered GET.
    resp = api_client.get(f"{API_PREFIX}/{sct_run_id}/events/get")
    assert resp.status_code == 200
    severities = sorted(e["severity"] for e in resp.json()["response"])
    assert severities == ["CRITICAL", "WARNING"]


def test_get_events_by_severity(api_client, sct_run_id):
    base_ts = clamp_ts_to_milliseconds(datetime.datetime.now(tz=datetime.UTC).timestamp())
    _submit_event(api_client, sct_run_id, "ERROR", "err-A", base_ts)
    _submit_event(api_client, sct_run_id, "ERROR", "err-B", base_ts + 1)
    _submit_event(api_client, sct_run_id, "WARNING", "warn-A", base_ts + 2)

    resp = api_client.get(f"{API_PREFIX}/{sct_run_id}/events/ERROR/get")
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["status"] == "ok"
    events = body["response"]
    assert len(events) == 2
    assert {e["message"] for e in events} == {"err-A", "err-B"}
    assert all(e["severity"] == "ERROR" for e in events)

    resp = api_client.get(f"{API_PREFIX}/{sct_run_id}/events/WARNING/get")
    assert resp.status_code == 200
    assert [e["message"] for e in resp.json()["response"]] == ["warn-A"]


def test_count_events_by_severity(api_client, sct_run_id):
    base_ts = clamp_ts_to_milliseconds(datetime.datetime.now(tz=datetime.UTC).timestamp())
    _submit_event(api_client, sct_run_id, "CRITICAL", "boom-1", base_ts)
    _submit_event(api_client, sct_run_id, "CRITICAL", "boom-2", base_ts + 1)
    _submit_event(api_client, sct_run_id, "CRITICAL", "boom-3", base_ts + 2)
    _submit_event(api_client, sct_run_id, "ERROR", "err", base_ts + 3)

    resp = api_client.get(f"{API_PREFIX}/{sct_run_id}/events/CRITICAL/count")
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["status"] == "ok"
    assert body["response"] == 3

    resp = api_client.get(f"{API_PREFIX}/{sct_run_id}/events/ERROR/count")
    assert resp.status_code == 200
    assert resp.json()["response"] == 1

    # Severity with zero submitted events.
    resp = api_client.get(f"{API_PREFIX}/{sct_run_id}/events/DEBUG/count")
    assert resp.status_code == 200
    assert resp.json()["response"] == 0


def test_get_stress_commands(api_client, sct_run_id):
    payloads = [
        {
            "log_name": "loader-A.log",
            "ts": clamp_ts_to_milliseconds(datetime.datetime.now(tz=datetime.UTC).timestamp()),
            "cmd": "cassandra-stress write n=1M",
            "loader_name": "loader-1",
            "schema_version": "v8",
        },
        {
            "log_name": "loader-B.log",
            "ts": clamp_ts_to_milliseconds(datetime.datetime.now(tz=datetime.UTC).timestamp()) + 1,
            "cmd": "cassandra-stress read n=1M",
            "loader_name": "loader-2",
            "schema_version": "v8",
        },
    ]
    for p in payloads:
        resp = api_client.post(
            f"{API_PREFIX}/{sct_run_id}/stress_cmd/submit",
            json=p,
        )
        assert resp.status_code == 200 and resp.json()["status"] == "ok"

    resp = api_client.get(f"{API_PREFIX}/{sct_run_id}/stress_cmd/get")
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["status"] == "ok"
    cmds = body["response"]
    assert isinstance(cmds, list)
    assert len(cmds) == 2
    cmd_strings = {c["cmd"] for c in cmds}
    assert cmd_strings == {"cassandra-stress write n=1M", "cassandra-stress read n=1M"}
    by_loader = {c["node_name"]: c for c in cmds}
    assert set(by_loader) == {"loader-1", "loader-2"}
    assert by_loader["loader-1"]["log_name"] == "loader-A.log"


def test_get_similar_events_empty_for_fresh_run(api_client, sct_run_id):
    """A run with no embeddings yields an empty similars list (happy path)."""
    resp = api_client.get(f"{API_PREFIX}/{sct_run_id}/similar_events")
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["status"] == "ok"
    assert body["response"] == []


def test_similar_events_realtime_finds_the_same_error_in_another_run(api_client, fake_test, sct_run_id):
    other_run_id = _submit_sct_run(api_client, fake_test)
    ts = clamp_ts_to_milliseconds(datetime.datetime.now(tz=datetime.UTC).timestamp())
    message = f"Reactor stalled for 512 ms on shard 3, marker {uuid4().hex}"
    _submit_event(api_client, other_run_id, "ERROR", message, ts)
    _submit_event(api_client, sct_run_id, "ERROR", message, ts)

    query = {"severity": "ERROR", "ts": datetime.datetime.fromtimestamp(ts, tz=datetime.UTC).isoformat(), "limit": 10}
    similar_run_ids: list[str] = []
    deadline = time.monotonic() + 60
    while other_run_id not in similar_run_ids and time.monotonic() < deadline:
        resp = api_client.post(f"{API_PREFIX}/{sct_run_id}/event/similar", json=query)
        assert resp.status_code == 200, resp.text
        similar_run_ids = [event["run_id"] for event in resp.json()["response"]]
        time.sleep(1)

    assert other_run_id in similar_run_ids
    assert sct_run_id not in similar_run_ids


def test_similar_runs_info_for_run_without_issues(api_client, sct_run_id, fake_test):
    """Without any IssueLink rows the endpoint still returns a populated entry
    (build_id, start_time, version) for every requested run id."""
    payload = {"run_ids": [sct_run_id]}
    resp = api_client.post(
        "/api/v1/client/sct/similar_runs_info",
        json=payload,
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["status"] == "ok"
    assert sct_run_id in body["response"]
    info = body["response"][sct_run_id]
    assert "build_id" in info
    assert info["build_job"] == fake_test.build_system_id
    assert info["build_number"] == 1
    assert "start_time" in info
    assert info["issues"] == []


async def test_similar_runs_info_lists_linked_github_issue(api_client, sct_run_id, fake_test, issue_service,
                                                           logged_in_user):
    repo = f"argus-{uuid4().hex[:8]}"
    url = f"https://github.com/scylladb/{repo}/issues/3"
    remote_repo = MagicMock(name="Repository")
    remote_repo.get_issue.return_value = fake_remote_github_issue(owner="scylladb", repo=repo, number=3,
                                                                  title="Similar failure")
    remote_client = MagicMock(name="GithubClient")
    remote_client.get_repo.return_value = remote_repo
    with patch.object(issue_service.gh, "gh", remote_client):
        await issue_service.submit(issue_url=url, test_id=fake_test.id, run_id=UUID(sct_run_id), user=logged_in_user)

    resp = api_client.post(
        "/api/v1/client/sct/similar_runs_info",
        json={"run_ids": [sct_run_id]},
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["status"] == "ok"
    info = body["response"][sct_run_id]
    assert info["build_id"].startswith(fake_test.build_system_id)
    assert len(info["issues"]) == 1
    assert info["issues"][0]["subtype"] == "github"
    assert info["issues"][0]["number"] == 3
    assert info["issues"][0]["repo"] == repo
    assert info["issues"][0]["title"] == "Similar failure"


def test_similar_runs_info_answers_at_most_limit_runs_in_rank_order(api_client, fake_test):
    run_ids = [_submit_sct_run(api_client, fake_test) for _ in range(3)]
    resp = api_client.post(
        "/api/v1/client/sct/similar_runs_info",
        json={"run_ids": run_ids, "limit": 2},
    )
    assert resp.json()["status"] == "ok", resp.text
    assert list(resp.json()["response"]) == run_ids[:2]


async def test_similar_runs_info_answers_runs_with_issues_first_in_rank_order(api_client, fake_test, issue_service,
                                                                            logged_in_user):
    run_ids = [_submit_sct_run(api_client, fake_test) for _ in range(3)]
    repo = f"argus-{uuid4().hex[:8]}"
    remote_repo = MagicMock(name="Repository")
    remote_repo.get_issue.side_effect = lambda number: fake_remote_github_issue(owner="scylladb", repo=repo,
                                                                                  number=number)
    remote_client = MagicMock(name="GithubClient")
    remote_client.get_repo.return_value = remote_repo
    with patch.object(issue_service.gh, "gh", remote_client):
        for number, run_id in ((5, run_ids[2]), (4, run_ids[1])):
            await issue_service.submit(issue_url=f"https://github.com/scylladb/{repo}/issues/{number}",
                                       test_id=fake_test.id, run_id=UUID(run_id), user=logged_in_user)

    resp = api_client.post(
        "/api/v1/client/sct/similar_runs_info",
        json={"run_ids": run_ids, "limit": 1},
    )
    assert resp.json()["status"] == "ok", resp.text
    assert list(resp.json()["response"]) == [run_ids[1]]


def test_similar_runs_info_rejects_a_limit_below_one(api_client, sct_run_id):
    resp = api_client.post(
        "/api/v1/client/sct/similar_runs_info",
        json={"run_ids": [sct_run_id], "limit": 0},
    )
    assert resp.json()["status"] == "error"
    assert resp.json()["response"]["exception"] == "RequestValidationError"


def test_similar_runs_info_keys_runs_by_canonical_id(api_client, sct_run_id):
    resp = api_client.post(
        "/api/v1/client/sct/similar_runs_info",
        json={"run_ids": [sct_run_id.upper(), str(uuid4())]},
    )
    assert resp.json()["status"] == "ok", resp.text
    assert list(resp.json()["response"]) == [sct_run_id]


def test_similar_runs_info_missing_run_ids(api_client):
    resp = api_client.post(
        "/api/v1/client/sct/similar_runs_info",
        json={},
    )
    assert resp.status_code == 200
    assert resp.json()["status"] == "error"
    assert resp.json()["response"]["exception"] == "RequestValidationError"


def test_similar_runs_info_invalid_run_ids_type(api_client):
    resp = api_client.post(
        "/api/v1/client/sct/similar_runs_info",
        json={"run_ids": "not-a-list"},
    )
    assert resp.status_code == 200
    assert resp.json()["status"] == "error"
    assert resp.json()["response"]["exception"] == "RequestValidationError"


async def test_coredump_events_in_one_batch_keep_every_log_link(api_client, sct_run_id, testrun_service):
    base_ts = time.time()
    payload = {
        "data": [
            {
                "run_id": sct_run_id,
                "severity": "ERROR",
                "ts": base_ts + offset,
                "message": f"2026-09-25 10:00:0{offset}.000: (CoreDumpEvent Severity.ERROR) node={node}\n"
                           f"corefile_url=https://storage.example.com/cores/{node}.core.zst",
                "event_type": "CoreDumpEvent",
                "node": node,
            }
            for offset, node in enumerate(("node-1", "node-2"))
        ],
        "schema_version": "v8",
    }

    resp = api_client.post(f"{API_PREFIX}/{sct_run_id}/event/submit", json=payload)

    assert resp.status_code == 200, resp.text
    assert resp.json()["response"] is True
    run = await testrun_service.get_run("scylla-cluster-tests", UUID(sct_run_id))
    links = sorted(link for _, link in run.logs)
    assert links == [
        "https://storage.example.com/cores/node-1.core.zst",
        "https://storage.example.com/cores/node-2.core.zst",
    ]
