"""Shared FastAPI dependencies: database session, current user and role guards."""

from collections.abc import Awaitable, Callable
from typing import Annotated

from fastapi import Depends
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.exceptions import ForbiddenError, UnauthorizedError
from app.core.security import TokenType, decode_token
from app.modules.users.models import User, UserRole

DbSession = Annotated[AsyncSession, Depends(get_db)]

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
    return user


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
