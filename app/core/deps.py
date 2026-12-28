"""Shared FastAPI dependencies: database session, current user and role guards."""

from collections.abc import Awaitable, Callable
from datetime import UTC, datetime, timedelta
from typing import Annotated

from fastapi import Depends
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import settings
from app.core.database import get_db, get_session_factory
from app.core.email import EmailSender, get_email_sender
from app.core.exceptions import ForbiddenError, UnauthorizedError
from app.core.security import TokenType, decode_token
from app.modules.users.models import User, UserRole

DbSession = Annotated[AsyncSession, Depends(get_db)]
# For background tasks that run after the response (e.g. sending account emails).
SessionFactory = Annotated[async_sessionmaker[AsyncSession], Depends(get_session_factory)]
Mailer = Annotated[EmailSender, Depends(get_email_sender)]

_bearer = HTTPBearer(auto_error=False)


async def get_current_user(
    db: DbSession,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
) -> User:
    if credentials is None:
        raise UnauthorizedError("Authentication credentials were not provided")
    payload = decode_token(credentials.credentials, TokenType.ACCESS)
    user = await db.get(User, payload.sub)
    if user is None or not user.is_active or user.token_version != payload.ver:
        raise UnauthorizedError("Invalid or revoked token")
    await _touch_last_seen(db, user)
    return user


async def _touch_last_seen(db: AsyncSession, user: User) -> None:
    """Record activity, at most once per `LAST_SEEN_INTERVAL_SECONDS`."""
    now = datetime.now(UTC)
    seen = user.last_seen_at
    if seen is not None:
        seen = seen if seen.tzinfo else seen.replace(tzinfo=UTC)  # SQLite returns naive
        if now - seen < timedelta(seconds=settings.last_seen_interval_seconds):
            return
    await db.execute(
        update(User)
        .where(User.id == user.id)
        .values(last_seen_at=now, updated_at=User.updated_at)
        .execution_options(synchronize_session=False)
    )
    await db.commit()
    user.last_seen_at = now


CurrentUser = Annotated[User, Depends(get_current_user)]


def require_roles(*roles: UserRole) -> Callable[[User], Awaitable[User]]:
    """Dependency factory: `Depends(require_roles(UserRole.DIRECTOR))`."""

    async def guard(user: CurrentUser) -> User:
        if user.role not in roles:
            raise ForbiddenError()
        return user

    return guard


DirectorUser = Annotated[User, Depends(require_roles(UserRole.DIRECTOR))]
AdminUser = Annotated[User, Depends(require_roles(UserRole.ADMIN))]
# Director or admin: the platform's own staff.
StaffUser = Annotated[User, Depends(require_roles(UserRole.DIRECTOR, UserRole.ADMIN))]
