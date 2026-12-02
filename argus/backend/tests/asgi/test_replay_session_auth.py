"""A user who signs in with a session cookie, as the Argus CLI does through
Cloudflare Access, replays a log through the real application: each replayed
request runs as that user."""
from __future__ import annotations

from datetime import UTC, datetime
import io
import json
import tarfile
import uuid

import zstandard as zstd
from pytest import fixture

from argus.backend.models.web import User, UserRoles


@fixture(scope="module")
async def session_user(argus_db) -> User:
    user = User(id=uuid.uuid4(), username="replay_session_user", full_name="Replay Session",
                email="replay-session@scylladb.com", roles=[UserRoles.User],
                password="", registration_date=datetime.now(UTC))
    await user.save()
    return user


def _archive_with_one_heartbeat() -> bytes:
    record = {
        "ts": 1, "method": "POST",
        "endpoint": "/testrun/$type/$id/heartbeat",
        "location_params": {"type": "scylla-cluster-tests", "id": str(uuid.uuid4())},
        "params": None, "body": None,
        "test_type": "scylla-cluster-tests", "success": False,
    }
    payload = json.dumps(record).encode("utf-8")
    tar_buf = io.BytesIO()
    with tarfile.open(fileobj=tar_buf, mode="w") as tar:
        info = tarfile.TarInfo(name="argus_replay_log_r_1.jsonl")
        info.size = len(payload)
        tar.addfile(info, io.BytesIO(payload))
    return zstd.ZstdCompressor().compress(tar_buf.getvalue())


def test_replayed_requests_run_as_the_session_user(anon_client, session_user, make_session_cookie):
    anon_client.cookies.set("session", make_session_cookie(user_id=str(session_user.id)))
    response = anon_client.post(
        "/api/v1/client/replay/ingest?backfill_logs=false",
        content=_archive_with_one_heartbeat(),
        headers={"content-type": "application/x-tar-zstd"},
    )
    body = response.json()
    assert body["status"] == "ok", body
    assert body["response"]["processed"] == 1
    assert all("Authorization required" not in error["error"] for error in body["response"]["errors"]), body
