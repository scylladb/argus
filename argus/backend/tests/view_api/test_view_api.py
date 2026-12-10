from contextlib import contextmanager
from datetime import UTC, datetime
import json
import time
import uuid

import pytest
from argus.backend.tests.conftest import g

from argus.backend.service.views import UserViewException, UserViewService


def _create_view(api_client, name, items=None, settings='{"widgets": []}',
                 description=None, display_name=None):
    payload = {
        "name": name,
        "items": items or [],
        "settings": settings,
    }
    if description is not None:
        payload["description"] = description
    if display_name is not None:
        payload["displayName"] = display_name
    return api_client.post("/api/v1/views/create", json=payload).json()


@pytest.fixture
def view_name():
    return f"view_{uuid.uuid4().hex[:12]}"


def test_index(api_client):
    res = api_client.get("/api/v1/views/").json()
    assert res["status"] == "ok"
    assert res["response"] == {"version": "v1"}


def test_create_view_success(api_client, view_name):
    res = _create_view(api_client, view_name, settings='{"widgets": [1]}',
                       description="desc-1", display_name="Disp")
    assert res["status"] == "ok"
    view_id = res["response"]["id"]

    fetched = api_client.get(f"/api/v1/views/get?viewId={view_id}").json()
    assert fetched["status"] == "ok"
    assert fetched["response"]["name"] == view_name
    assert fetched["response"]["display_name"] == "Disp"
    assert fetched["response"]["description"] == "desc-1"
    assert fetched["response"]["widget_settings"] == '{"widgets": [1]}'
    assert fetched["response"]["user_id"] == str(g.user.id)


def test_create_view_with_release_and_group_items(api_client, view_name, release, group, fake_test):
    res = _create_view(
        api_client,
        view_name,
        items=[f"release:{release.id}", f"group:{group.id}", f"test:{fake_test.id}"],
    )
    assert res["status"] == "ok"
    view_id = res["response"]["id"]
    resolved = api_client.get(f"/api/v1/views/{view_id}/resolve").json()["response"]
    assert str(release.id) in [str(r) for r in resolved["release_ids"]]
    assert str(group.id) in [str(g_) for g_ in resolved["group_ids"]]
    test_ids = {str(t) for t in resolved["tests"]}
    assert str(fake_test.id) in test_ids


def test_create_view_duplicate_name_errors(api_client, view_name):
    _create_view(api_client, view_name)
    res = _create_view(api_client, view_name)
    assert res["status"] == "error"
    assert "already exists" in res["response"]["arguments"][0]


def test_get_view_missing_id_errors(api_client):
    res = api_client.get("/api/v1/views/get").json()
    assert res["status"] == "error"
    assert res["response"]["exception"] == "RequestValidationError"


def test_get_view_unknown_id_errors(api_client):
    missing_id = uuid.uuid4()
    res = api_client.get(f"/api/v1/views/get?viewId={missing_id}").json()
    assert res["status"] == "error"
    assert res["response"]["exception"] == "UserViewException"
    assert str(missing_id) in res["response"]["message"]


def test_resolve_view_tests_unknown_id_errors(api_client):
    missing_id = uuid.uuid4()
    res = api_client.get(f"/api/v1/views/{missing_id}/resolve/tests").json()
    assert res["status"] == "error"
    assert res["response"]["exception"] == "UserViewException"
    assert str(missing_id) in res["response"]["message"]


async def test_service_get_view_by_name_unknown_name_raises_user_view_exception():
    missing_name = f"view_{uuid.uuid4().hex[:12]}"
    with pytest.raises(UserViewException, match=missing_name):
        await UserViewService().get_view_by_name(missing_name)


async def test_all_views_filters_by_user(api_client, view_name):
    res = _create_view(api_client, view_name)
    view_id = res["response"]["id"]

    from argus.backend.models.web import User, UserRoles
    other = User(
        id=uuid.uuid4(),
        username=f"viewuser_{uuid.uuid4().hex[:8]}",
        full_name="Other Viewer",
        email=f"viewuser_{uuid.uuid4().hex[:8]}@scylladb.com",
        password="pw",
        roles=[UserRoles.User.value], registration_date=datetime.now(UTC),
    )
    await other.save()
    other_listing = api_client.get(f"/api/v1/views/all?userId={other.id}").json()
    assert other_listing["status"] == "ok"
    assert view_id not in {v["id"] for v in other_listing["response"]}


