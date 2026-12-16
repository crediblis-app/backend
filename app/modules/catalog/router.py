import uuid
from typing import Annotated

from fastapi import APIRouter, Query, status
from fastapi.responses import JSONResponse

from app.core.deps import DbSession, DirectorUser, StaffUser
from app.core.pagination import Page
from app.core.responses import ApiResponse, success_response
from app.modules.catalog import service
from app.modules.catalog.schemas import ServiceCreate, ServiceQuery, ServiceRead, ServiceUpdate

router = APIRouter(tags=["Services"])


def _read(s: object) -> ServiceRead:
    return ServiceRead.model_validate(s)


# --------------------------------------------------------------------------- public


@router.get(
    "/services",
    response_model=ApiResponse[list[ServiceRead]],
    summary="List active services (public)",
)
async def list_active_services(db: DbSession) -> JSONResponse:
    services = await service.list_active(db)
    return success_response([_read(s) for s in services], "Services retrieved")


@router.get(
    "/services/{slug}", response_model=ApiResponse[ServiceRead], summary="A service (public)"
)
async def get_active_service(slug: str, db: DbSession) -> JSONResponse:
    return success_response(_read(await service.get_active_by_slug(db, slug)), "Service retrieved")


# --------------------------------------------------------------------------- staff


@router.get(
    "/manage/services",
    response_model=ApiResponse[Page[ServiceRead]],
    summary="List all services, including inactive (director/admin)",
)
async def list_services(
    params: Annotated[ServiceQuery, Query()], _: StaffUser, db: DbSession
) -> JSONResponse:
    items, total = await service.list_services(db, params)
    return success_response(
        Page.build([_read(s) for s in items], total, params), "Services retrieved"
    )


@router.get(
    "/manage/services/{service_id}",
    response_model=ApiResponse[ServiceRead],
    summary="A service by id (director/admin)",
)
async def get_service(service_id: uuid.UUID, _: StaffUser, db: DbSession) -> JSONResponse:
    return success_response(_read(await service.get_service(db, service_id)), "Service retrieved")


@router.post(
    "/manage/services",
    response_model=ApiResponse[ServiceRead],
    status_code=status.HTTP_201_CREATED,
    summary="Add a service (director)",
)
async def create_service(
    payload: ServiceCreate, director: DirectorUser, db: DbSession
) -> JSONResponse:
    created = await service.create_service(db, director, payload)
    return success_response(_read(created), "Service created", status.HTTP_201_CREATED)


@router.patch(
    "/manage/services/{service_id}",
    response_model=ApiResponse[ServiceRead],
    summary="Update or deactivate a service (director)",
)
async def update_service(
    service_id: uuid.UUID, payload: ServiceUpdate, director: DirectorUser, db: DbSession
) -> JSONResponse:
    existing = await service.get_service(db, service_id)
    updated = await service.update_service(db, director, existing, payload)
    return success_response(_read(updated), "Service updated")
