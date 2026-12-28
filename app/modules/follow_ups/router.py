import uuid
from typing import Annotated

from fastapi import APIRouter, Query, status
from fastapi.responses import JSONResponse

from app.core.deps import DbSession, StaffUser
from app.core.pagination import Page
from app.core.responses import ApiResponse, success_response
from app.modules.bookings import service as bookings_service
from app.modules.follow_ups import service
from app.modules.follow_ups.schemas import (
    FollowUpCancel,
    FollowUpComplete,
    FollowUpCreate,
    FollowUpQuery,
    FollowUpRead,
    FollowUpUpdate,
)

router = APIRouter(tags=["Follow-ups"])


@router.post(
    "/manage/bookings/{booking_id}/follow-ups",
    response_model=ApiResponse[FollowUpRead],
    status_code=status.HTTP_201_CREATED,
    summary="Schedule a follow-up for a completed booking (director/admin)",
)
async def create_follow_up(
    booking_id: uuid.UUID, payload: FollowUpCreate, staff: StaffUser, db: DbSession
) -> JSONResponse:
    booking = await bookings_service.get_for_staff(db, staff, booking_id)
    follow_up = await service.create(db, staff, booking, payload)
    return success_response(
        FollowUpRead.model_validate(follow_up), "Follow-up scheduled", status.HTTP_201_CREATED
    )


@router.get(
    "/manage/follow-ups",
    response_model=ApiResponse[Page[FollowUpRead]],
    summary="Follow-ups in the states you can access, soonest first (director/admin)",
)
async def list_follow_ups(
    params: Annotated[FollowUpQuery, Query()], staff: StaffUser, db: DbSession
) -> JSONResponse:
    items, total = await service.list_for_staff(db, staff, params)
    page = Page.build([FollowUpRead.model_validate(f) for f in items], total, params)
    return success_response(page, "Follow-ups retrieved")


@router.get(
    "/manage/follow-ups/{follow_up_id}",
    response_model=ApiResponse[FollowUpRead],
    summary="One follow-up (director/admin)",
)
async def get_follow_up(follow_up_id: uuid.UUID, staff: StaffUser, db: DbSession) -> JSONResponse:
    follow_up = await service.get_for_staff(db, staff, follow_up_id)
    return success_response(FollowUpRead.model_validate(follow_up), "Follow-up retrieved")


@router.patch(
    "/manage/follow-ups/{follow_up_id}",
    response_model=ApiResponse[FollowUpRead],
    summary="Reschedule or reword a pending follow-up (director/admin)",
)
async def update_follow_up(
    follow_up_id: uuid.UUID, payload: FollowUpUpdate, staff: StaffUser, db: DbSession
) -> JSONResponse:
    follow_up = await service.get_for_staff(db, staff, follow_up_id)
    follow_up = await service.update(db, staff, follow_up, payload)
    return success_response(FollowUpRead.model_validate(follow_up), "Follow-up updated")


@router.post(
    "/manage/follow-ups/{follow_up_id}/complete",
    response_model=ApiResponse[FollowUpRead],
    summary="Record the outcome of a follow-up (director/admin)",
)
async def complete_follow_up(
    follow_up_id: uuid.UUID, payload: FollowUpComplete, staff: StaffUser, db: DbSession
) -> JSONResponse:
    follow_up = await service.get_for_staff(db, staff, follow_up_id)
    follow_up = await service.complete(db, staff, follow_up, payload.outcome)
    return success_response(FollowUpRead.model_validate(follow_up), "Follow-up completed")


@router.post(
    "/manage/follow-ups/{follow_up_id}/cancel",
    response_model=ApiResponse[FollowUpRead],
    summary="Cancel a pending follow-up (director/admin)",
)
async def cancel_follow_up(
    follow_up_id: uuid.UUID, payload: FollowUpCancel, staff: StaffUser, db: DbSession
) -> JSONResponse:
    follow_up = await service.get_for_staff(db, staff, follow_up_id)
    follow_up = await service.cancel(db, staff, follow_up, payload.reason)
    return success_response(FollowUpRead.model_validate(follow_up), "Follow-up cancelled")