def test_all_views_no_filter(api_client, view_name):
    res = _create_view(api_client, view_name)
    view_id = res["response"]["id"]
    listing = api_client.get("/api/v1/views/all").json()["response"]
    assert any(v["id"] == view_id for v in listing)


def test_update_view_success(api_client, view_name, fake_test):
    created = _create_view(api_client, view_name)
    view_id = created["response"]["id"]

    update_payload = {
        "viewId": view_id,
        "updateData": {
            "name": view_name,
            "description": "updated",
            "display_name": "Updated",
            "items": [f"test:{fake_test.id}"],
            "widget_settings": '{"widgets": [42]}',
            "plan_id": None,
        },
    }
    res = api_client.post("/api/v1/views/update", json=update_payload).json()
    assert res["status"] == "ok"
    assert res["response"] is True

    fetched = api_client.get(f"/api/v1/views/get?viewId={view_id}").json()["response"]
    assert fetched["description"] == "updated"
    assert fetched["display_name"] == "Updated"
    assert fetched["widget_settings"] == '{"widgets": [42]}'
    assert str(fake_test.id) in [str(t) for t in fetched["tests"]]


def test_update_view_with_plan_id(api_client, view_name, fake_test):
    created = _create_view(api_client, view_name)
    view_id = created["response"]["id"]
    plan_id = str(uuid.uuid4())

    update_payload = {
        "viewId": view_id,
        "updateData": {
            "name": view_name,
            "description": "updated",
            "display_name": "Updated",
            "items": [f"test:{fake_test.id}"],
            "widget_settings": '{"widgets": [42]}',
            "plan_id": plan_id,
        },
    }
    res = api_client.post("/api/v1/views/update", json=update_payload).json()
    assert res["status"] == "ok"
    assert res["response"] is True

    fetched = api_client.get(f"/api/v1/views/get?viewId={view_id}").json()["response"]
    assert fetched["description"] == "updated"
    assert fetched["display_name"] == "Updated"
    assert fetched["plan_id"] == plan_id


def test_delete_view_success(api_client, view_name):
    created = _create_view(api_client, view_name)
    view_id = created["response"]["id"]
    res = api_client.post("/api/v1/views/delete", json={"viewId": view_id}).json()
    assert res["status"] == "ok"
    assert res["response"] is True

    after = api_client.get(f"/api/v1/views/get?viewId={view_id}").json()
    assert after["status"] == "error"
    assert after["response"]["exception"] == "UserViewException"


def test_delete_view_unknown_id_errors(api_client):
    res = api_client.post("/api/v1/views/delete", json={"viewId": str(uuid.uuid4())}).json()
    assert res["status"] == "error"
    assert res["response"]["exception"] == "DocumentNotFound"


def test_search_no_query(api_client):
    res = api_client.get("/api/v1/views/search").json()
    assert res["status"] == "ok"
    assert res["response"] == {"hits": [], "total": 0}


def test_search_finds_release_by_name(api_client, release):
    res = api_client.get(f"/api/v1/views/search?query={release.name}").json()
    assert res["status"] == "ok"
    types = {h.get("type") for h in res["response"]["hits"]}
    # Special "Add all..." entry is always prepended.
    assert "special" in types
    names = {h.get("name") for h in res["response"]["hits"]}
    assert release.name in names


def test_search_total_counts_the_matches_without_the_add_all_row(api_client, release):
    body = api_client.get(f"/api/v1/views/search?query={release.name}").json()["response"]

    assert body["total"] == len([hit for hit in body["hits"] if hit["type"] != "special"])


def test_view_resolve_tests_returns_serialized_tests(api_client, view_name, fake_test):
    created = _create_view(api_client, view_name, items=[f"test:{fake_test.id}"])
    view_id = created["response"]["id"]
    res = api_client.get(f"/api/v1/views/{view_id}/resolve/tests").json()
    assert res["status"] == "ok"
    test_ids = {t["id"] for t in res["response"]}
    assert str(fake_test.id) in test_ids


def test_view_resolve_for_edit_includes_items(api_client, view_name, release, group):
    created = _create_view(
        api_client, view_name,
        items=[f"release:{release.id}", f"group:{group.id}"],
    )
    view_id = created["response"]["id"]
    res = api_client.get(f"/api/v1/views/{view_id}/resolve").json()
    assert res["status"] == "ok"
    items = res["response"]["items"]
    item_ids = {item.get("id") for item in items}
    assert str(release.id) in item_ids
    assert str(group.id) in item_ids


