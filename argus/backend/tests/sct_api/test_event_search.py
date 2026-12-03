import datetime
import time
from uuid import uuid4

import pytest

from argus.backend.error_handlers import DataValidationError
from argus.backend.plugins.sct.service import fulltext_query, word_match
from argus.backend.tests.sct_api.test_sct_api import API_PREFIX, _submit_event, _submit_sct_run
from argus.common.utils import clamp_ts_to_milliseconds

SEARCH_URL = f"{API_PREFIX}/events/search"


def now_ts() -> float:
    return clamp_ts_to_milliseconds(datetime.datetime.now(tz=datetime.UTC).timestamp())


def search(api_client, query: str, phrase: bool = False) -> dict:
    resp = api_client.post(SEARCH_URL, json={"query": query, "phrase": phrase, "limit": 50})
    assert resp.status_code == 200, resp.text
    return resp.json()


def search_until(api_client, query: str, found, phrase: bool = False) -> list[dict]:
    deadline = time.monotonic() + 60
    while True:
        body = search(api_client, query, phrase)
        assert body["status"] == "ok", body
        if found(body["response"]["runs"]) or time.monotonic() > deadline:
            return body["response"]["runs"]
        time.sleep(1)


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


def test_search_finds_an_event_in_every_run_grouped_by_run(api_client, fake_test):
    first_run, second_run = _submit_sct_run(api_client, fake_test), _submit_sct_run(api_client, fake_test)
    marker = f"m{uuid4().hex}"
    _submit_event(api_client, first_run, "ERROR", f"Compaction failed with {marker} on node-1", now_ts())
    _submit_event(api_client, second_run, "CRITICAL", f"Node node-2 lost data: {marker}", now_ts())

    runs = search_until(api_client, marker, lambda runs: len(runs) == 2)

    assert {group["run"]["run_id"] for group in runs} == {first_run, second_run}
    for group in runs:
        assert group["run"]["test_name"] == fake_test.name
        assert group["run"]["build_id"] == fake_test.build_system_id
        assert {"status", "build_number", "start_time", "scylla_version", "test_id"} <= group["run"].keys()
        [event] = group["events"]
        assert marker in event["message"]
        assert event["run_id"] == group["run"]["run_id"]
        assert event["match"] == {"words": 1, "of": 1}


def test_search_tells_how_many_query_words_each_event_holds(api_client, fake_test):
    run_id = _submit_sct_run(api_client, fake_test)
    marker, absent = f"m{uuid4().hex}", f"x{uuid4().hex}"
    _submit_event(api_client, run_id, "ERROR", f"Compaction failed with {marker} on node-1", now_ts())

    runs = search_until(api_client, f"{marker} compaction {absent} {marker}", lambda runs: any(
        group["run"]["run_id"] == run_id for group in runs))

    [group] = [group for group in runs if group["run"]["run_id"] == run_id]
    assert group["events"][0]["match"] == {"words": 2, "of": 3}


def test_phrase_search_matches_the_words_in_their_order(api_client, fake_test):
    run_id = _submit_sct_run(api_client, fake_test)
    first, second = f"a{uuid4().hex}", f"b{uuid4().hex}"
    _submit_event(api_client, run_id, "ERROR", f"Disk {first} {second} is full", now_ts())

    runs = search_until(api_client, f"{first} {second}", lambda runs: bool(runs), phrase=True)
    assert [group["run"]["run_id"] for group in runs] == [run_id]
    assert search(api_client, f"{second} {first}", phrase=True)["response"]["runs"] == []


def test_search_rejects_a_query_without_words(api_client):
    body = search(api_client, "(): -- !! ::")

    assert body["status"] == "error"
    assert body["response"]["exception"] == "DataValidationError"


def test_query_syntax_in_the_text_is_searched_as_words(api_client):
    body = search(api_client, 'AND ( "unterminated key: value [x')

    assert body["status"] == "ok", body


@pytest.mark.parametrize(("query", "phrase", "expected"), [
    ("Reactor STALLED reactor", False, "reactor stalled"),
    ("NOT (a:b) OR c", False, "not a b or c"),
    ("std::bad_alloc thrown", True, '"std bad_alloc thrown"'),
    ("one one two", True, '"one one two"'),
])
def test_fulltext_query_keeps_lowercased_words(query, phrase, expected):
    assert fulltext_query(query, phrase) == expected


def test_fulltext_query_caps_the_words():
    query = " ".join(f"w{index}" for index in range(300))

    assert len(fulltext_query(query, phrase=False).split()) == 256


def test_fulltext_query_without_words_is_a_validation_error():
    with pytest.raises(DataValidationError):
        fulltext_query("-- ::", phrase=False)


@pytest.mark.parametrize(("terms", "message", "expected"), [
    (["reactor", "stalled"], "Reactor stalled for 512 ms", {"words": 2, "of": 2}),
    (["reactor", "semaphore"], "Reactor stalled for 512 ms", {"words": 1, "of": 2}),
    (["bad_alloc"], "std::bad_alloc thrown", {"words": 1, "of": 1}),
    (["stall"], "Reactor stalled", {"words": 0, "of": 1}),
])
def test_word_match_counts_the_query_words_in_the_message(terms, message, expected):
    assert word_match(terms, message) == expected
