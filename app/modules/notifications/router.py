import uuid
from typing import Annotated

from fastapi import APIRouter, Query
from fastapi.responses import JSONResponse

from app.core.deps import CurrentUser, DbSession
from app.core.pagination import Page
from app.core.responses import ApiResponse, success_response
from app.modules.notifications import service
from app.modules.notifications.schemas import (
    MarkedRead,
    NotificationQuery,
    NotificationRead,
    UnreadCount,
)

router = APIRouter(prefix="/notifications", tags=["Notifications"])


@router.get(
    "",
    response_model=ApiResponse[Page[NotificationRead]],
    summary="My notifications, newest first (any signed-in user)",
)
async def list_notifications(
    params: Annotated[NotificationQuery, Query()], user: CurrentUser, db: DbSession
) -> JSONResponse:
    items, total = await service.list_mine(db, user, params)
    page = Page.build([NotificationRead.model_validate(n) for n in items], total, params)
    return success_response(page, "Notifications retrieved")


@router.get(
    "/unread-count",
    response_model=ApiResponse[UnreadCount],
    summary="Number of unread notifications, for the bell badge (poll every 30-60s)",
)
async def unread_count(user: CurrentUser, db: DbSession) -> JSONResponse:
    count = await service.unread_count(db, user)
    return success_response(UnreadCount(count=count), "Unread count retrieved")


@router.post(
    "/read-all",
    response_model=ApiResponse[MarkedRead],
    summary="Mark all my notifications as read",
)
async def mark_all_read(user: CurrentUser, db: DbSession) -> JSONResponse:
    updated = await service.mark_all_read(db, user)
    return success_response(MarkedRead(updated=updated), "Notifications marked as read")


@router.post(
    "/{notification_id}/read",
    response_model=ApiResponse[NotificationRead],
    summary="Mark one notification as read",
)
async def mark_read(notification_id: uuid.UUID, user: CurrentUser, db: DbSession) -> JSONResponse:
    notification = await service.mark_read(db, user, notification_id)
    return success_response(NotificationRead.model_validate(notification), "Notification read")
