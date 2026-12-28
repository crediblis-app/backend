import uuid

from fastapi import APIRouter, BackgroundTasks, Depends, status
from fastapi.responses import JSONResponse

from app.core.deps import CurrentUser, DbSession, DirectorUser, Mailer, SessionFactory
from app.core.responses import ApiResponse, success_response
from app.modules.auth import account
from app.modules.auth.schemas import ChangeEmailRequest, CodeRequest
from app.modules.outbox import service as outbox
from app.modules.security import rate_limit
from app.modules.users import service
from app.modules.users.models import UserRole
from app.modules.users.schemas import (
    AdminCreate,
    AdminRead,
    AdminStatusUpdate,
    UserCreate,
    UserRead,
    UserUpdate,
)

router = APIRouter(prefix="/users", tags=["Users"])


@router.get("/me", response_model=ApiResponse[UserRead])
async def get_me(user: CurrentUser) -> JSONResponse:
    return success_response(UserRead.model_validate(user), "Profile retrieved")


@router.patch("/me", response_model=ApiResponse[UserRead])
async def update_me(payload: UserUpdate, user: CurrentUser, db: DbSession) -> JSONResponse:
    updated = await service.update_user(db, user, payload)
    return success_response(UserRead.model_validate(updated), "Profile updated")


@router.post(
    "/admins",
    response_model=ApiResponse[AdminRead],
    status_code=status.HTTP_201_CREATED,
    summary="Create an admin; without a password, an invite link is emailed (director)",
)
async def create_admin(
    payload: AdminCreate,
    director: DirectorUser,
    db: DbSession,
    tasks: BackgroundTasks,
    sessions: SessionFactory,
    mailer: Mailer,
) -> JSONResponse:
    if payload.password is None:
        admin, emails = await account.invite_staff(db, director, payload, UserRole.ADMIN)
        message = "Admin created. An invite link has been emailed to them."
    else:
        details = UserCreate.model_validate(payload.model_dump())
        admin = await service.create_user(
            db, details, UserRole.ADMIN, actor_id=director.id, commit=False
        )
        emails = [await account.queue_verification(db, admin)]
        await db.commit()
        await db.refresh(admin)
        message = "Admin created. A verification email has been sent to them."
    outbox.deliver_soon(tasks, sessions, mailer, emails)
    return success_response(AdminRead.model_validate(admin), message, status.HTTP_201_CREATED)


@router.post(
    "/admins/{admin_id}/resend-invite",
    response_model=ApiResponse[None],
    summary="Email the invite link again (director)",
)
async def resend_invite(
    admin_id: uuid.UUID,
    director: DirectorUser,
    db: DbSession,
    tasks: BackgroundTasks,
    sessions: SessionFactory,
    mailer: Mailer,
) -> JSONResponse:
    admin = await service.get_admin(db, admin_id)
    emails = await account.resend_invite(db, director, admin)
    outbox.deliver_soon(tasks, sessions, mailer, emails)
    return success_response(message="Invite sent")


@router.post(
    "/me/email",
    response_model=ApiResponse[UserRead],
    summary="Change your email: a confirmation code goes to the new address",
)
async def change_email(
    payload: ChangeEmailRequest,
    user: CurrentUser,
    db: DbSession,
    tasks: BackgroundTasks,
    sessions: SessionFactory,
    mailer: Mailer,
) -> JSONResponse:
    emails = await account.request_email_change(db, user, payload.new_email, payload.password)
    outbox.deliver_soon(tasks, sessions, mailer, emails)
    return success_response(
        UserRead.model_validate(user),
        "We've emailed a code to your new address. Enter it to confirm the change.",
    )


@router.post(
    "/me/email/confirm",
    response_model=ApiResponse[UserRead],
    summary="Confirm your new email address with the 6-digit code sent to it",
    dependencies=[Depends(rate_limit.per_user(rate_limit.VERIFY_CODE))],
)
async def confirm_email_change(
    payload: CodeRequest,
    user: CurrentUser,
    db: DbSession,
    tasks: BackgroundTasks,
    sessions: SessionFactory,
    mailer: Mailer,
) -> JSONResponse:
    updated, emails = await account.confirm_email_change(db, user, payload.code)
    outbox.deliver_soon(tasks, sessions, mailer, emails)
    return success_response(UserRead.model_validate(updated), "Email address updated")


@router.get("/admins", response_model=ApiResponse[list[AdminRead]])
async def list_admins(_: DirectorUser, db: DbSession) -> JSONResponse:
    admins = await service.list_by_role(db, UserRole.ADMIN)
    return success_response([AdminRead.model_validate(a) for a in admins], "Admins retrieved")


@router.get("/admins/{admin_id}", response_model=ApiResponse[AdminRead])
async def get_admin(admin_id: uuid.UUID, _: DirectorUser, db: DbSession) -> JSONResponse:
    admin = await service.get_admin(db, admin_id)
    return success_response(AdminRead.model_validate(admin), "Admin retrieved")


@router.patch("/admins/{admin_id}/status", response_model=ApiResponse[AdminRead])
async def update_admin_status(
    admin_id: uuid.UUID, payload: AdminStatusUpdate, director: DirectorUser, db: DbSession
) -> JSONResponse:
    admin = await service.get_admin(db, admin_id)
    admin = await service.set_active(db, admin, is_active=payload.is_active, actor_id=director.id)
    message = "Admin activated" if admin.is_active else "Admin deactivated"
    return success_response(AdminRead.model_validate(admin), message)
