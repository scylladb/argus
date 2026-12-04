from uuid import UUID

from fastapi import APIRouter, Body, Depends, Request
from pydantic import BaseModel
from starlette.responses import HTMLResponse

from argus.backend.controller import replay_api, ssh_api
from argus.backend.models.pytest import PytestSubmitData
from argus.backend.models.web import User
from argus.backend.plugins.loader import AVAILABLE_PLUGINS
from argus.backend.service.client_service import ClientService
from argus.backend.service.email_service import EmailService
from argus.backend.service.run_cost_service import CostItemsRequest, EstimatedCostRequest, RunCostService
from argus.backend.service.testrun import TestRunService
from argus.backend.service.user import api_current_user
from argus.backend.util.encoders import APIResponse

router = APIRouter(prefix="/client")
router.include_router(ssh_api.router)
router.include_router(replay_api.router)
for plugin in AVAILABLE_PLUGINS.values():
    if plugin.controller is not None:
        router.include_router(plugin.controller)


class SetStatusRequest(BaseModel):
    new_status: str


class ProductVersionRequest(BaseModel):
    product_version: str


class LogsSubmitRequest(BaseModel):
    logs: list[dict]


class ConfigSubmitRequest(BaseModel):
    name: str
    content: str


@router.get("/testrun/{run_id}/info", name="api.client_api.get_run_info")
async def get_run_info(run_id: UUID, user: User = Depends(api_current_user)):
    result = await ClientService().get_run_info(run_id=run_id)
    return APIResponse({
        "status": "ok",
        "response": result
    })


@router.post("/testrun/{run_type}/submit", name="api.client_api.submit_run")
async def submit_run(run_type: str, payload: dict = Body(...), user: User = Depends(api_current_user)):
    result = await ClientService().submit_run(run_type=run_type, request_data=payload)
    return APIResponse({
        "status": "ok",
        "response": result
    })


@router.get("/testrun/{run_type}/{run_id}/get", name="api.client_api.get_run")
async def get_run(run_type: str, run_id: UUID, user: User = Depends(api_current_user)):
    result = await ClientService().get_run(run_type=run_type, run_id=run_id)
    return APIResponse({
        "status": "ok",
        "response": result
    })


@router.post("/testrun/{run_type}/{run_id}/heartbeat", name="api.client_api.run_heartbeat")
async def run_heartbeat(run_type: str, run_id: UUID, user: User = Depends(api_current_user)):
    result = await ClientService().heartbeat(run_type=run_type, run_id=run_id)
    return APIResponse({
        "status": "ok",
        "response": result
    })


@router.get("/testrun/{run_type}/{run_id}/get_status", name="api.client_api.run_get_status")
async def run_get_status(run_type: str, run_id: UUID, user: User = Depends(api_current_user)):
    result = await ClientService().get_run_status(run_type=run_type, run_id=run_id)
    return APIResponse({
        "status": "ok",
        "response": result
    })


@router.post("/testrun/{run_type}/{run_id}/set_status", name="api.client_api.run_set_status")
async def run_set_status(run_type: str, run_id: UUID, payload: SetStatusRequest,
                   user: User = Depends(api_current_user)):
    result = await ClientService().update_run_status(run_type=run_type, run_id=run_id,
                                                     new_status=payload.new_status)
    return APIResponse({
        "status": "ok",
        "response": result
    })


@router.post("/testrun/{run_type}/{run_id}/update_product_version",
             name="api.client_api.run_update_product_version")
async def run_update_product_version(run_type: str, run_id: UUID, payload: ProductVersionRequest,
                               user: User = Depends(api_current_user)):
    result = await ClientService().submit_product_version(
        run_type=run_type, run_id=run_id, version=payload.product_version)
    return APIResponse({
        "status": "ok",
        "response": result
    })


@router.post("/testrun/{run_type}/{run_id}/logs/submit", name="api.client_api.run_submit_logs")
async def run_submit_logs(run_type: str, run_id: UUID, payload: LogsSubmitRequest,
                    user: User = Depends(api_current_user)):
    result = await ClientService().submit_logs(run_type=run_type, run_id=run_id, logs=payload.logs)
    return APIResponse({
        "status": "ok",
        "response": result
    })


