import asyncio
import logging
from typing import Annotated
from uuid import UUID

import requests
from fastapi import APIRouter, Body, Depends, Query, Request
from pydantic import BaseModel
from starlette.responses import RedirectResponse, Response

from argus.backend.controller import (
    chat_api,
    client_api,
    cost_api,
    health_api,
    notification_api,
    planner_api,
    results_api,
    run_config_api,
    team,
    testrun_api,
    view_api,
)
from argus.backend.error_handlers import APIException
from argus.backend.models.web import ArgusGroup, ArgusRelease, ArgusTest, User
from argus.backend.rendering import url_for
from argus.backend.service.argus_service import ArgusService, ScheduleUpdateRequest
from argus.backend.service.release_cleanup import ReleaseCleanupService
from argus.backend.service.release_summary import ReleaseSummaryService
from argus.backend.service.stats import ReleaseStatsCollector, summarize_release_stats
from argus.backend.service.test_move import TestMoveService
from argus.backend.service.testrun import TestRunService
from argus.backend.service.user import DEFAULT_API_TOKEN_DURATION, UserService, api_current_user
from argus.backend.util.common import NoneIfEmpty
from argus.backend.util.encoders import APIResponse

LOGGER = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v1")
router.include_router(chat_api.identity_router)
router.include_router(chat_api.router)
router.include_router(client_api.router)
router.include_router(cost_api.router)
router.include_router(health_api.router)
router.include_router(notification_api.router)
router.include_router(testrun_api.router)
router.include_router(planner_api.router)
router.include_router(team.router)
router.include_router(view_api.router)
router.include_router(run_config_api.router)
router.include_router(results_api.router)


class SetTestPluginRequest(BaseModel):
    plugin_name: str


class TestMoveRequest(BaseModel):
    targetTestId: UUID | None = None
    buildId: str | None = None


class ScheduleCommentUpdateRequest(BaseModel):
    releaseId: UUID
    groupId: UUID
    testId: UUID
    newComment: str


@router.get("/version", name="api.app_version")
async def app_version():
    service = ArgusService()
    argus_version = await service.get_version()
    return APIResponse({
        "status": "ok",
        "response": {
            "commit_id": argus_version
        }
    })


@router.get("/test/{build_id:path}/{build_number:int}", name="api.get_run_by_build")
async def get_run_by_build(asgi_request: Request, build_id: str, build_number: int,
                     user: User = Depends(api_current_user)):
    # JSON sibling of main.get_run_by_build: resolve the runs of a build from
    # its build_system_id + Jenkins build number and return them with the
    # Argus URL of the build.
    runs = await TestRunService().get_runs_by_build_number(build_id, build_number)
    if not runs:
        raise Exception(f"Run not found for {build_id} #{build_number}")
    run_path = url_for(asgi_request, "main.get_run_by_build", build_id=build_id, build_number=build_number)
    return APIResponse({
        "status": "ok",
        "response": {
            "runs": [{"run_id": str(run.id), "plugin_name": run._plugin_name} for run in runs],
            "url": str(asgi_request.base_url).rstrip("/") + run_path,
        }
    })


@router.get("/releases", name="api.releases")
async def releases(force_all: bool = Query(False, alias="all"),
             user: User = Depends(api_current_user)):
    service = ArgusService()
    all_releases = await service.get_releases()
    return APIResponse({
        "status": "ok",
        "response": [d.model_dump() for d in all_releases if d.enabled or force_all]
    })


@router.get("/release/activity", name="api.release_activity")
async def release_activity(release_name: str = Query(..., alias="releaseName"),
                     user: User = Depends(api_current_user)):
    service = ArgusService()
    activity_data = await service.fetch_release_activity(release_name)

    return APIResponse({
        "status": "ok",
        "response": activity_data
    })


@router.get("/release/planner/data", name="api.release_planner_data")
async def release_planner_data(release_id: UUID = Query(..., alias="releaseId"),
                         user: User = Depends(api_current_user)):
    service = ArgusService()
    planner_data = await service.get_planner_data(release_id)
    return APIResponse({
        "status": "ok",
        "response": planner_data
    })