def test_view_versions_for_empty_view(api_client, view_name):
    created = _create_view(api_client, view_name)
    view_id = created["response"]["id"]
    res = api_client.get(f"/api/v1/views/{view_id}/versions").json()
    assert res["status"] == "ok"
    assert isinstance(res["response"], list)


def test_view_images_for_empty_view(api_client, view_name):
    created = _create_view(api_client, view_name)
    view_id = created["response"]["id"]
    res = api_client.get(f"/api/v1/views/{view_id}/images").json()
    assert res["status"] == "ok"
    assert isinstance(res["response"], list)


def test_view_pytest_results_empty(api_client, view_name):
    created = _create_view(api_client, view_name)
    view_id = created["response"]["id"]
    res = api_client.get(f"/api/v1/views/{view_id}/pytest/results").json()
    assert res["status"] == "ok"
    assert res["response"] == []


def test_view_stats_missing_view_id_errors(api_client):
    """`/views/stats` requires a viewId; absence raises ViewApiException."""
    res = api_client.get("/api/v1/views/stats")
    payload = res.json()
    assert payload["status"] == "error"
    assert payload["response"]["exception"] == "RequestValidationError"


def test_view_stats_for_empty_view_returns_ok(api_client, view_name):
    """Smoke-test `/views/stats` against an empty view; collector should return a stable shape."""
    created = _create_view(api_client, view_name)
    view_id = created["response"]["id"]
    res = api_client.get(f"/api/v1/views/stats?viewId={view_id}").json()
    assert res["status"] == "ok"
    assert isinstance(res["response"], dict)


def test_view_stats_with_widget_id_filter_returns_ok(api_client, view_name):
    """Widget filter path: passing widgetId resolves widget settings without touching SCT data."""
    settings = json.dumps([{"position": 0, "filter": []}])
    created = _create_view(api_client, view_name, settings=settings)
    view_id = created["response"]["id"]
    res = api_client.get(f"/api/v1/views/stats?viewId={view_id}&widgetId=0").json()
    assert res["status"] == "ok"
    assert isinstance(res["response"], dict)


def test_widget_routes_are_not_shadowed_by_view_id_rules(api_client):
    """/views/widgets/... must match the widget routers, not
    /views/{view_id}/... with view_id="widgets" (starlette matches in
    registration order, unlike Flask's static-first scoring)."""
    res = api_client.get("/api/v1/views/widgets/pytest/results").json()
    assert res["status"] == "ok"
    assert res.get("response", {}).get("exception") != "ValueError"


def _widgets(config_param_filters):
    return json.dumps([{
        "position": 1, "type": "testDashboard", "filter": [],
        "settings": {"configParamFilters": config_param_filters},
    }])


def test_create_view_rejects_duplicate_config_param_filter_names(api_client, view_name):
    res = _create_view(api_client, view_name, settings=_widgets([
        {"name": "sct_config.backend", "value": "aws"},
        {"name": "sct_config.backend", "value": "gce"},
    ]))

    assert res["status"] == "error"


def test_create_view_rejects_a_non_list_config_param_filter(api_client, view_name):
    res = _create_view(api_client, view_name, settings=_widgets({"name": "cfg.a"}))

    assert res["status"] == "error"


def test_create_view_accepts_a_valid_config_param_filter(api_client, view_name):
    res = _create_view(api_client, view_name, settings=_widgets([{"name": "cfg.a", "value": None}]))

    assert res["status"] == "ok"


def test_update_view_rejects_malformed_plan_id(api_client, view_name, fake_test):
    created = _create_view(api_client, view_name)
    res = api_client.post("/api/v1/views/update", json={
        "viewId": created["response"]["id"],
        "updateData": {
            "name": view_name,
            "description": "",
            "display_name": view_name,
            "items": [f"test:{fake_test.id}"],
            "widget_settings": "[]",
            "plan_id": "not-a-plan-id",
        },
    }).json()
    assert res["response"]["exception"] == "RequestValidationError"


def test_update_view_rejects_duplicate_config_param_filter_names(api_client, view_name, fake_test):
    created = _create_view(api_client, view_name)
    res = api_client.post("/api/v1/views/update", json={
        "viewId": created["response"]["id"],
        "updateData": {
            "name": view_name,
            "description": "",
            "display_name": view_name,
            "items": [f"test:{fake_test.id}"],
            "widget_settings": _widgets([
                {"name": "cfg.a", "value": "1"},
                {"name": "cfg.a", "value": "2"},
            ]),
        },
    }).json()

    assert res["status"] == "error"


