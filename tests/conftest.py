import os

# Must be set before any `app` import, since settings are read at import time.
# Tests never read the developer's .env (real database, S3 credentials, debug logging).
os.environ["ENV_FILE"] = ""
os.environ["JWT_SECRET_KEY"] = "test-secret-key-that-is-long-enough-for-hs256"
os.environ["DATABASE_URL"] = "sqlite+aiosqlite://"

import re
from collections.abc import AsyncIterator, Awaitable, Callable
from datetime import UTC, datetime
from typing import Any
from urllib.parse import parse_qs, urlsplit

import pytest
import pytest_asyncio
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.pool import StaticPool

from app.core.database import get_db, get_session_factory
from app.core.email import ConsoleEmailSender, get_email_sender
from app.main import app
from app.models import Base
from app.modules.locations.models import State
from app.modules.users import service as users_service
from app.modules.users.models import User, UserRole
from app.modules.users.schemas import UserCreate

DEFAULT_PASSWORD = "Str0ngPassw0rd!"


@pytest_asyncio.fixture
async def engine() -> AsyncIterator[AsyncEngine]:
    engine = create_async_engine(
        "sqlite+aiosqlite://",
        poolclass=StaticPool,
        connect_args={"check_same_thread": False},
    )
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    yield engine
    await engine.dispose()


@pytest_asyncio.fixture
async def session_factory(engine: AsyncEngine) -> async_sessionmaker[AsyncSession]:
    return async_sessionmaker(engine, expire_on_commit=False)


@pytest.fixture
def mailer() -> ConsoleEmailSender:
    """Account emails sent during a test (verification, reset, invite, alerts)."""
    return ConsoleEmailSender()


def use_test_database(
    target: FastAPI, session_factory: async_sessionmaker[AsyncSession], mailer: ConsoleEmailSender
) -> None:
    async def _get_db() -> AsyncIterator[AsyncSession]:
        async with session_factory() as session:
            yield session

    target.dependency_overrides[get_db] = _get_db
    target.dependency_overrides[get_session_factory] = lambda: session_factory
    target.dependency_overrides[get_email_sender] = lambda: mailer


@pytest_asyncio.fixture
async def client(
    session_factory: async_sessionmaker[AsyncSession], mailer: ConsoleEmailSender
) -> AsyncIterator[AsyncClient]:
    use_test_database(app, session_factory, mailer)
    transport = ASGITransport(app=app, raise_app_exceptions=False)
    async with AsyncClient(transport=transport, base_url="http://test/api/v1") as ac:
        yield ac
    app.dependency_overrides.clear()


def user_payload(**overrides: Any) -> dict[str, Any]:
    payload = {
        "email": "ada@example.com",
        "phone_number": "08012345678",
        "first_name": "Ada",
        "last_name": "Obi",
        "password": DEFAULT_PASSWORD,
    }
    return payload | overrides


@pytest_asyncio.fixture
async def make_user(
    session_factory: async_sessionmaker[AsyncSession],
) -> Callable[..., Awaitable[User]]:
    async def _make(role: UserRole, *, verified: bool = True, **overrides: Any) -> User:
        """Users are verified unless a test says otherwise."""
        async with session_factory() as db:
            user = await users_service.create_user(
                db, UserCreate(**user_payload(**overrides)), role
            )
            if verified:
                user.email_verified_at = datetime.now(UTC)
                await db.commit()
                await db.refresh(user)
            return user

    return _make


@pytest_asyncio.fixture
async def make_state(
    session_factory: async_sessionmaker[AsyncSession],
) -> Callable[[str], Awaitable[int]]:
    """Create a state (with no LGAs) and return its id."""

    async def _make(name: str) -> int:
        async with session_factory() as db:
            state = State(name=name)
            db.add(state)
            await db.commit()
            return state.id

    return _make


@pytest_asyncio.fixture
async def login(client: AsyncClient) -> Callable[..., Awaitable[dict[str, str]]]:
    """Log in and return an Authorization header."""

    async def _login(email: str, password: str = DEFAULT_PASSWORD) -> dict[str, str]:
        response = await client.post("/auth/login", json={"email": email, "password": password})
        token = response.json()["data"]["tokens"]["access_token"]
        return {"Authorization": f"Bearer {token}"}

    return _login


@pytest_asyncio.fixture
async def people(
    make_user: Callable[..., Awaitable[User]], login: Callable[..., Awaitable[dict[str, str]]]
) -> dict[str, Any]:
    """A director, two admins and a patient, with an auth header each (`<name>_h`)."""
    accounts = {
        "director": (UserRole.DIRECTOR, "08000000101"),
        "admin": (UserRole.ADMIN, "08000000102"),
        "admin2": (UserRole.ADMIN, "08000000103"),
        "patient": (UserRole.PATIENT, "08000000104"),
    }
    result: dict[str, Any] = {}
    for name, (role, phone) in accounts.items():
        email = f"{name}@example.com"
        result[name] = await make_user(role, email=email, phone_number=phone)
        result[f"{name}_h"] = await login(email)
    return result


def emailed_token(mailer: ConsoleEmailSender, to: str, path: str) -> str:
    """The token from the latest email to `to` whose link points at the frontend `path`."""
    for message in reversed(mailer.sent):
        if message.to != to:
            continue
        for word in message.text.split():
            url = urlsplit(word)
            if url.path == path and "token" in parse_qs(url.query):
                return parse_qs(url.query)["token"][0]
    raise AssertionError(f"No {path} email was sent to {to}")


def emailed_code(mailer: ConsoleEmailSender, to: str) -> str:
    """The one-time code in the latest code email to `to`."""
    for message in reversed(mailer.sent):
        found = re.search(r"Your code: (\d{6})", message.text)
        if message.to == to and found:
            return found.group(1)
    raise AssertionError(f"No code email was sent to {to}")
