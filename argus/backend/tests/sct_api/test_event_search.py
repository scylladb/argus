import datetime
from uuid import uuid4

from argus.backend.tests.sct_api.test_sct_api import API_PREFIX, _submit_event, _submit_sct_run
from argus.common.utils import clamp_ts_to_milliseconds


def now_ts() -> float:
    return clamp_ts_to_milliseconds(datetime.datetime.now(tz=datetime.UTC).timestamp())


def test_events_live_in_the_tablets_keyspace(argus_db, api_client, fake_test):
    sct_run_id = _submit_sct_run(api_client, fake_test)
    message = f"Reactor stalled for 512 ms, marker {uuid4().hex}"
    _submit_event(api_client, sct_run_id, "ERROR", message, now_ts())

    resp = api_client.get(f"{API_PREFIX}/{sct_run_id}/events/ERROR/get")
    assert resp.status_code == 200, resp.text
    assert [event["message"] for event in resp.json()["response"]] == [message]
    tables = argus_db.session.execute(
        "SELECT table_name FROM system_schema.tables WHERE keyspace_name = 'argus_tablets'"
    )
    assert "sct_event" in {row["table_name"] for row in tables}
