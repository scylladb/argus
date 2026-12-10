import importlib
import logging
import pkgutil
from types import ModuleType
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query

from pydantic import BaseModel

from argus.backend.controller import views_widgets
from argus.backend.error_handlers import APIException
from argus.backend.models.web import User
from argus.backend.service.stats import ViewStatsCollector
from argus.backend.service.user import api_current_user
from argus.backend.service.views import UserViewService, ViewUpdateRequest
from argus.backend.util.common import NoneIfEmpty
from argus.backend.util.encoders import APIResponse

LOGGER = logging.getLogger(__name__)

router = APIRouter(prefix="/views")


def _widget_modules() -> list[ModuleType]:
    """Discover the view widget controllers: every module in views_widgets
    that exports a FastAPI ``router``."""
    modules = []
    for module_info in pkgutil.iter_modules(views_widgets.__path__):
        module = importlib.import_module(f"{views_widgets.__package__}.{module_info.name}")
        if getattr(module, "router", None) is not None:
            modules.append(module)
    return modules


# Included before this module's own routes: starlette matches in
# registration order, so /widgets/... must beat the /{view_id}/... rules
# below (Flask scored the static rule higher regardless of order).
for _module in _widget_modules():
    router.include_router(_module.router)


class ViewApiException(APIException):
    pass


class CreateViewRequest(BaseModel):
    name: str
    items: list[str]
    settings: str
    description: str | None = None
    displayName: str | None = None


class UpdateViewRequest(BaseModel):
    viewId: UUID
    updateData: ViewUpdateRequest


class ViewIdRequest(BaseModel):
    viewId: UUID


@router.get("/", name="api.view_api.index")
async def index(user: User = Depends(api_current_user)):
    return APIResponse({
        "status": "ok",
        "response": {
            "version": "v1",
        }
    })


@router.post("/create", name="api.view_api.create_view")
async def create_view(payload: CreateViewRequest, user: User = Depends(api_current_user)):
    service = UserViewService()
    view = await service.create_view(
        name=payload.name,
        items=payload.items,
        widget_settings=payload.settings,
        user=user,
        description=payload.description,
        display_name=payload.displayName
    )
    return APIResponse({
        "status": "ok",
        "response": view
    })


@router.get("/get", name="api.view_api.get_view")
async def get_view(view_id: UUID = Query(..., alias="viewId"), user: User = Depends(api_current_user)):
    service = UserViewService()
    view = await service.get_view(view_id)
    return APIResponse({
        "status": "ok",
        "response": view
    })


@router.get("/all", name="api.view_api.get_all_views")
async def get_all_views(user_id: Annotated[UUID | None, NoneIfEmpty, Query(alias="userId")] = None,
                  user: User = Depends(api_current_user)):
    view_user = await User.get(id=user_id) if user_id else None
    service = UserViewService()
    views = await service.get_all_views(view_user)
    return APIResponse({
        "status": "ok",
        "response": views
    })


@router.post("/update", name="api.view_api.update_view")
async def update_view(payload: UpdateViewRequest, user: User = Depends(api_current_user)):
    service = UserViewService()
    res = await service.update_view(view_id=payload.viewId, update_data=payload.updateData, user=user)
    return APIResponse({
        "status": "ok",
        "response": res
    })


@router.post("/delete", name="api.view_api.delete_view")
async def delete_view(payload: ViewIdRequest, user: User = Depends(api_current_user)):
    service = UserViewService()
    res = await service.delete_view(payload.viewId, user=user)
    return APIResponse({
        "status": "ok",
        "response": res
    })


@router.post("/archive", name="api.view_api.archive_view")
async def archive_view(payload: ViewIdRequest, user: User = Depends(api_current_user)):
    view = await UserViewService().set_archived(payload.viewId, archived=True, user=user)
    return APIResponse({
        "status": "ok",
        "response": view
    })


@router.post("/unarchive", name="api.view_api.unarchive_view")
async def unarchive_view(payload: ViewIdRequest, user: User = Depends(api_current_user)):
    view = await UserViewService().set_archived(payload.viewId, archived=False, user=user)
    return APIResponse({
        "status": "ok",
        "response": view
    })


@router.get("/search", name="api.view_api.search_tests")
async def search_tests(query: str | None = Query(None), user: User = Depends(api_current_user)):
    service = UserViewService()
    if query:
        hits, total = await service.test_lookup(query)
    else:
        hits, total = [], 0
    return APIResponse({
        "status": "ok",
        "response": {
            "hits": hits,
            "total": total
        }
    })


@router.get("/stats", name="api.view_api.view_stats")
async def view_stats(view_id: UUID = Query(..., alias="viewId"), limited: bool = Query(False),
               version: str | None = Query(None, alias="productVersion"),
               include_no_version: bool = Query(True, alias="includeNoVersion"),
               image_id: str | None = Query(None, alias="imageId"),
               force: bool = Query(False),
               widget_id: Annotated[int | None, NoneIfEmpty, Query(alias="widgetId")] = None,
               param_filter_off: list[str] = Query([], alias="paramFilterOff"),
               user: User = Depends(api_current_user)):
    collector = ViewStatsCollector(view_id=view_id, filter=version)
    stats = await collector.collect(limited=limited, force=force, include_no_version=include_no_version,
                                    widget_id=widget_id, image_id=image_id, param_filter_off=param_filter_off)

    return APIResponse({
        "status": "ok",
        "response": stats
    })


@router.get("/{view_id}/versions", name="api.view_api.view_versions")
async def view_versions(view_id: UUID, user: User = Depends(api_current_user)):
    service = UserViewService()
    res = await service.get_versions_for_view(view_id)
    return APIResponse({
        "status": "ok",
        "response": res
    })


@router.get("/{view_id}/images", name="api.view_api.view_images")
async def view_images(view_id: UUID, user: User = Depends(api_current_user)):
    service = UserViewService()
    res = await service.get_images_for_view(view_id)
    return APIResponse({
        "status": "ok",
        "response": res
    })


@router.get("/{view_id}/resolve", name="api.view_api.view_resolve")
async def view_resolve(view_id: UUID, user: User = Depends(api_current_user)):
    service = UserViewService()
    res = await service.resolve_view_for_edit(view_id)
    return APIResponse({
        "status": "ok",
        "response": res
    })


@router.get("/{view_id}/resolve/tests", name="api.view_api.view_resolve_tests")
async def view_resolve_tests(view_id: UUID, user: User = Depends(api_current_user)):
    service = UserViewService()
    res = await service.resolve_view_tests(view_id)
    return APIResponse({
        "status": "ok",
        "response": res
    })


@router.get("/{view_id}/pytest/results", name="api.view_api.view_get_pytest_results")
async def view_get_pytest_results(view_id: UUID, user: User = Depends(api_current_user)):
    service = UserViewService()
    res = await service.get_pytest_view_results(view_id)
    return APIResponse({
        "status": "ok",
        "response": res
    })