@router.get("/release/{release_id}/versions", name="api.release_versions")
async def release_versions(release_id: UUID, user: User = Depends(api_current_user)):
    service = ArgusService()
    distinct_versions = await service.get_distinct_release_versions(release_id=release_id)

    return APIResponse({
        "status": "ok",
        "response": distinct_versions
    })


@router.get("/release/{release_id}/version_summary", name="api.release_version_summary")
async def release_version_summary(release_id: UUID, user: User = Depends(api_current_user)):
    return APIResponse({
        "status": "ok",
        "response": await ReleaseSummaryService().get(release_id)
    })


@router.get("/release/{release_id}/pytest/results", name="api.release_pytest_results")
async def release_pytest_results(release_id: UUID, user: User = Depends(api_current_user)):
    service = TestRunService()
    res = await service.get_pytest_release_results(release_id=release_id)

    return APIResponse({
        "status": "ok",
        "response": res
    })


@router.get("/release/{release_id}/images", name="api.release_images")
async def release_images(release_id: UUID, user: User = Depends(api_current_user)):
    service = ArgusService()
    distinct_images = await service.get_distinct_release_images(release_id=release_id)

    return APIResponse({
        "status": "ok",
        "response": distinct_images
    })


@router.get("/release/planner/comment/get/test", name="api.get_planner_comment_by_test")
async def get_planner_comment_by_test(test_id: UUID = Query(..., alias="id")):
    service = ArgusService()
    planner_comments_by_test = await service.get_planner_comment_by_test(test_id)

    return APIResponse({
        "status": "ok",
        "response": planner_comments_by_test
    })


@router.post("/release/schedules/comment/update", name="api.release_schedules_comment_update")
async def release_schedules_comment_update(payload: ScheduleCommentUpdateRequest,
                                           user: User = Depends(api_current_user)):
    service = ArgusService()
    comment_update_result = await service.update_schedule_comment(
        release_id=payload.releaseId, group_id=payload.groupId, test_id=payload.testId,
        new_comment=payload.newComment)

    return APIResponse({
        "status": "ok",
        "response": comment_update_result
    })


@router.get("/release/schedules", name="api.release_schedules")
async def release_schedules(release: UUID = Query(..., alias="releaseId"),
                      user: User = Depends(api_current_user)):
    service = ArgusService()
    release_schedules_data = await service.get_schedules_for_release(release)

    return APIResponse({
        "status": "ok",
        "response": release_schedules_data
    })


@router.post("/release/schedules/assignee/update", name="api.release_schedules_assignee_update")
async def release_schedules_assignee_update(payload: dict = Body(...),
                                      user: User = Depends(api_current_user)):
    service = ArgusService()
    assignee_update_status = await service.update_schedule_assignees(payload)

    return APIResponse({
        "status": "ok",
        "response": assignee_update_status
    })


@router.get("/release/assignees/groups", name="api.group_assignees")
async def group_assignees(release_id: UUID = Query(..., alias="releaseId"),
                    version: str | None = Query(None),
                    plan_id: Annotated[UUID | None, NoneIfEmpty, Query(alias="planId")] = None,
                    user: User = Depends(api_current_user)):
    service = ArgusService()
    group_assignees_list = await service.get_groups_assignees(release_id, version, plan_id)

    return APIResponse({
        "status": "ok",
        "response": group_assignees_list
    })


@router.get("/release/assignees/tests", name="api.tests_assignees")
async def tests_assignees(group_id: UUID = Query(..., alias="groupId"),
                    version: str | None = Query(None),
                    plan_id: Annotated[UUID | None, NoneIfEmpty, Query(alias="planId")] = None,
                    user: User = Depends(api_current_user)):
    service = ArgusService()
    tests_assignees_list = await service.get_tests_assignees(group_id, version, plan_id)

    return APIResponse({
        "status": "ok",
        "response": tests_assignees_list
    })


