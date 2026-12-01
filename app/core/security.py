"""Password hashing and JWT handling."""

import uuid
from datetime import UTC, datetime, timedelta
from enum import StrEnum

import jwt
from pwdlib import PasswordHash
from pydantic import BaseModel, ValidationError

from app.core.config import settings
from app.core.exceptions import UnauthorizedError

_password_hasher = PasswordHash.recommended()

# Verified against when a login email does not exist, so response time
# doesn't leak which emails are registered.
DUMMY_PASSWORD_HASH = _password_hasher.hash("dummy-password-for-timing")


def hash_password(password: str) -> str:
    return _password_hasher.hash(password)


def verify_password(password: str, password_hash: str) -> bool:
    return _password_hasher.verify(password, password_hash)


class TokenType(StrEnum):
    ACCESS = "access"
    REFRESH = "refresh"


class TokenPayload(BaseModel):
    sub: uuid.UUID
    type: TokenType
    ver: int
    exp: int


def create_token(user_id: uuid.UUID, token_type: TokenType, token_version: int) -> str:
    lifetime = (
        timedelta(minutes=settings.access_token_expire_minutes)
        if token_type is TokenType.ACCESS
        else timedelta(days=settings.refresh_token_expire_days)
    )
    now = datetime.now(UTC)
    claims = {
        "sub": str(user_id),
        "type": token_type.value,
        "ver": token_version,
        "iat": now,
        "exp": now + lifetime,
    }
    return jwt.encode(claims, settings.jwt_secret_key, algorithm=settings.jwt_algorithm)


def decode_token(token: str, expected_type: TokenType) -> TokenPayload:
    try:
        raw = jwt.decode(token, settings.jwt_secret_key, algorithms=[settings.jwt_algorithm])
        payload = TokenPayload.model_validate(raw)
    except jwt.ExpiredSignatureError as exc:
        raise UnauthorizedError("Token has expired") from exc
    except (jwt.InvalidTokenError, ValidationError) as exc:
        raise UnauthorizedError("Invalid token") from exc
    if payload.type is not expected_type:
        raise UnauthorizedError("Invalid token type")
    return payload
