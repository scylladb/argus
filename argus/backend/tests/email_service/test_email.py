import base64
from dataclasses import asdict
from datetime import datetime, UTC
from io import BytesIO
import json
import logging
from typing import IO
from uuid import UUID

from starlette.testclient import TestClient

from argus.backend.models.web import ArgusRelease, ArgusGroup, ArgusTest
from argus.backend.plugins.sct.testrun import SCTTestRun
from argus.backend.service.client_service import ClientService
from argus.backend.plugins.sct.service import SCTService
from argus.backend.service.testrun import TestRunService
from argus.backend.tests.util import get_fake_test_run
from argus.backend.util.encoders import ArgusJSONEncoder
from argus.backend.tests.email_service.utils import EmailListener
from argus.client.generic_result import ColumnMetadata, ResultType, StaticGenericResultTable, Status

LOGGER = logging.getLogger(__name__)



async def test_send_default_email(api_client: TestClient, fake_test: ArgusTest, client_service: ClientService, testrun_service: TestRunService, email_listener: EmailListener):
    run_type, run_req = get_fake_test_run(fake_test)
    await client_service.submit_run(run_type, asdict(run_req))
    run: SCTTestRun = await testrun_service.get_run(run_type, UUID(run_req.run_id))

    response = api_client.post(
        f"/api/v1/client/testrun/report/email",
        content=json.dumps({
            "run_id": run.id,
            "title": "#auto",
            "recipients": ["john.smith@scylladb.com"],
            "sections": [],
            "attachments": [],
            "schema_version": "v8",
        }, cls=ArgusJSONEncoder), headers={"content-type": "application/json"},
    )

    assert response.json()["status"] == "ok"
    assert response.json()["response"]

    assert "default_user" in email_listener.content
    assert "default_commit" in email_listener.content
    assert ["john.smith@scylladb.com"] == email_listener.recipients
    assert f"/test/{fake_test.build_system_id}/42/details" in email_listener.content
    assert "/tests/scylla-cluster-tests/" not in email_listener.content


async def test_send_default_email_empty_sections_not_rendered(api_client: TestClient, fake_test: ArgusTest, client_service: ClientService, testrun_service: TestRunService, email_listener: EmailListener):
    run_type, run_req = get_fake_test_run(fake_test)
    await client_service.submit_run(run_type, asdict(run_req))
    run: SCTTestRun = await testrun_service.get_run(run_type, UUID(run_req.run_id))

    response = api_client.post(
        f"/api/v1/client/testrun/report/email",
        content=json.dumps({
            "run_id": run.id,
            "title": "#auto",
            "recipients": ["john.smith@scylladb.com"],
            "sections": [],
            "attachments": [],
            "schema_version": "v8",
        }, cls=ArgusJSONEncoder), headers={"content-type": "application/json"},
    )

    assert response.json()["status"] == "ok"
    assert response.json()["response"]

    assert "Logs" not in email_listener.content
    assert "Nemesis" not in email_listener.content
    assert "Resources" not in email_listener.content



async def test_send_email_custom_html(api_client: TestClient, fake_test: ArgusTest, client_service: ClientService, testrun_service: TestRunService, email_listener: EmailListener):
    run_type, run_req = get_fake_test_run(fake_test)
    await client_service.submit_run(run_type, asdict(run_req))
    run: SCTTestRun = await testrun_service.get_run(run_type, UUID(run_req.run_id))

    response = api_client.post(
        f"/api/v1/client/testrun/report/email",
        content=json.dumps({
            "run_id": run.id,
            "title": "#auto",
            "recipients": ["john.smith@scylladb.com"],
            "sections": [
                {
                    "type": "custom_html",
                    "options": {
                        "section_name": "Hello world",
                        "html": "<p title='my section'>This is a custom section</p>",
                    }
                }
            ],
            "attachments": [],
            "schema_version": "v8",
        }, cls=ArgusJSONEncoder), headers={"content-type": "application/json"},
    )

    assert response.json()["status"] == "ok"
    assert response.json()["response"]

    assert "Hello world" in email_listener.content
    assert "<p title='my section'>This is a custom section</p>" in email_listener.content