@router.post("/release/schedules/submit", name="api.release_schedules_submit")
async def release_schedules_submit(payload: dict = Body(...),
                             user: User = Depends(api_current_user)):
    service = ArgusService()
    schedule_submit_result = await service.submit_new_schedule(
        release=payload["releaseId"],
        start_time=payload["start"],
        end_time=payload["end"],
        tests=payload["tests"],
        groups=payload["groups"],
        assignees=payload["assignees"],
        tag=payload["tag"],
        comments=payload.get("comments"),
        group_ids=payload.get("groupIds"),
    )

    return APIResponse({
        "status": "ok",
        "response": schedule_submit_result
    })


@router.post("/release/schedules/delete", name="api.release_schedules_delete")
async def release_schedules_delete(payload: dict = Body(...),
                             user: User = Depends(api_current_user)):
    service = ArgusService()
    schedule_delete_result = await service.delete_schedule(payload)

    return APIResponse({
        "status": "ok",
        "response": schedule_delete_result
    })


@router.post("/release/schedules/update", name="api.release_schedule_update")
async def release_schedule_update(payload: dict = Body(...),
                            user: User = Depends(api_current_user)):
    req = ScheduleUpdateRequest(**payload)
    service = ArgusService()
    update_result = await service.update_schedule(
        release_id=req.release_id,
        schedule_id=req.schedule_id,
        old_tests=req.old_tests,
        new_tests=req.new_tests,
        comments=req.comments,
        assignee=req.assignee
    )

    return APIResponse({
        "status": "ok",
        "response": update_result
    })


@router.get("/groups", name="api.argus_groups")
async def argus_groups(release_id: UUID = Query(..., alias="releaseId"),
                 force_all: bool = Query(False, alias="all"),
                 user: User = Depends(api_current_user)):
    service = ArgusService()
    groups = await service.get_groups(release_id)
    result_groups = [group.model_dump() for group in groups if group.enabled or force_all]

    return APIResponse({
        "status": "ok",
        "response": result_groups
    })


@router.get("/tests", name="api.argus_tests")
async def argus_tests(group_id: UUID = Query(..., alias="groupId"),
                force_all: bool = Query(False, alias="all"),
                user: User = Depends(api_current_user)):
    service = ArgusService()
    tests = await service.get_tests(group_id=group_id)
    result_tests = [t.model_dump() for t in tests if t.enabled or force_all]

    return APIResponse({
        "status": "ok",
        "response": result_tests
    })


@router.delete("/group/{group_id}", name="api.delete_group")
async def delete_group(group_id: UUID, user: User = Depends(api_current_user)):
    await ReleaseCleanupService().delete_group(group_id=group_id, user=user)

    return APIResponse({
        "status": "ok",
        "response": {"deleted": group_id}
    })


@router.delete("/test/{test_id}", name="api.delete_test")
async def delete_test(test_id: UUID, user: User = Depends(api_current_user)):
    await ReleaseCleanupService().delete_test(test_id=test_id, user=user)

    return APIResponse({
        "status": "ok",
        "response": {"deleted": test_id}
    })


@router.post("/test/{test_ref:path}/move/preview", name="api.preview_test_move")
async def preview_test_move(test_ref: str, payload: TestMoveRequest, user: User = Depends(api_current_user)):
    preview = await TestMoveService().preview(test_ref, target_test_id=payload.targetTestId, build_id=payload.buildId)

    return APIResponse({
        "status": "ok",
        "response": preview,
    })


@router.post("/test/{test_ref:path}/move", name="api.move_test")
async def move_test(test_ref: str, payload: TestMoveRequest, user: User = Depends(api_current_user)):
    result = await TestMoveService().move(test_ref, target_test_id=payload.targetTestId, build_id=payload.buildId,
                                          user=user)

    return APIResponse({
        "status": "ok",
        "response": result,
    })


@router.get("/release/{release_id}/details", name="api.get_release_details")
async def get_release_details(release_id: UUID, user: User = Depends(api_current_user)):
    release = await ArgusRelease.get(id=release_id)
    return APIResponse({
        "status": "ok",
        "response": release,
    })


