"""A user who signs in with a session cookie, as the Argus CLI does through
Cloudflare Access, replays a log through the real application: each replayed
request runs as that user."""
from __future__ import annotations

from datetime import UTC, datetime
import io
import json
import tarfile
import uuid

from fastapi import APIRouter, Depends
import zstandard as zstd
from pytest import fixture

from argus.backend.models.web import User, UserRoles
from argus.backend.plugins.sct.testrun import SCTTestRun
from argus.backend.service.user import api_current_user

PROBE_PREFIX = "/api/v1/client/replay-probe"
probe = APIRouter(prefix=PROBE_PREFIX)
replayed_users: list[uuid.UUID] = []


@probe.post("/whoami")
async def probe_whoami(user: User = Depends(api_current_user)):
    replayed_users.append(user.id)
    return {"status": "ok", "response": str(user.id)}


@fixture(scope="module", autouse=True)
def probe_routes(asgi_app, include_router_before_fallback):
    include_router_before_fallback(asgi_app, probe)
    yield
    asgi_app.router.routes = [
        route for route in asgi_app.routes if not getattr(route, "path", "").startswith(PROBE_PREFIX)
    ]


@fixture(scope="module")
async def session_user(argus_db) -> User:
    user = User(id=uuid.uuid4(), username="replay_session_user", full_name="Replay Session",
                email="replay-session@scylladb.com", roles=[UserRoles.User],
                password="", registration_date=datetime.now(UTC))
    await user.save()
    return user


@fixture
async def sct_run(argus_db) -> SCTTestRun:
    run = SCTTestRun(id=uuid.uuid4(), build_id="replay-session", build_job_url="http://jenkins/job/replay-session/",
                     test_id=uuid.uuid4(), start_time=datetime.now(UTC), heartbeat=0)
    await run.save()
    return run


def _archive(endpoint: str, location_params: dict) -> bytes:
    record = {
        "ts": 1, "method": "POST", "endpoint": endpoint, "location_params": location_params,
        "params": None, "body": None, "test_type": "scylla-cluster-tests", "success": False,
    }
    payload = json.dumps(record).encode("utf-8")
    tar_buf = io.BytesIO()
    with tarfile.open(fileobj=tar_buf, mode="w") as tar:
        info = tarfile.TarInfo(name="argus_replay_log_r_1.jsonl")
        info.size = len(payload)
        tar.addfile(info, io.BytesIO(payload))
    return zstd.ZstdCompressor().compress(tar_buf.getvalue())


async def test_replayed_requests_run_as_the_session_user(anon_client, session_user, make_session_cookie, sct_run):
    anon_client.cookies.set("session", make_session_cookie(user_id=str(session_user.id)))
    response = anon_client.post(
        "/api/v1/client/replay/ingest?backfill_logs=false",
        content=_archive("/testrun/$type/$id/heartbeat", {"type": "scylla-cluster-tests", "id": str(sct_run.id)}),
        headers={"content-type": "application/x-tar-zstd"},
    )
    body = response.json()
    assert body["status"] == "ok", body
    assert body["response"]["succeeded"] == 1, body
    assert body["response"]["failed"] == 0, body
    assert (await SCTTestRun.get(id=sct_run.id)).heartbeat > 0


def test_replayed_requests_resolve_to_the_session_user(anon_client, session_user, make_session_cookie):
    replayed_users.clear()
    anon_client.cookies.set("session", make_session_cookie(user_id=str(session_user.id)))
    response = anon_client.post(
        "/api/v1/client/replay/ingest?backfill_logs=false",
        content=_archive("/replay-probe/whoami", {}),
        headers={"content-type": "application/x-tar-zstd"},
    )
    body = response.json()
    assert body["response"]["succeeded"] == 1, body
    assert replayed_users == [session_user.id]
