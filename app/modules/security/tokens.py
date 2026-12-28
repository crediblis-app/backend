"""Signed, single-purpose account links: password reset and staff invite. (Email addresses are
verified with one-time codes instead: see `codes.py`.)

Each token names its purpose (a JWT audience), so an invite link can't be used as a reset link.
Tokens carry a fingerprint of the current password hash, so they stop working once the password
changes (single use), and the address they were sent to.
"""

import hashlib
import hmac
import uuid
from datetime import UTC, datetime, timedelta
from enum import StrEnum

import jwt
from pydantic import BaseModel, ValidationError

from app.core.config import settings
from app.core.exceptions import BadRequestError
from app.modules.users.models import User


class Purpose(StrEnum):
    RESET_PASSWORD = "reset_password"  # noqa: S105 - a purpose name, not a password
    INVITE = "invite"


LIFETIMES = {
    Purpose.RESET_PASSWORD: timedelta(hours=1),
    Purpose.INVITE: timedelta(days=3),
}


class AccountClaims(BaseModel):
    sub: uuid.UUID
    email: str
    pwd: str


def _audience(purpose: Purpose) -> str:
    return f"crediblis:{purpose.value}"


def password_fingerprint(password_hash: str) -> str:
    key = settings.jwt_secret_key.encode()
    return hmac.new(key, password_hash.encode(), hashlib.sha256).hexdigest()[:16]


def create(user: User, purpose: Purpose) -> str:
    now = datetime.now(UTC)
    claims = {
        "sub": str(user.id),
        "aud": _audience(purpose),
        "email": user.email.lower(),
        "pwd": password_fingerprint(user.password_hash),
        "iat": now,
        "exp": now + LIFETIMES[purpose],
    }
    return jwt.encode(claims, settings.jwt_secret_key, algorithm=settings.jwt_algorithm)


def read(token: str, purpose: Purpose) -> AccountClaims:
    """Decode a link token. Any problem gives the same message: don't help guessing."""
    try:
        raw = jwt.decode(
            token,
            settings.jwt_secret_key,
            algorithms=[settings.jwt_algorithm],
            audience=_audience(purpose),
        )
        return AccountClaims.model_validate(raw)
    except jwt.ExpiredSignatureError as exc:
        raise BadRequestError("This link has expired. Please request a new one.") from exc
    except (jwt.InvalidTokenError, ValidationError) as exc:
        raise BadRequestError("This link is invalid or has already been used") from exc
