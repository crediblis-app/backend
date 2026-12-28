"""Rate limiting with fixed windows counted in the database.

Counting in Postgres (one upsert per limited request) keeps limits correct across several API
processes without running Redis. Only sensitive endpoints are limited, so the cost is small.
Each hit is committed straight away, so it counts even when the request then fails (e.g. a
wrong password); call it before making other changes in the session.
"""

import hashlib
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass

from fastapi import Request
from sqlalchemy import delete
from sqlalchemy.dialects import postgresql, sqlite
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import settings
from app.core.deps import CurrentUser, DbSession
from app.core.exceptions import TooManyRequestsError
from app.modules.security.models import RateLimitBucket


@dataclass(frozen=True)
class Limit:
    name: str
    limit: int
    window_seconds: int


# Per client IP unless noted. Generous enough for an office or clinic sharing one address.
LOGIN = Limit("login", 20, 60)
REFRESH = Limit("refresh", 60, 60)
REGISTER = Limit("register", 20, 3600)
FORGOT_PASSWORD = Limit("forgot_password", 10, 3600)
FORGOT_PASSWORD_EMAIL = Limit("forgot_password_email", 3, 3600)  # per email address
TOKEN_REDEEM = Limit("token_redeem", 30, 3600)  # reset / invite links
VERIFY_CODE = Limit("verify_code", 20, 3600)  # per user, across codes (each allows 5 tries)
RESEND_VERIFICATION = Limit("resend_verification", 5, 3600)  # per user
CHANGE_EMAIL = Limit("change_email", 5, 3600)  # per user
CHANGE_PASSWORD = Limit("change_password", 10, 3600)  # per user
ENQUIRY = Limit("enquiry", 10, 3600)


def client_ip(request: Request) -> str:
    """The caller's address. Reads X-Forwarded-For only behind `TRUSTED_PROXY_HOPS` proxies:
    the header is otherwise set by the client and can't be trusted."""
    hops = settings.trusted_proxy_hops
    forwarded = request.headers.get("x-forwarded-for")
    if hops and forwarded:
        parts = [part.strip() for part in forwarded.split(",") if part.strip()]
        if parts:
            return parts[-hops] if len(parts) >= hops else parts[0]
    return request.client.host if request.client else "unknown"


def _key(limit: Limit, subject: str) -> str:
    # Hash the subject: keys may contain emails, which don't belong in a counter table.
    digest = hashlib.sha256(subject.lower().encode()).hexdigest()[:32]
    return f"{limit.name}:{digest}"


async def hit(db: AsyncSession, limit: Limit, subject: str, *, raise_on_limit: bool = True) -> bool:
    """Count one request for `subject`. Returns False (or raises 429) once over the limit."""
    if not settings.rate_limit_enabled:
        return True
    now = int(time.time())
    window_start = now - now % limit.window_seconds
    dialect = postgresql if db.get_bind().dialect.name == "postgresql" else sqlite
    statement = (
        dialect.insert(RateLimitBucket)
        .values(
            key=_key(limit, subject),
            window_start=window_start,
            expires_at=window_start + limit.window_seconds,
            count=1,
        )
        .on_conflict_do_update(
            index_elements=["key", "window_start"],
            set_={"count": RateLimitBucket.count + 1},
        )
        .returning(RateLimitBucket.count)
    )
    count = int((await db.execute(statement)).scalar_one())
    await db.commit()
    if count <= limit.limit:
        return True
    if raise_on_limit:
        raise TooManyRequestsError(retry_after=window_start + limit.window_seconds - now)
    return False


def per_ip(limit: Limit) -> Callable[..., Awaitable[None]]:
    """Route dependency: `dependencies=[Depends(per_ip(LOGIN))]`."""

    async def check(request: Request, db: DbSession) -> None:
        await hit(db, limit, client_ip(request))

    return check


def per_user(limit: Limit) -> Callable[..., Awaitable[None]]:
    async def check(user: CurrentUser, db: DbSession) -> None:
        await hit(db, limit, str(user.id))

    return check


async def purge_expired(session_factory: async_sessionmaker[AsyncSession]) -> int:
    async with session_factory() as db:
        result = await db.execute(
            delete(RateLimitBucket).where(RateLimitBucket.expires_at < int(time.time()))
        )
        await db.commit()
    return int(result.rowcount or 0)  # type: ignore[attr-defined]
