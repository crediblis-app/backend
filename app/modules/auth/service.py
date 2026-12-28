from datetime import UTC, datetime, timedelta

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.clock import as_utc
from app.core.config import settings
from app.core.exceptions import TooManyRequestsError, UnauthorizedError
from app.core.security import (
    DUMMY_PASSWORD_HASH,
    TokenType,
    create_token,
    decode_token,
    verify_password,
)
from app.modules.audit import service as audit
from app.modules.audit.models import AuditAction
from app.modules.auth.schemas import AuthResult, TokenPair
from app.modules.users import service as users_service
from app.modules.users.models import User
from app.modules.users.schemas import UserRead

INVALID_CREDENTIALS = "Invalid email or password"


def issue_tokens(user: User) -> TokenPair:
    return TokenPair(
        access_token=create_token(user.id, TokenType.ACCESS, user.token_version),
        refresh_token=create_token(user.id, TokenType.REFRESH, user.token_version),
        expires_in=settings.access_token_expire_minutes * 60,
    )


def auth_result(user: User) -> AuthResult:
    return AuthResult(user=UserRead.model_validate(user), tokens=issue_tokens(user))


async def login(db: AsyncSession, email: str, password: str) -> AuthResult:
    user = await users_service.get_by_email(db, email)
    if user is None:
        verify_password(password, DUMMY_PASSWORD_HASH)  # equalise timing
        raise UnauthorizedError(INVALID_CREDENTIALS)

    now = datetime.now(UTC)
    if user.locked_until is not None and as_utc(user.locked_until) > now:
        # Don't even check the password while locked: that's what stops guessing.
        raise TooManyRequestsError(
            "Too many failed sign-in attempts. Try again later or reset your password.",
            retry_after=int((as_utc(user.locked_until) - now).total_seconds()) + 1,
        )
    if not verify_password(password, user.password_hash):
        user.failed_login_count += 1
        if user.failed_login_count >= settings.login_max_failures:
            user.locked_until = now + timedelta(minutes=settings.login_lockout_minutes)
            user.failed_login_count = 0
            audit.record(
                db, actor_id=None, action=AuditAction.USER_LOCKED_OUT,
                entity_type="user", entity_id=user.id,
                details={"minutes": settings.login_lockout_minutes},
            )  # fmt: skip
        await db.commit()
        raise UnauthorizedError(INVALID_CREDENTIALS)
    if not user.is_active:
        raise UnauthorizedError("This account has been deactivated")

    user.failed_login_count = 0
    user.locked_until = None
    user.last_login_at = now
    await db.commit()
    await db.refresh(user)
    return auth_result(user)


async def refresh(db: AsyncSession, refresh_token: str) -> TokenPair:
    payload = decode_token(refresh_token, TokenType.REFRESH)
    user = await db.get(User, payload.sub)
    if user is None or not user.is_active or user.token_version != payload.ver:
        raise UnauthorizedError("Invalid or revoked token")
    return issue_tokens(user)


async def logout(db: AsyncSession, user: User) -> None:
    """Revoke every token issued to this user (all devices)."""
    user.token_version += 1
    await db.commit()