@router.get("/group/{group_id}/details", name="api.get_group_details")
async def get_group_details(group_id: UUID, user: User = Depends(api_current_user)):
    group = await ArgusGroup.get(id=group_id)
    return APIResponse({
        "status": "ok",
        "response": group,
    })


@router.get("/test/{test_id}/details", name="api.get_test_details")
async def get_test_details(test_id: UUID, user: User = Depends(api_current_user)):
    test = await ArgusTest.get(id=test_id)
    return APIResponse({
        "status": "ok",
        "response": test
    })


@router.post("/test/{test_id}/set_plugin", name="api.set_test_plugin")
async def set_test_plugin(test_id: UUID, payload: SetTestPluginRequest,
                    user: User = Depends(api_current_user)):
    test: ArgusTest = await ArgusTest.get(id=test_id)
    test.plugin_name = payload.plugin_name
    await test.save()

    return APIResponse({
        "status": "ok",
        "response": test
    })


@router.get("/test-info", name="api.test_info")
async def test_info(test_id: UUID = Query(..., alias="testId"),
              user: User = Depends(api_current_user)):
    service = ArgusService()
    info = await service.get_test_info(test_id=test_id)

    return APIResponse({
        "status": "ok",
        "response": info
    })


@router.get("/test_run/comment/get", name="api.get_test_run_comment")  # TODO: remove
async def get_test_run_comment(comment_id: UUID = Query(..., alias="commentId"),
                         user: User = Depends(api_current_user)):
    service = ArgusService()
    comment = await service.get_comment(comment_id=comment_id)
    return APIResponse({
        "status": "ok",
        "response": comment if comment else False
    })


@router.get("/users", name="api.user_info")
async def user_info(user: User = Depends(api_current_user)):
    result = await UserService().get_users()

    return APIResponse({
        "status": "ok",
        "response": result
    })


@router.get("/release/stats/v2", name="api.release_stats_v2")
async def release_stats_v2(release: str = Query(...), limited: bool = Query(...),
                     version: str | None = Query(None, alias="productVersion"),
                     image_id: str | None = Query(None, alias="imageId"),
                     include_no_version: bool = Query(True, alias="includeNoVersion"),
                     force: bool = Query(...),
                     user: User = Depends(api_current_user)):
    stats = await ReleaseStatsCollector(
        release_name=release, release_version=version).collect(
            limited=limited,
            force=force,
            include_no_version=include_no_version,
            image_id=image_id
    )

    return APIResponse({
        "status": "ok",
        "response": stats
    })


@router.get("/release/stats/summary", name="api.release_stats_summary")
async def release_stats_summary(release: str = Query(...), force: bool = Query(False),
                                user: User = Depends(api_current_user)):
    stats = await ReleaseStatsCollector(release_name=release).collect(
        limited=False, force=force, include_no_version=True)

    return APIResponse({
        "status": "ok",
        "response": summarize_release_stats(stats)
    })


@router.get("/test_runs/poll", name="api.test_runs_poll")
async def test_runs_poll(user: User = Depends(api_current_user)):
    raise APIException("This endpoint has been removed")


@router.get("/test_run/poll", name="api.test_run_poll_single")
async def test_run_poll_single(user: User = Depends(api_current_user)):
    raise APIException("This endpoint has been removed")


@router.post("/release/create", name="api.release_create")
async def release_create(payload: dict = Body(...), user: User = Depends(api_current_user)):
    service = ArgusService()
    result = await service.create_release(payload)

    return APIResponse({
        "status": "ok",
        "response": result
    })


@router.get("/artifact/resolveSize", name="api.resolve_artifact_size")
async def resolve_artifact_size(link: str = Query(..., alias="l"),
                          user: User = Depends(api_current_user)):
    length = await TestRunService().resolve_artifact_size(link)

    return APIResponse({
        "status": "ok",
        "response": {
            "artifactSize": length,
        }
    })


