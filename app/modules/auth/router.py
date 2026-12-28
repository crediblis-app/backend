from fastapi import APIRouter, BackgroundTasks, Depends, status
from fastapi.responses import JSONResponse

from app.core.deps import CurrentUser, DbSession, Mailer, SessionFactory
from app.core.responses import ApiResponse, success_response
from app.modules.auth import account, service
from app.modules.auth.schemas import (
    AuthResult,
    ChangePasswordRequest,
    CodeRequest,
    EmailRequest,
    LoginRequest,
    NewPasswordRequest,
    RefreshRequest,
    TokenPair,
)
from app.modules.outbox import service as outbox
from app.modules.security import rate_limit
from app.modules.users.schemas import UserCreate, UserRead

router = APIRouter(prefix="/auth", tags=["Auth"])

FORGOT_MESSAGE = "If an account exists for that email, we've sent a link to reset the password."


@router.post(
    "/register",
    response_model=ApiResponse[AuthResult],
    status_code=status.HTTP_201_CREATED,
    summary="Register a patient account; a verification code is emailed",
    dependencies=[Depends(rate_limit.per_ip(rate_limit.REGISTER))],
)
async def register(
    payload: UserCreate,
    db: DbSession,
    tasks: BackgroundTasks,
    sessions: SessionFactory,
    mailer: Mailer,
) -> JSONResponse:
    result, emails = await account.register(db, payload)
    outbox.deliver_soon(tasks, sessions, mailer, emails)
    return success_response(
        result,
        "Account created. Enter the code we've emailed you to verify your address.",
        status.HTTP_201_CREATED,
    )


@router.post(
    "/login",
    response_model=ApiResponse[AuthResult],
    dependencies=[Depends(rate_limit.per_ip(rate_limit.LOGIN))],
)
async def login(payload: LoginRequest, db: DbSession) -> JSONResponse:
    result = await service.login(db, payload.email, payload.password)
    return success_response(result, "Login successful")


@router.post(
    "/refresh",
    response_model=ApiResponse[TokenPair],
    dependencies=[Depends(rate_limit.per_ip(rate_limit.REFRESH))],
)
async def refresh(payload: RefreshRequest, db: DbSession) -> JSONResponse:
    tokens = await service.refresh(db, payload.refresh_token)
    return success_response(tokens, "Token refreshed")


@router.post("/logout", response_model=ApiResponse[None])
async def logout(user: CurrentUser, db: DbSession) -> JSONResponse:
    await service.logout(db, user)
    return success_response(message="Logged out from all devices")


# --------------------------------------------------------------------------- email verification


@router.post(
    "/verify-email",
    response_model=ApiResponse[UserRead],
    summary="Verify your email address with the 6-digit code that was emailed (signed in)",
    dependencies=[Depends(rate_limit.per_user(rate_limit.VERIFY_CODE))],
)
async def verify_email(payload: CodeRequest, user: CurrentUser, db: DbSession) -> JSONResponse:
    verified = await account.verify_email(db, user, payload.code)
    return success_response(UserRead.model_validate(verified), "Email address verified")


@router.post(
    "/verify-email/resend",
    response_model=ApiResponse[None],
    summary="Email a new verification code; the previous one stops working (signed in)",
)
async def resend_verification(
    user: CurrentUser,
    db: DbSession,
    tasks: BackgroundTasks,
    sessions: SessionFactory,
    mailer: Mailer,
) -> JSONResponse:
    emails = await account.resend_verification(db, user)
    outbox.deliver_soon(tasks, sessions, mailer, emails)
    return success_response(message="A new verification code has been sent to your email")


# --------------------------------------------------------------------------- passwords


@router.post(
    "/forgot-password",
    response_model=ApiResponse[None],
    summary="Email a password reset link (same answer whether or not the account exists)",
    dependencies=[Depends(rate_limit.per_ip(rate_limit.FORGOT_PASSWORD))],
)
async def forgot_password(
    payload: EmailRequest,
    db: DbSession,
    tasks: BackgroundTasks,
    sessions: SessionFactory,
    mailer: Mailer,
) -> JSONResponse:
    emails = await account.forgot_password(db, payload.email)
    outbox.deliver_soon(tasks, sessions, mailer, emails)
    return success_response(message=FORGOT_MESSAGE)


@router.post(
    "/reset-password",
    response_model=ApiResponse[None],
    summary="Set a new password with the token from the emailed link; signs out everywhere",
    dependencies=[Depends(rate_limit.per_ip(rate_limit.TOKEN_REDEEM))],
)
async def reset_password(
    payload: NewPasswordRequest,
    db: DbSession,
    tasks: BackgroundTasks,
    sessions: SessionFactory,
    mailer: Mailer,
) -> JSONResponse:
    _, emails = await account.reset_password(db, payload.token, payload.password)
    outbox.deliver_soon(tasks, sessions, mailer, emails)
    return success_response(message="Password updated. Please sign in with your new password.")


@router.post(
    "/change-password",
    response_model=ApiResponse[TokenPair],
    summary="Change your password (signed in); other devices are signed out",
    dependencies=[Depends(rate_limit.per_user(rate_limit.CHANGE_PASSWORD))],
)
async def change_password(
    payload: ChangePasswordRequest,
    user: CurrentUser,
    db: DbSession,
    tasks: BackgroundTasks,
    sessions: SessionFactory,
    mailer: Mailer,
) -> JSONResponse:
    tokens, emails = await account.change_password(
        db, user, payload.current_password, payload.new_password
    )
    outbox.deliver_soon(tasks, sessions, mailer, emails)
    return success_response(tokens, "Password changed")


@router.post(
    "/accept-invite",
    response_model=ApiResponse[AuthResult],
    summary="Staff: set your password from the invite link and sign in",
    dependencies=[Depends(rate_limit.per_ip(rate_limit.TOKEN_REDEEM))],
)
async def accept_invite(payload: NewPasswordRequest, db: DbSession) -> JSONResponse:
    result = await account.accept_invite(db, payload.token, payload.password)
    return success_response(result, "Welcome to Crediblis")