@router.post("/{run_id}/config/submit", name="api.client_api.submit_run_config")
async def submit_run_config(run_id: UUID, payload: ConfigSubmitRequest,
                      user: User = Depends(api_current_user)):
    result = await ClientService().submit_config(run_id, config_name=payload.name,
                                                 config_content=payload.content)
    return APIResponse({
        "status": "ok",
        "response": result
    })


@router.post("/testrun/{run_id}/cost/estimated", name="api.client_api.set_estimated_cost")
async def set_estimated_cost(run_id: UUID, payload: EstimatedCostRequest,
                       user: User = Depends(api_current_user)):
    result = await RunCostService().set_estimated_cost(run_id, payload.value, payload.unpriced)
    return APIResponse({
        "status": "ok",
        "response": result
    })


@router.post("/testrun/{run_id}/cost/items", name="api.client_api.submit_cost_items")
async def submit_cost_items(run_id: UUID, payload: CostItemsRequest,
                      user: User = Depends(api_current_user)):
    result = await RunCostService().submit_cost_items(run_id, payload.items)
    return APIResponse({
        "status": "ok",
        "response": result
    })


@router.get("/{run_id}/config/all", name="api.client_api.get_all_run_configs")
async def get_all_run_configs(run_id: UUID, user: User = Depends(api_current_user)):
    result = await ClientService().get_all_configs(run_id)
    return APIResponse({
        "status": "ok",
        "response": result
    })


@router.post("/testrun/{run_type}/{run_id}/finalize", name="api.client_api.run_finalize")
async def run_finalize(run_type: str, run_id: UUID, payload: dict | None = Body(None),
                 user: User = Depends(api_current_user)):
    result = await ClientService().finish_run(run_type=run_type, run_id=run_id, payload=payload)
    return APIResponse({
        "status": "ok",
        "response": result
    })


@router.post("/testrun/{run_type}/{run_id}/submit_results", name="api.client_api.submit_results")
async def submit_results(run_type: str, run_id: UUID, payload: dict = Body(...),
                   user: User = Depends(api_current_user)):
    return APIResponse(
        await ClientService().submit_results(run_type=run_type, run_id=run_id, results=payload))


@router.post("/testrun/pytest/result/submit", name="api.client_api.submit_pytest_result")
async def submit_pytest_result(payload: PytestSubmitData, user: User = Depends(api_current_user)):
    result = await ClientService().submit_pytest_result(request_data=payload)
    return APIResponse({
        "status": "ok",
        "response": result
    })


@router.get("/testrun/pytest/{test_name}/stats/{field_name}/{aggr_function}",
            name="api.client_api.get_pytest_test_field_stats")
async def get_pytest_test_field_stats(asgi_request: Request, test_name: str, field_name: str,
                                aggr_function: str, user: User = Depends(api_current_user)):
    """
        Method: GET
        Params:
            test_name: name of a pytest unit, for example "sample.py::TestSample::test_sampe"
            field_name: a field inside PytestResultTable that supports aggregation, e.g. duration
            aggr_function: Supported: avg, count, min, max - which function to use for the aggregate
    """
    result = await TestRunService().get_pytest_test_field_stats(
        test_name=test_name, field_name=field_name,
        aggr_function=aggr_function, query=dict(asgi_request.query_params))

    return APIResponse({
        "status": "ok",
        "response": result
    })


@router.post("/testrun/report/email", name="api.client_api.send_email_report")
async def send_email_report(payload: dict = Body(...), user: User = Depends(api_current_user)):
    result = await EmailService().send_report(request_data=payload)
    return APIResponse({
        "status": "ok",
        "response": result
    })


@router.post("/testrun/report", name="api.client_api.render_email_report")
async def render_email_report(payload: dict = Body(...), user: User = Depends(api_current_user)):
    result = await EmailService().display_report(request_data=payload)
    # the rendered report is returned as raw HTML, not the JSON envelope
    return HTMLResponse(result)