async def test_send_email_unsupported_section(api_client: TestClient, fake_test: ArgusTest, client_service: ClientService, testrun_service: TestRunService, email_listener: EmailListener):
    run_type, run_req = get_fake_test_run(fake_test)
    await client_service.submit_run(run_type, asdict(run_req))
    run: SCTTestRun = await testrun_service.get_run(run_type, UUID(run_req.run_id))

    response = api_client.post(
        f"/api/v1/client/testrun/report/email",
        content=json.dumps({
            "run_id": run.id,
            "title": "#auto",
            "recipients": ["john.smith@scylladb.com"],
            "sections": [
                {
                    "type": "something_magical",
                    "options": {
                        "key": 42,
                    }
                }
            ],
            "attachments": [],
            "schema_version": "v8",
        }, cls=ArgusJSONEncoder), headers={"content-type": "application/json"},
    )

    assert response.json()["status"] == "ok"
    assert response.json()["response"]

    assert "Received an unknown template request" in email_listener.content
    assert "something_magical" in email_listener.content
    assert "42" in email_listener.content


async def test_send_email_attachments(api_client: TestClient, fake_test: ArgusTest, client_service: ClientService, testrun_service: TestRunService, email_listener: EmailListener):
    run_type, run_req = get_fake_test_run(fake_test)
    await client_service.submit_run(run_type, asdict(run_req))
    run: SCTTestRun = await testrun_service.get_run(run_type, UUID(run_req.run_id))

    data = base64.encodebytes(b"Hello World!")
    filename = "my_file.txt"

    response = api_client.post(
        f"/api/v1/client/testrun/report/email",
        content=json.dumps({
            "run_id": run.id,
            "title": "#auto",
            "recipients": ["john.smith@scylladb.com"],
            "sections": [],
            "attachments": [
                {
                    "filename": filename,
                    "data": data.decode(encoding="utf-8"),
                }
            ],
            "schema_version": "v8",
        }, cls=ArgusJSONEncoder), headers={"content-type": "application/json"},
    )

    assert response.json()["status"] == "ok"
    assert response.json()["response"]

    assert len(email_listener.attachments) > 0
    attachment = email_listener.attachments[0]
    assert attachment["filename"] == filename
    assert isinstance(attachment["data"], BytesIO)
    decoded = attachment["data"].read()
    assert decoded == base64.decodebytes(data)


async def test_send_default_email_renders_package_versions(api_client: TestClient, fake_test: ArgusTest, client_service: ClientService, testrun_service: TestRunService, sct_service: SCTService, email_listener: EmailListener):
    run_type, run_req = get_fake_test_run(fake_test)
    await client_service.submit_run(run_type, asdict(run_req))
    run: SCTTestRun = await testrun_service.get_run(run_type, UUID(run_req.run_id))

    await sct_service.submit_packages(run.id, [
        {"name": "kernel", "version": "6.8.0-1066-gcp", "date": "", "revision_id": "", "build_id": ""},
        {
            "name": "scylla-server",
            "version": "2026.4.0.dev",
            "date": "20260909",
            "revision_id": "c99402fba78b",
            "build_id": "1ec8bd52e326",
        },
    ])

    response = api_client.post(
        f"/api/v1/client/testrun/report/email",
        content=json.dumps({
            "run_id": run.id,
            "title": "#auto",
            "recipients": ["john.smith@scylladb.com"],
            "sections": [],
            "attachments": [],
            "schema_version": "v8",
        }, cls=ArgusJSONEncoder), headers={"content-type": "application/json"},
    )

    assert response.json()["status"] == "ok"
    assert response.json()["response"]

    assert "6.8.0-1066-gcp" in email_listener.content
    assert "2026.4.0.dev.20260909.c99402fba78b (buildId: 1ec8bd52e326)" in email_listener.content
    assert "Scylla Version:" in email_listener.content
    assert "Base Scylla Version" not in email_listener.content
    assert "Upgraded Scylla Version" not in email_listener.content
    assert "Operator Image" not in email_listener.content