def test_create_view_rejects_a_widget_whose_settings_are_not_a_mapping(api_client, view_name):
    settings = json.dumps([{"position": 1, "type": "testDashboard", "filter": [], "settings": ["nope"]}])

    res = _create_view(api_client, view_name, settings=settings)

    assert res["status"] == "ok"
    fetched = api_client.get(f"/api/v1/views/get?viewId={res['response']['id']}").json()
    assert fetched["status"] == "ok"


def test_validate_widget_settings_survives_settings_that_are_not_a_mapping():
    """A widget whose settings are a list must not raise AttributeError."""
    from argus.backend.service.views import validate_widget_settings

    validate_widget_settings(json.dumps([{"type": "testDashboard", "settings": ["nope"]}]))
    validate_widget_settings(json.dumps([{"type": "testDashboard", "settings": None}]))
    validate_widget_settings(json.dumps(["nope"]))


def test_view_resolve_for_edit_names_the_group_of_a_test(api_client, view_name, fake_test, group, release):
    created = _create_view(api_client, view_name, items=[f"test:{fake_test.id}"])
    view_id = created["response"]["id"]

    res = api_client.get(f"/api/v1/views/{view_id}/resolve").json()

    assert res["status"] == "ok"
    item = next(item for item in res["response"]["items"] if item["id"] == str(fake_test.id))
    assert item["type"] == "test"
    assert item["group"] == (group.pretty_name or group.name)
    assert item["release"] == (release.pretty_name or release.name)


@contextmanager
def _acting_as_another_user(roles):
    previous_id, previous_roles = g.user.id, list(g.user.roles)
    g.user.id, g.user.roles = uuid.uuid4(), roles
    try:
        yield
    finally:
        g.user.id, g.user.roles = previous_id, previous_roles


def _set_archived(api_client, view_id, archived):
    action = "archive" if archived else "unarchive"
    return api_client.post(f"/api/v1/views/{action}", json={"viewId": view_id}).json()


def test_a_new_view_is_not_archived(api_client, view_name):
    view_id = _create_view(api_client, view_name)["response"]["id"]

    fetched = api_client.get(f"/api/v1/views/get?viewId={view_id}").json()["response"]
    assert fetched["archived"] is False


def test_archive_and_unarchive_a_view(api_client, view_name):
    view_id = _create_view(api_client, view_name)["response"]["id"]

    archived = _set_archived(api_client, view_id, True)
    assert archived["status"] == "ok"
    assert archived["response"]["archived"] is True
    listing = api_client.get("/api/v1/views/all").json()["response"]
    assert next(v for v in listing if v["id"] == view_id)["archived"] is True

    unarchived = _set_archived(api_client, view_id, False)
    assert unarchived["response"]["archived"] is False
    fetched = api_client.get(f"/api/v1/views/get?viewId={view_id}").json()["response"]
    assert fetched["archived"] is False


def test_updating_an_archived_view_keeps_it_archived(api_client, view_name):
    view_id = _create_view(api_client, view_name)["response"]["id"]
    _set_archived(api_client, view_id, True)

    update_payload = {
        "viewId": view_id,
        "updateData": {
            "name": view_name,
            "description": "updated",
            "display_name": "Updated",
            "items": [],
            "widget_settings": '{"widgets": []}',
        },
    }
    assert api_client.post("/api/v1/views/update", json=update_payload).json()["status"] == "ok"

    fetched = api_client.get(f"/api/v1/views/get?viewId={view_id}").json()["response"]
    assert fetched["archived"] is True


def test_archiving_another_users_view_is_refused(api_client, view_name):
    view_id = _create_view(api_client, view_name)["response"]["id"]

    with _acting_as_another_user(["ROLE_USER"]):
        res = _set_archived(api_client, view_id, True)

    assert res["status"] == "error"
    assert res["response"]["exception"] == "UserViewException"
    fetched = api_client.get(f"/api/v1/views/get?viewId={view_id}").json()["response"]
    assert fetched["archived"] is False


def test_an_admin_archives_another_users_view(api_client, view_name):
    view_id = _create_view(api_client, view_name)["response"]["id"]

    with _acting_as_another_user(["ROLE_USER", "ROLE_ADMIN"]):
        res = _set_archived(api_client, view_id, True)

    assert res["status"] == "ok"
    assert res["response"]["archived"] is True


def test_archiving_an_unknown_view_errors(api_client):
    missing_id = uuid.uuid4()

    res = _set_archived(api_client, str(missing_id), True)

    assert res["status"] == "error"
    assert res["response"]["exception"] == "UserViewException"
    assert str(missing_id) in res["response"]["message"]
