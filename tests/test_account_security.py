"""Email verification, password reset/change, staff invites, email change, lockout, limits."""

from collections.abc import Awaitable, Callable
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from httpx import AsyncClient
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from starlette.requests import Request

from app.core.config import settings
from app.core.email import ConsoleEmailSender, EmailMessage
from app.jobs import notification_emails
from app.modules.enquiries.models import Enquiry
from app.modules.outbox import service as outbox
from app.modules.outbox.models import OutboundEmail
from app.modules.security import codes, rate_limit
from app.modules.security.models import EmailCode, RateLimitBucket
from app.modules.users.models import User, UserRole
from app.modules.users.schemas import UserCreate
from app.scripts.create_director import create_director
from tests.conftest import DEFAULT_PASSWORD, emailed_code, emailed_token, user_payload
from tests.test_bookings import _booking, places

__all__ = ["places"]

NEW_PASSWORD = "N3w-Passw0rd!"
Login = Callable[..., Awaitable[dict[str, str]]]


async def _sign_up(client: AsyncClient, **overrides: Any) -> dict[str, Any]:
    response = await client.post("/auth/register", json=user_payload(**overrides))
    assert response.status_code == 201, response.text
    data: dict[str, Any] = response.json()["data"]
    return data


def _auth(data: dict[str, Any]) -> dict[str, str]:
    return {"Authorization": f"Bearer {data['tokens']['access_token']}"}


async def _user(session_factory: async_sessionmaker[AsyncSession], email: str) -> User:
    async with session_factory() as db:
        user = await db.scalar(select(User).where(User.email == email))
        assert user is not None
        return user


# --------------------------------------------------------------------------- verification


async def _verify(client: AsyncClient, headers: dict[str, str], code: str) -> Any:
    return await client.post("/auth/verify-email", json={"code": code}, headers=headers)


def _other(code: str) -> str:
    return f"{(int(code) + 1) % 1_000_000:06d}"


