from uuid import UUID

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel

from argus.backend.models.web import User
from argus.backend.service.monitored_jobs import MonitoredJobsService
from argus.backend.service.user import api_current_user
from argus.backend.util.encoders import APIResponse

router = APIRouter(prefix="/jobs")


class JobsSummaryRequest(BaseModel):
    build_ids: list[str]
    runs: int = 5


class MonitorStateRequest(BaseModel):
    monitored: bool


@router.get("/monitored", name="api.jobs_api.monitored_jobs")
async def monitored_jobs(request: Request, user: User = Depends(api_current_user)):
    items = await MonitoredJobsService(str(request.base_url)).monitored_items()
    return APIResponse({"status": "ok", "response": {"items": items}})


@router.get("/queue", name="api.jobs_api.investigation_queue")
async def investigation_queue(after: str | None = None, since: float | None = None, limit: int = 200,
                              user: User = Depends(api_current_user)):
    queue = await MonitoredJobsService().queue_items(after, since, limit)
    return APIResponse({"status": "ok", "response": queue})


@router.get("/by-build/{build_id:path}", name="api.jobs_api.job_by_build")
async def job_by_build(request: Request, build_id: str, user: User = Depends(api_current_user)):
    item = await MonitoredJobsService(str(request.base_url)).by_build(build_id)
    return APIResponse({"status": "ok", "response": item})


@router.post("/summary", name="api.jobs_api.jobs_summary")
async def jobs_summary(request: Request, payload: JobsSummaryRequest, user: User = Depends(api_current_user)):
    summary = await MonitoredJobsService(str(request.base_url)).summary(payload.build_ids, payload.runs)
    return APIResponse({"status": "ok", "response": summary})


@router.get("/monitor/{test_id}", name="api.jobs_api.monitor_state")
async def monitor_state(test_id: UUID, user: User = Depends(api_current_user)):
    state = await MonitoredJobsService().state(test_id)
    return APIResponse({"status": "ok", "response": state})


@router.post("/monitor/{test_id}", name="api.jobs_api.set_monitor_state")
async def set_monitor_state(test_id: UUID, payload: MonitorStateRequest, user: User = Depends(api_current_user)):
    state = await MonitoredJobsService().set_state(user, test_id, payload.monitored)
    return APIResponse({"status": "ok", "response": state})