async def test_send_default_email_renders_upgrade_and_operator_fields(api_client: TestClient, fake_test: ArgusTest, client_service: ClientService, testrun_service: TestRunService, sct_service: SCTService, email_listener: EmailListener):
    run_type, run_req = get_fake_test_run(fake_test)
    await client_service.submit_run(run_type, asdict(run_req))
    run: SCTTestRun = await testrun_service.get_run(run_type, UUID(run_req.run_id))

    await sct_service.submit_packages(run.id, [
        {
            "name": "scylla-server",
            "version": "2026.3.1",
            "date": "20260801",
            "revision_id": "a1b2c3d4e5f6",
            "build_id": "base0build",
        },
        {
            "name": "scylla-server-upgraded",
            "version": "2026.4.0",
            "date": "20260909",
            "revision_id": "c99402fba78b",
            "build_id": "upgraded0build",
        },
        {"name": "operator-image", "version": "scylladb/scylla-operator:1.18.0", "date": "", "revision_id": "", "build_id": ""},
        {"name": "operator-chart", "version": "v1.18.0", "date": "", "revision_id": "", "build_id": ""},
        {"name": "operator-helm-repo", "version": "https://storage.googleapis.com/scylla-operator-charts/stable", "date": "", "revision_id": "", "build_id": ""},
    ])

    response = api_client.post(
        f"/api/v1/client/testrun/report/email",
        content=json.dumps({
            "run_id": run.id,
            "title": "#auto",
            "recipients": ["john.smith@scylladb.com"],
            "sections": [],
            "attachments": [],
            "schema_version": "v8",
        }, cls=ArgusJSONEncoder), headers={"content-type": "application/json"},
    )

    assert response.json()["status"] == "ok"
    content = email_listener.content
    assert "Base Scylla Version:</span> 2026.3.1.20260801.a1b2c3d4e5f6 (buildId: base0build)" in content
    assert "Upgraded Scylla Version:</span> 2026.4.0.20260909.c99402fba78b (buildId: upgraded0build)" in content
    assert "Operator Image:</span> scylladb/scylla-operator:1.18.0" in content
    assert "Operator Helm Version:</span> v1.18.0" in content
    assert "Operator Helm Repository:</span> https://storage.googleapis.com/scylla-operator-charts/stable" in content


class UnitsTable(StaticGenericResultTable):
    class Meta:
        name = "Units Table"
        description = "Table with a measured column and a text column"
        Columns = [
            ColumnMetadata(name="latency", unit="ms", type=ResultType.FLOAT),
            ColumnMetadata(name="note", unit="txtunit", type=ResultType.TEXT),
        ]


async def test_send_email_generic_results_show_units(api_client: TestClient, fake_test: ArgusTest, client_service: ClientService, email_listener: EmailListener):
    run_type, run_req = get_fake_test_run(fake_test)
    await client_service.submit_run(run_type, asdict(run_req))
    table = UnitsTable()
    table.sut_timestamp = 123
    table.add_result(column="latency", row="read", value=1.5, status=Status.UNSET)
    table.add_result(column="note", row="read", value="fine", status=Status.UNSET)
    await client_service.submit_results(run_type, UUID(run_req.run_id), table.as_dict())

    response = api_client.post(
        f"/api/v1/client/testrun/report/email",
        content=json.dumps({
            "run_id": run_req.run_id,
            "title": "#auto",
            "recipients": ["john.smith@scylladb.com"],
            "sections": [{"type": "generic_results", "options": {}}],
            "attachments": [],
            "schema_version": "v8",
        }, cls=ArgusJSONEncoder), headers={"content-type": "application/json"},
    )

    assert response.json()["status"] == "ok"
    content = email_listener.content
    assert "Units Table" in content
    assert "latency <span" in content
    assert "[ms]" in content
    assert "[txtunit]" not in content