async def test_sign_up_emails_a_verification_code(
    client: AsyncClient,
    mailer: ConsoleEmailSender,
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    data = await _sign_up(client)
    headers = _auth(data)
    assert data["user"]["email_verified"] is False
    assert [m.subject for m in mailer.sent] == ["Your Crediblis verification code"]
    code = emailed_code(mailer, "ada@example.com")
    assert code in (mailer.sent[0].html or "")
    async with session_factory() as db:  # only a hash is stored
        row = await db.scalar(select(EmailCode))
        assert row is not None and code not in row.code_hash

    assert (await client.post("/auth/verify-email", json={"code": code})).status_code == 401
    assert (await _verify(client, headers, "12ab56")).status_code == 422
    verified = await _verify(client, headers, code)
    assert verified.status_code == 200
    assert verified.json()["data"]["email_verified"] is True
    me = await client.get("/users/me", headers=headers)
    assert me.json()["data"]["email_verified"] is True
    async with session_factory() as db:  # used up
        assert await db.scalar(select(func.count()).select_from(EmailCode)) == 0

    assert (await _verify(client, headers, code)).status_code == 409
    again = await client.post("/auth/verify-email/resend", headers=headers)
    assert again.status_code == 409


async def test_wrong_codes_are_counted_then_the_code_is_blocked(
    client: AsyncClient, mailer: ConsoleEmailSender
) -> None:
    headers = _auth(await _sign_up(client))
    code = emailed_code(mailer, "ada@example.com")
    for left in range(codes.MAX_ATTEMPTS - 1, -1, -1):
        wrong = await _verify(client, headers, _other(code))
        assert wrong.status_code == 400
        assert wrong.json()["data"] == {"reason": "code_incorrect", "attempts_left": left}
    blocked = await _verify(client, headers, code)  # even the right one, now
    assert blocked.json()["data"] == {"reason": "too_many_attempts"}

    await client.post("/auth/verify-email/resend", headers=headers)
    fresh = emailed_code(mailer, "ada@example.com")
    assert (await _verify(client, headers, fresh)).status_code == 200


async def test_a_new_code_replaces_the_old_one_and_codes_expire(
    client: AsyncClient,
    mailer: ConsoleEmailSender,
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    headers = _auth(await _sign_up(client))
    first = emailed_code(mailer, "ada@example.com")
    await client.post("/auth/verify-email/resend", headers=headers)
    second = emailed_code(mailer, "ada@example.com")
    if first != second:  # 1 in a million they match
        old = await _verify(client, headers, first)
        assert old.json()["data"]["reason"] == "code_incorrect"

    async with session_factory() as db:
        await db.execute(
            update(EmailCode).values(expires_at=datetime.now(UTC) - timedelta(seconds=1))
        )
        await db.commit()
    expired = await _verify(client, headers, second)
    assert expired.json()["data"] == {"reason": "code_expired"}
    assert await codes.purge_expired(session_factory) == 1
    missing = await _verify(client, headers, second)
    assert missing.json()["data"] == {"reason": "code_missing"}


async def test_resend_verification_is_limited_per_user(
    client: AsyncClient, mailer: ConsoleEmailSender
) -> None:
    headers = _auth(await _sign_up(client))
    for _ in range(rate_limit.RESEND_VERIFICATION.limit):
        assert (await client.post("/auth/verify-email/resend", headers=headers)).status_code == 200
    assert len(mailer.sent) == 1 + rate_limit.RESEND_VERIFICATION.limit
    blocked = await client.post("/auth/verify-email/resend", headers=headers)
    assert blocked.status_code == 429
    assert int(blocked.headers["retry-after"]) > 0
    assert blocked.json()["data"]["retry_after_seconds"] == int(blocked.headers["retry-after"])


async def test_unverified_patients_can_sign_in_but_not_book(
    client: AsyncClient, mailer: ConsoleEmailSender, places: dict[str, Any]
) -> None:
    headers = _auth(await _sign_up(client))
    login = await client.post(
        "/auth/login", json={"email": "ada@example.com", "password": DEFAULT_PASSWORD}
    )
    assert login.status_code == 200

    blocked = await client.post("/bookings", json=_booking(places), headers=headers)
    assert blocked.status_code == 403
    assert blocked.json()["data"] == {"reason": "email_not_verified"}

    await _verify(client, headers, emailed_code(mailer, "ada@example.com"))
    booked = await client.post("/bookings", json=_booking(places), headers=headers)
    assert booked.status_code == 201


async def test_fallback_emails_skip_unverified_addresses(
    client: AsyncClient,
    people: dict[str, Any],
    places: dict[str, Any],
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    await client.post("/bookings", json=_booking(places), headers=people["patient_h"])
    async with session_factory() as db:
        await db.execute(
            update(User).where(User.id == people["director"].id).values(email_verified_at=None)
        )
        await db.commit()
    sender = ConsoleEmailSender()
    later = datetime.now(UTC) + timedelta(minutes=16)
    result = await notification_emails.run_once(session_factory, sender, now=later)
    assert (result.emails_sent, result.skipped) == (0, 1)


# --------------------------------------------------------------------------- passwords


async def test_forgot_password_answers_the_same_for_unknown_addresses(
    client: AsyncClient, make_user: Callable[..., Awaitable[User]], mailer: ConsoleEmailSender
) -> None:
    await make_user(UserRole.PATIENT)
    known = await client.post("/auth/forgot-password", json={"email": "ada@example.com"})
    unknown = await client.post("/auth/forgot-password", json={"email": "nobody@example.com"})
    assert known.status_code == unknown.status_code == 200
    assert known.json() == unknown.json()
    assert [m.to for m in mailer.sent] == ["ada@example.com"]


async def test_forgot_password_emails_one_address_at_most_three_times_an_hour(
    client: AsyncClient, make_user: Callable[..., Awaitable[User]], mailer: ConsoleEmailSender
) -> None:
    await make_user(UserRole.PATIENT)
    for _ in range(5):
        response = await client.post("/auth/forgot-password", json={"email": "ada@example.com"})
        assert response.status_code == 200  # never reveals the limit
    assert len(mailer.sent) == rate_limit.FORGOT_PASSWORD_EMAIL.limit


async def test_reset_password_works_once_and_signs_out_everywhere(
    client: AsyncClient,
    make_user: Callable[..., Awaitable[User]],
    login: Login,
    mailer: ConsoleEmailSender,
) -> None:
    await make_user(UserRole.PATIENT)
    old_headers = await login("ada@example.com")
    await client.post("/auth/forgot-password", json={"email": "ada@example.com"})
    token = emailed_token(mailer, "ada@example.com", "/reset-password")

    body = {"token": token, "password": NEW_PASSWORD}
    reset = await client.post("/auth/reset-password", json=body)
    assert reset.status_code == 200
    assert (await client.post("/auth/reset-password", json=body)).status_code == 400  # used
    assert (await client.get("/users/me", headers=old_headers)).status_code == 401

    old = {"email": "ada@example.com", "password": DEFAULT_PASSWORD}
    new = {"email": "ada@example.com", "password": NEW_PASSWORD}
    assert (await client.post("/auth/login", json=old)).status_code == 401
    assert (await client.post("/auth/login", json=new)).status_code == 200
    assert mailer.sent[-1].subject == "Your Crediblis password was changed"


async def test_link_tokens_only_work_for_their_purpose(
    client: AsyncClient, make_user: Callable[..., Awaitable[User]], mailer: ConsoleEmailSender
) -> None:
    await make_user(UserRole.PATIENT)
    await client.post("/auth/forgot-password", json={"email": "ada@example.com"})
    token = emailed_token(mailer, "ada@example.com", "/reset-password")
    body = {"token": token, "password": NEW_PASSWORD}
    misuse = await client.post("/auth/accept-invite", json=body)  # a reset link isn't an invite
    assert misuse.status_code == 400
    assert misuse.json()["message"] == "This link is invalid or has already been used"
    garbage = await client.post("/auth/reset-password", json={**body, "token": "not-a-real-token"})
    assert garbage.status_code == 400


async def test_reset_verifies_the_email_it_was_sent_to(
    client: AsyncClient,
    mailer: ConsoleEmailSender,
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    await _sign_up(client)
    await client.post("/auth/forgot-password", json={"email": "ada@example.com"})
    token = emailed_token(mailer, "ada@example.com", "/reset-password")
    await client.post("/auth/reset-password", json={"token": token, "password": NEW_PASSWORD})
    assert (await _user(session_factory, "ada@example.com")).email_verified


async def test_change_password(
    client: AsyncClient,
    make_user: Callable[..., Awaitable[User]],
    login: Login,
    mailer: ConsoleEmailSender,
) -> None:
    await make_user(UserRole.PATIENT)
    headers = await login("ada@example.com")
    url = "/auth/change-password"
    wrong = await client.post(
        url, json={"current_password": "nope", "new_password": NEW_PASSWORD}, headers=headers
    )
    assert wrong.status_code == 400
    same = await client.post(
        url,
        json={"current_password": DEFAULT_PASSWORD, "new_password": DEFAULT_PASSWORD},
        headers=headers,
    )
    assert same.status_code == 400

    changed = await client.post(
        url,
        json={"current_password": DEFAULT_PASSWORD, "new_password": NEW_PASSWORD},
        headers=headers,
    )
    assert changed.status_code == 200
    assert (await client.get("/users/me", headers=headers)).status_code == 401  # old token
    fresh = {"Authorization": f"Bearer {changed.json()['data']['access_token']}"}
    assert (await client.get("/users/me", headers=fresh)).status_code == 200
    assert mailer.sent[-1].subject == "Your Crediblis password was changed"


# --------------------------------------------------------------------------- lockout


async def test_repeated_failures_lock_the_account(
    client: AsyncClient,
    make_user: Callable[..., Awaitable[User]],
    mailer: ConsoleEmailSender,
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    await make_user(UserRole.PATIENT)
    wrong = {"email": "ada@example.com", "password": "wrong-password"}
    right = {"email": "ada@example.com", "password": DEFAULT_PASSWORD}
    for _ in range(settings.login_max_failures):
        assert (await client.post("/auth/login", json=wrong)).status_code == 401

    locked = await client.post("/auth/login", json=right)  # even the right password
    assert locked.status_code == 429
    assert "retry-after" not in locked.headers or int(locked.headers["retry-after"]) > 0

    logs = await _audit_actions(session_factory)
    assert "user.locked_out" in logs

    # A password reset unlocks the account.
    await client.post("/auth/forgot-password", json={"email": "ada@example.com"})
    token = emailed_token(mailer, "ada@example.com", "/reset-password")
    await client.post("/auth/reset-password", json={"token": token, "password": NEW_PASSWORD})
    ok = await client.post("/auth/login", json={**right, "password": NEW_PASSWORD})
    assert ok.status_code == 200


async def test_lock_expires_and_success_resets_the_count(
    client: AsyncClient,
    make_user: Callable[..., Awaitable[User]],
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    await make_user(UserRole.PATIENT)
    wrong = {"email": "ada@example.com", "password": "wrong-password"}
    right = {"email": "ada@example.com", "password": DEFAULT_PASSWORD}
    for _ in range(settings.login_max_failures - 1):
        await client.post("/auth/login", json=wrong)
    assert (await client.post("/auth/login", json=right)).status_code == 200
    assert (await _user(session_factory, "ada@example.com")).failed_login_count == 0

    async with session_factory() as db:
        await db.execute(update(User).values(locked_until=datetime.now(UTC) - timedelta(seconds=1)))
        await db.commit()
    assert (await client.post("/auth/login", json=right)).status_code == 200


async def _audit_actions(session_factory: async_sessionmaker[AsyncSession]) -> set[str]:
    from app.modules.audit.models import AuditLog

    async with session_factory() as db:
        return {str(action) for action in await db.scalars(select(AuditLog.action))}


# --------------------------------------------------------------------------- staff accounts


async def test_director_script_creates_a_verified_director(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    async with session_factory() as db:
        director = await create_director(db, UserCreate(**user_payload()))
    assert director.role == UserRole.DIRECTOR
    assert director.email_verified and director.email_verified_at is not None


async def test_invited_admin_sets_a_password_from_the_link(
    client: AsyncClient, people: dict[str, Any], mailer: ConsoleEmailSender
) -> None:
    body = user_payload(email="new.admin@example.com", phone_number="08000000999")
    del body["password"]
    created = await client.post("/users/admins", json=body, headers=people["director_h"])
    assert created.status_code == 201, created.text
    admin_id = created.json()["data"]["id"]
    assert created.json()["data"]["email_verified"] is False
    token = emailed_token(mailer, "new.admin@example.com", "/accept-invite")

    resend = await client.post(
        f"/users/admins/{admin_id}/resend-invite", headers=people["director_h"]
    )
    assert resend.status_code == 200
    assert len([m for m in mailer.sent if m.to == "new.admin@example.com"]) == 2

    accepted = await client.post(
        "/auth/accept-invite", json={"token": token, "password": NEW_PASSWORD}
    )
    assert accepted.status_code == 200
    data = accepted.json()["data"]
    assert data["user"]["email_verified"] is True and data["user"]["role"] == "admin"
    assert (
        await client.post("/auth/accept-invite", json={"token": token, "password": NEW_PASSWORD})
    ).status_code == 400  # single use
    again = await client.post(
        f"/users/admins/{admin_id}/resend-invite", headers=people["director_h"]
    )
    assert again.status_code == 409


async def test_admin_created_with_a_password_gets_a_verification_email(
    client: AsyncClient, people: dict[str, Any], mailer: ConsoleEmailSender
) -> None:
    body = user_payload(email="new.admin@example.com", phone_number="08000000999")
    created = await client.post("/users/admins", json=body, headers=people["director_h"])
    assert created.status_code == 201
    emailed_code(mailer, "new.admin@example.com")


# --------------------------------------------------------------------------- email change


async def test_email_change_is_confirmed_from_the_new_address(
    client: AsyncClient,
    make_user: Callable[..., Awaitable[User]],
    login: Login,
    mailer: ConsoleEmailSender,
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    await make_user(UserRole.PATIENT)
    await make_user(UserRole.PATIENT, email="taken@example.com", phone_number="08099999999")
    headers = await login("ada@example.com")
    url = "/users/me/email"

    wrong = await client.post(
        url, json={"new_email": "ada.new@example.com", "password": "nope"}, headers=headers
    )
    assert wrong.status_code == 400
    taken = await client.post(
        url, json={"new_email": "taken@example.com", "password": DEFAULT_PASSWORD}, headers=headers
    )
    assert taken.status_code == 409

    requested = await client.post(
        url,
        json={"new_email": "ada.new@example.com", "password": DEFAULT_PASSWORD},
        headers=headers,
    )
    assert requested.status_code == 200
    assert requested.json()["data"]["pending_email"] == "ada.new@example.com"
    assert requested.json()["data"]["email"] == "ada@example.com"  # unchanged until confirmed
    assert mailer.sent[-1].to == "ada.new@example.com"
    code = emailed_code(mailer, "ada.new@example.com")
    confirm = "/users/me/email/confirm"
    wrong_code = await client.post(confirm, json={"code": _other(code)}, headers=headers)
    assert wrong_code.json()["data"]["reason"] == "code_incorrect"

    confirmed = await client.post(confirm, json={"code": code}, headers=headers)
    assert confirmed.status_code == 200
    data = confirmed.json()["data"]
    assert (data["email"], data["pending_email"], data["email_verified"]) == (
        "ada.new@example.com",
        None,
        True,
    )
    alert = [m for m in mailer.sent if m.to == "ada@example.com"]
    assert alert and "changed" in alert[-1].subject.lower()
    reused = await client.post(confirm, json={"code": code}, headers=headers)
    assert reused.json()["data"] == {"reason": "code_missing"}
    assert (await _user(session_factory, "ada.new@example.com")).email_verified


# --------------------------------------------------------------------------- rate limiting


async def test_sign_in_is_rate_limited_per_ip(client: AsyncClient) -> None:
    body = {"email": "nobody@example.com", "password": "whatever-password"}
    for _ in range(rate_limit.LOGIN.limit):
        assert (await client.post("/auth/login", json=body)).status_code == 401
    blocked = await client.post("/auth/login", json=body)
    assert blocked.status_code == 429
    assert blocked.json()["status"] == "error"
    assert 0 < int(blocked.headers["retry-after"]) <= rate_limit.LOGIN.window_seconds


async def test_rate_limiting_can_be_switched_off(
    client: AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "rate_limit_enabled", False)
    body = {"email": "nobody@example.com", "password": "whatever-password"}
    for _ in range(rate_limit.LOGIN.limit + 2):
        assert (await client.post("/auth/login", json=body)).status_code == 401


async def test_counters_hash_their_keys_and_expire(
    client: AsyncClient, session_factory: async_sessionmaker[AsyncSession]
) -> None:
    await client.post("/auth/forgot-password", json={"email": "ada@example.com"})
    async with session_factory() as db:
        keys = list(await db.scalars(select(RateLimitBucket.key)))
        assert keys and all("ada@example.com" not in key for key in keys)
        await db.execute(update(RateLimitBucket).values(expires_at=0))
        await db.commit()
    assert await rate_limit.purge_expired(session_factory) == len(keys)


def _request(peer: str, forwarded: str | None = None) -> Request:
    headers = [(b"x-forwarded-for", forwarded.encode())] if forwarded else []
    return Request({"type": "http", "headers": headers, "client": (peer, 1234)})


def test_client_ip_only_trusts_forwarded_for_behind_known_proxies(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    spoofed = _request("10.0.0.1", "6.6.6.6, 41.58.1.1")
    monkeypatch.setattr(settings, "trusted_proxy_hops", 0)
    assert rate_limit.client_ip(spoofed) == "10.0.0.1"
    monkeypatch.setattr(settings, "trusted_proxy_hops", 1)
    assert rate_limit.client_ip(spoofed) == "41.58.1.1"  # added by our proxy
    monkeypatch.setattr(settings, "trusted_proxy_hops", 2)
    assert rate_limit.client_ip(spoofed) == "6.6.6.6"
    assert rate_limit.client_ip(_request("10.0.0.1")) == "10.0.0.1"


# --------------------------------------------------------------------------- enquiries


async def test_enquiry_spam_trap_pretends_to_succeed(
    client: AsyncClient, session_factory: async_sessionmaker[AsyncSession]
) -> None:
    body = {
        "full_name": "Ada Obi",
        "email": "ada@example.com",
        "subject": "Hello",
        "message": "I would like to know more about home visits.",
    }
    bot = await client.post("/enquiries/contact", json={**body, "website": "http://spam.example"})
    human = await client.post("/enquiries/contact", json=body)
    assert bot.status_code == human.status_code == 201
    assert bot.json()["message"] == human.json()["message"]
    async with session_factory() as db:
        assert await db.scalar(select(func.count()).select_from(Enquiry)) == 1


async def test_enquiries_are_rate_limited(client: AsyncClient) -> None:
    body = {
        "full_name": "Ada Obi",
        "email": "ada@example.com",
        "subject": "Hello",
        "message": "I would like to know more about home visits.",
    }
    for _ in range(rate_limit.ENQUIRY.limit):
        assert (await client.post("/enquiries/contact", json=body)).status_code == 201
    assert (await client.post("/enquiries/contact", json=body)).status_code == 429


# --------------------------------------------------------------------------- outbox


class _FlakySender:
    def __init__(self, failures: int) -> None:
        self.failures = failures
        self.sent: list[EmailMessage] = []

    async def send(self, message: EmailMessage) -> None:
        if self.failures:
            self.failures -= 1
            raise OSError("SMTP down")
        self.sent.append(message)


async def _queue_one(session_factory: async_sessionmaker[AsyncSession]) -> OutboundEmail:
    async with session_factory() as db:
        email = outbox.queue(db, "test", EmailMessage(to="a@example.com", subject="Hi", text="x"))
        await db.commit()
        return email


async def test_failed_account_emails_are_retried_with_backoff_then_abandoned(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    email = await _queue_one(session_factory)
    now = datetime.now(UTC)
    sender = _FlakySender(failures=1)

    first = await outbox.deliver(session_factory, sender, [email.id], now=now)
    assert (first.sent, first.failed) == (0, 1)
    assert (await outbox.deliver(session_factory, sender, now=now)).sent == 0  # backing off
    retry = await outbox.deliver(session_factory, sender, now=now + outbox.RETRY_STEP)
    assert retry.sent == 1 and len(sender.sent) == 1
    assert (await outbox.deliver(session_factory, sender, now=now + timedelta(hours=1))).sent == 0

    broken = await _queue_one(session_factory)
    always = _FlakySender(failures=99)
    later = now
    for _ in range(outbox.MAX_ATTEMPTS):
        later += timedelta(hours=1)
        await outbox.deliver(session_factory, always, now=later)
    async with session_factory() as db:
        row = await db.get(OutboundEmail, broken.id)
        assert row is not None
        assert (row.attempts, row.send_after, row.last_error) == (
            outbox.MAX_ATTEMPTS,
            None,
            "SMTP down",
        )


async def test_old_sent_emails_are_purged(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    sent, pending = await _queue_one(session_factory), await _queue_one(session_factory)
    await outbox.deliver(session_factory, ConsoleEmailSender(), [sent.id])
    async with session_factory() as db:
        await db.execute(
            update(OutboundEmail).values(created_at=datetime.now(UTC) - timedelta(days=4))
        )
        await db.commit()
    assert await outbox.purge_sent(session_factory) == 1
    async with session_factory() as db:
        assert await db.get(OutboundEmail, pending.id) is not None