@router.api_route("/s3/{bucket_name}/{bucket_path:path}", methods=["GET", "HEAD"], name="api.s3_generic_proxy")
async def s3_generic_proxy(bucket_name: str, bucket_path: str,
                     user: User = Depends(api_current_user)):
    service = TestRunService()
    result = await service.proxy_s3_file(
        bucket_name=bucket_name,
        bucket_path=bucket_path
    )

    return RedirectResponse(result, status_code=302)


class UserTokenRequest(BaseModel):
    duration: str | None = DEFAULT_API_TOKEN_DURATION


@router.post("/user/token", name="api.user_token")
async def user_token(payload: UserTokenRequest = Body(default_factory=UserTokenRequest),
               user: User = Depends(api_current_user)):
    """Issue an additional API token for the caller (used by ``argus auth login``).

    Only a digest of the token is stored, so existing tokens cannot be read back.
    ``duration`` (e.g. ``60d``, ``24h``) defaults to 365 days; ``null`` issues a
    non-expiring token.
    """
    issued = await UserService().generate_token(user=user, duration=payload.duration)

    return APIResponse({
        "status": "ok",
        "response": {
            "token": issued.token,
            "expiration_date": issued.expiration_date,
        }
    })


@router.get("/user/token", name="api.user_token_info")
async def user_token_info(asgi_request: Request, user: User = Depends(api_current_user)):
    """Return the expiration of the API token that authenticated this request."""
    api_token = getattr(asgi_request.state, "api_token", None)
    if api_token is None:
        raise APIException("Request is not authenticated with an API token")

    return APIResponse({
        "status": "ok",
        "response": {
            "expiration_date": api_token.expiration_date,
        }
    })


@router.get("/user/jobs", name="api.user_jobs")
async def user_jobs(user: User = Depends(api_current_user)):
    service = ArgusService()
    result = await service.get_jobs_for_user(user=user)

    return APIResponse({
        "status": "ok",
        "response": result
    })


@router.get("/user/planned_jobs", name="api.user_planned_jobs")
async def user_planned_jobs(user: User = Depends(api_current_user)):
    service = ArgusService()
    result = await service.get_planned_jobs_for_user(user=user)

    return APIResponse({
        "status": "ok",
        "response": result
    })


@router.get("/user/preferences", name="api.user_preferences")
async def user_preferences(user: User = Depends(api_current_user)):
    return APIResponse({
        "status": "ok",
        "response": await UserService().get_preferences(user),
    })


@router.api_route("/zeus/{endpoint:path}", methods=["GET", "POST", "HEAD", "PUT", "DELETE"],
                  name="api.zeus_proxy")
async def zeus_proxy(asgi_request: Request, endpoint: str,
                     user: User = Depends(api_current_user)):
    # the body is forwarded verbatim — a Body(...) param would make FastAPI
    # JSON-parse it and fail validation on any JSON payload
    body = await asgi_request.body()
    config = asgi_request.app.state.config
    zeus_host = config.get("ZEUS_HOST")
    zeus_schema = config.get("ZEUS_SCHEMA", "http")
    zeus_token = config.get("ZEUS_TOKEN")
    if not zeus_host:
        raise Exception("ZEUS_HOST is not configured, proxying is impossible.")
    if not zeus_token:
        raise Exception("Missing authorization token for Zeus [ZEUS_TOKEN]")

    query_str = asgi_request.url.query
    method = asgi_request.method.lower()
    headers = dict(asgi_request.headers)
    headers["X-Forwarded-For"] = asgi_request.client.host if asgi_request.client else ""
    headers["X-Argus-Proxy"] = "1"
    headers["Authorization"] = f"Bearer {zeus_token}"

    session = requests.Session()
    proxy_request = requests.Request(
        method=method, url=f"{zeus_schema}://{zeus_host}/{endpoint}?{query_str}",
        headers=headers, data=body)
    prepared = proxy_request.prepare()

    response = await asyncio.to_thread(session.send, prepared)

    return Response(response.content, status_code=response.status_code,
                    headers=dict(response.headers))
