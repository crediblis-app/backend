import uuid
from typing import Annotated

from fastapi import APIRouter, Query, status
from fastapi.responses import JSONResponse
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.deps import AdminUser, DbSession, DirectorUser
from app.core.pagination import Page
from app.core.responses import ApiResponse, success_response
from app.modules.access import service
from app.modules.access.models import AdminStateAccess
from app.modules.access.schemas import (
    AccessSummary,
    ClinicalAccessUpdate,
    StateAccessApprove,
    StateAccessGrant,
    StateAccessGrantResult,
    StateAccessQuery,
    StateAccessRead,
    StateAccessReason,
    StateAccessRequestCreate,
)
from app.modules.locations.schemas import StateRead
from app.modules.users import service as users_service
from app.modules.users.models import User
from app.modules.users.schemas import AdminRead

router = APIRouter(prefix="/access", tags=["Access control"])


def _read(access: AdminStateAccess) -> StateAccessRead:
    return StateAccessRead.model_validate(access)


async def _summary(db: AsyncSession, admin: User) -> AccessSummary:
    return AccessSummary(
        admin=AdminRead.model_validate(admin),
        approved_states=[
            StateRead.model_validate(s) for s in await service.approved_states(db, admin.id)
        ],
        pending_requests=[_read(a) for a in await service.pending_requests(db, admin.id)],
    )


# --------------------------------------------------------------------------- admin


@router.get("/me", response_model=ApiResponse[AccessSummary], summary="My access (admin)")
async def my_access(admin: AdminUser, db: DbSession) -> JSONResponse:
    return success_response(await _summary(db, admin), "Access retrieved")


@router.post(
    "/state-requests",
    response_model=ApiResponse[StateAccessRead],
    status_code=status.HTTP_201_CREATED,
    summary="Request access to a state (admin)",
)
async def request_state_access(
    payload: StateAccessRequestCreate, admin: AdminUser, db: DbSession
) -> JSONResponse:
    access = await service.request_access(db, admin, payload)
    return success_response(_read(access), "Request submitted", status.HTTP_201_CREATED)


# --------------------------------------------------------------------------- director


@router.get(
    "/state-requests",
    response_model=ApiResponse[Page[StateAccessRead]],
    summary="List state access requests and grants (director)",
)
async def list_state_requests(
    params: Annotated[StateAccessQuery, Query()], _: DirectorUser, db: DbSession
) -> JSONResponse:
    items, total = await service.list_access(db, params)
    return success_response(
        Page.build([_read(a) for a in items], total, params), "Requests retrieved"
    )


@router.post(
    "/state-requests/{access_id}/approve",
    response_model=ApiResponse[StateAccessRead],
    summary="Approve a pending request (director)",
)
async def approve_state_request(
    access_id: uuid.UUID,
    director: DirectorUser,
    db: DbSession,
    payload: StateAccessApprove | None = None,
) -> JSONResponse:
    note = payload.note if payload else None
    access = await service.approve(db, director, access_id, note)
    return success_response(_read(access), "Request approved")


@router.post(
    "/state-requests/{access_id}/reject",
    response_model=ApiResponse[StateAccessRead],
    summary="Reject a pending request (director)",
)
async def reject_state_request(
    access_id: uuid.UUID, payload: StateAccessReason, director: DirectorUser, db: DbSession
) -> JSONResponse:
    access = await service.reject(db, director, access_id, payload.reason)
    return success_response(_read(access), "Request rejected")


@router.post(
    "/state-requests/{access_id}/revoke",
    response_model=ApiResponse[StateAccessRead],
    summary="Revoke approved access (director)",
)
async def revoke_state_access(
    access_id: uuid.UUID, payload: StateAccessReason, director: DirectorUser, db: DbSession
) -> JSONResponse:
    access = await service.revoke(db, director, access_id, payload.reason)
    return success_response(_read(access), "Access revoked")


@router.get(
    "/admins/{admin_id}",
    response_model=ApiResponse[AccessSummary],
    summary="An admin's access (director)",
)
async def admin_access(admin_id: uuid.UUID, _: DirectorUser, db: DbSession) -> JSONResponse:
    admin = await users_service.get_admin(db, admin_id)
    return success_response(await _summary(db, admin), "Access retrieved")


@router.post(
    "/admins/{admin_id}/states",
    response_model=ApiResponse[StateAccessGrantResult],
    status_code=status.HTTP_201_CREATED,
    summary="Grant an admin access to one or more states directly (director)",
    responses={200: {"description": "The admin already had access to every state given"}},
)
async def grant_state_access(
    admin_id: uuid.UUID, payload: StateAccessGrant, director: DirectorUser, db: DbSession
) -> JSONResponse:
    admin = await users_service.get_admin(db, admin_id)
    granted, already_granted = await service.grant(db, director, admin, payload)
    result = StateAccessGrantResult(
        granted=[_read(a) for a in granted],
        already_granted=[StateRead.model_validate(s) for s in already_granted],
    )
    if not granted:
        return success_response(result, "Admin already has access to all these states")
    noun = "state" if len(granted) == 1 else "states"
    return success_response(
        result, f"Access granted to {len(granted)} {noun}", status.HTTP_201_CREATED
    )


@router.put(
    "/admins/{admin_id}/clinical-access",
    response_model=ApiResponse[AdminRead],
    summary="Grant or revoke clinical-records access (director)",
)
async def update_clinical_access(
    admin_id: uuid.UUID, payload: ClinicalAccessUpdate, director: DirectorUser, db: DbSession
) -> JSONResponse:
    admin = await users_service.get_admin(db, admin_id)
    admin = await service.set_clinical_access(db, director, admin, payload.enabled)
    message = "Clinical access granted" if payload.enabled else "Clinical access revoked"
    return success_response(AdminRead.model_validate(admin), message)
