"""One-time email codes (OTP): verifying an address at sign-up and confirming a new address.

A 6-digit code lasts 10 minutes and allows 5 wrong tries. Requesting a new one replaces the
old one. Only an HMAC of the code is stored, keyed with the server secret.
"""

import hashlib
import hmac
import secrets
from datetime import UTC, datetime, timedelta
from enum import StrEnum

from sqlalchemy import delete, select
from sqlalchemy.dialects import postgresql, sqlite
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.clock import as_utc
from app.core.config import settings
from app.core.exceptions import BadRequestError
from app.modules.security.models import EmailCode
from app.modules.users.models import User

CODE_LENGTH = 6
LIFETIME = timedelta(minutes=10)
MAX_ATTEMPTS = 5


class CodePurpose(StrEnum):
    VERIFY_EMAIL = "verify_email"
    CHANGE_EMAIL = "change_email"


def _hash(user: User, purpose: CodePurpose, code: str) -> str:
    message = f"{user.id}:{purpose.value}:{code}".encode()
    return hmac.new(settings.jwt_secret_key.encode(), message, hashlib.sha256).hexdigest()


async def issue(db: AsyncSession, user: User, purpose: CodePurpose, email: str) -> str:
    """Create a code for `email`, replacing any earlier one. No commit (the caller commits)."""
    code = f"{secrets.randbelow(10**CODE_LENGTH):0{CODE_LENGTH}d}"
    values = {
        "email": email.lower(),
        "code_hash": _hash(user, purpose, code),
        "expires_at": datetime.now(UTC) + LIFETIME,
        "attempts": 0,
    }
    dialect = postgresql if db.get_bind().dialect.name == "postgresql" else sqlite
    statement = (
        dialect.insert(EmailCode)
        .values(user_id=user.id, purpose=purpose.value, **values)
        .on_conflict_do_update(
            index_elements=["user_id", "purpose"],
            set_={**values, "updated_at": datetime.now(UTC)},
        )
    )
    await db.execute(statement)
    return code


async def redeem(db: AsyncSession, user: User, purpose: CodePurpose, code: str) -> str:
    """Check a code and use it up. Returns the address it was sent to. A wrong code is counted
    (and committed) before the error is raised. No commit on success (the caller commits)."""
    row = await db.scalar(
        select(EmailCode)
        .where(EmailCode.user_id == user.id, EmailCode.purpose == purpose.value)
        .with_for_update()
    )
    if row is None:
        raise BadRequestError(
            "There's no active code. Request a new one.", data={"reason": "code_missing"}
        )
    if as_utc(row.expires_at) <= datetime.now(UTC):
        raise BadRequestError(
            "This code has expired. Request a new one.", data={"reason": "code_expired"}
        )
    if row.attempts >= MAX_ATTEMPTS:
        raise BadRequestError(
            "Too many wrong attempts. Request a new code.",
            data={"reason": "too_many_attempts"},
        )
    if not hmac.compare_digest(row.code_hash, _hash(user, purpose, code)):
        row.attempts += 1
        left = MAX_ATTEMPTS - row.attempts
        await db.commit()
        raise BadRequestError(
            "That code is incorrect", data={"reason": "code_incorrect", "attempts_left": left}
        )
    email = row.email
    await db.delete(row)
    return email


async def purge_expired(session_factory: async_sessionmaker[AsyncSession]) -> int:
    async with session_factory() as db:
        result = await db.execute(delete(EmailCode).where(EmailCode.expires_at < datetime.now(UTC)))
        await db.commit()
    return int(result.rowcount or 0)  # type: ignore[attr-defined]
