from datetime import UTC, datetime

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.exceptions import UnauthorizedError
from app.core.security import (
    DUMMY_PASSWORD_HASH,
    TokenType,
    create_token,
    decode_token,
    verify_password,
)
from app.modules.auth.schemas import AuthResult, TokenPair
from app.modules.users import service as users_service
from app.modules.users.models import User, UserRole
from app.modules.users.schemas import UserCreate, UserRead

INVALID_CREDENTIALS = "Invalid email or password"


def issue_tokens(user: User) -> TokenPair:
    return TokenPair(
        access_token=create_token(user.id, TokenType.ACCESS, user.token_version),
        refresh_token=create_token(user.id, TokenType.REFRESH, user.token_version),
        expires_in=settings.access_token_expire_minutes * 60,
    )


def _auth_result(user: User) -> AuthResult:
    return AuthResult(user=UserRead.model_validate(user), tokens=issue_tokens(user))


async def register_patient(db: AsyncSession, data: UserCreate) -> AuthResult:
    user = await users_service.create_user(db, data, UserRole.PATIENT)
    return _auth_result(user)


async def login(db: AsyncSession, email: str, password: str) -> AuthResult:
    user = await users_service.get_by_email(db, email)
    if user is None:
        verify_password(password, DUMMY_PASSWORD_HASH)  # equalise timing
        raise UnauthorizedError(INVALID_CREDENTIALS)
    if not verify_password(password, user.password_hash):
        raise UnauthorizedError(INVALID_CREDENTIALS)
    if not user.is_active:
        raise UnauthorizedError("This account has been deactivated")

    user.last_login_at = datetime.now(UTC)
    await db.commit()
    await db.refresh(user)
    return _auth_result(user)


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
