import smtplib
import uuid
from datetime import UTC, date, datetime, timedelta
from typing import Any

import pytest
from httpx import AsyncClient
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import Settings
from app.core.email import ConsoleEmailSender, EmailMessage, SmtpEmailSender
from app.jobs import follow_up_reminders, notification_emails
from app.modules.follow_ups.models import FollowUp, FollowUpStatus
from app.modules.notifications.models import Notification
from app.modules.users.models import User
from tests.test_bookings import MakePro, _book, _grant, _refer, make_pro, places
from tests.test_case_notes import _confirm, _submit, paid

__all__ = ["make_pro", "paid", "places"]  # fixtures used by the tests below

PATIENT_NAME = "Mama Ngozi Okafor"  # from tests.test_bookings._booking


async def _inbox(client: AsyncClient, headers: dict[str, str], **params: Any) -> list[Any]:
    response = await client.get("/notifications", params=params, headers=headers)
    assert response.status_code == 200, response.text
    items: list[Any] = response.json()["data"]["items"]
    return items


async def _all(session_factory: async_sessionmaker[AsyncSession]) -> list[Notification]:
    async with session_factory() as db:
        return list(await db.scalars(select(Notification).order_by(Notification.created_at)))


async def _set_seen(
    session_factory: async_sessionmaker[AsyncSession], user_id: Any, when: datetime | None
) -> None:
    async with session_factory() as db:
        await db.execute(update(User).where(User.id == user_id).values(last_seen_at=when))
        await db.commit()


def _later(minutes: int) -> datetime:
    return datetime.now(UTC) + timedelta(minutes=minutes)


# --------------------------------------------------------------------------- inbox


async def test_inbox_read_and_unread(
    client: AsyncClient, people: dict[str, Any], places: dict[str, Any]
) -> None:
    await _grant(client, people, places["lagos"])
    booking = await _book(client, people, places)
    await _book(client, people, places)
    h = people["admin_h"]

    items = await _inbox(client, h)
    assert len(items) == 2
    # (SQLite stores created_at to the second, so don't rely on order within one second.)
    first = next(n for n in items if n["entity_id"] == booking["id"])
    assert first["type"] == "booking.created"
    assert first["title"] == f"New booking {booking['reference']}"
    assert (first["entity_type"], first["entity_id"]) == ("booking", booking["id"])

    count = await client.get("/notifications/unread-count", headers=h)
    assert count.json()["data"] == {"count": 2}
    read = await client.post(f"/notifications/{first['id']}/read", headers=h)
    assert read.json()["data"]["read_at"] is not None
    assert len(await _inbox(client, h, unread="true")) == 1
    assert len(await _inbox(client, h, unread="false")) == 1

    # Someone else's notification is invisible.
    other = await client.post(f"/notifications/{first['id']}/read", headers=people["admin2_h"])
    assert other.status_code == 404
    all_read = await client.post("/notifications/read-all", headers=h)
    assert all_read.json()["data"] == {"updated": 1}
    assert (await client.get("/notifications/unread-count", headers=h)).json()["data"]["count"] == 0
    assert (await client.get("/notifications")).status_code == 401


async def test_director_is_the_fallback_when_no_admin_covers_the_state(
    client: AsyncClient, people: dict[str, Any], places: dict[str, Any]
) -> None:
    await _book(client, people, places)
    assert len(await _inbox(client, people["director_h"])) == 1
    assert await _inbox(client, people["admin_h"]) == []

    await _grant(client, people, places["lagos"])
    await _book(client, people, places)
    assert len(await _inbox(client, people["director_h"])) == 1  # unchanged
    assert len(await _inbox(client, people["admin_h"])) == 1


# --------------------------------------------------------------------------- events


async def test_referral_journey_notifies_each_party(
    client: AsyncClient,
    people: dict[str, Any],
    paid: dict[str, Any],
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    pro_h = paid["pro"]["h"]
    received = await _inbox(client, pro_h)
    assert [n["type"] for n in received] == ["referral.received"]
    assert received[0]["entity_type"] == "referral"

    patient = await _inbox(client, people["patient_h"])
    assert [n["type"] for n in patient] == ["booking.accepted"]
    assert "payment" in patient[0]["body"].lower()

    await _confirm(client, people, paid["booking"]["id"])
    assert "booking.paid" in {n["type"] for n in await _inbox(client, pro_h)}
    assert "booking.paid" in {n["type"] for n in await _inbox(client, people["patient_h"])}

    # Content rule: no patient names (or anything clinical) in any title or body.
    for n in await _all(session_factory):
        assert PATIENT_NAME not in f"{n.title} {n.body}"


async def test_people_are_not_notified_about_their_own_actions(
    client: AsyncClient,
    people: dict[str, Any],
    places: dict[str, Any],
    make_pro: MakePro,
) -> None:
    await _grant(client, people, places["lagos"])
    booking = await _book(client, people, places)
    pro = await make_pro("Musa", "08060000001")
    await _refer(client, people["admin_h"], booking["id"], pro["id"])
    await client.post(f"/bookings/{booking['id']}/cancel", json={}, headers=people["patient_h"])
    assert await _inbox(client, people["patient_h"]) == []
    admin_types = sorted(n["type"] for n in await _inbox(client, people["admin_h"]))
    assert admin_types == ["booking.cancelled", "booking.created"]
    assert "booking.cancelled" in {n["type"] for n in await _inbox(client, pro["h"])}


async def test_case_notes_go_to_clinical_reviewers_only(
    client: AsyncClient, people: dict[str, Any], paid: dict[str, Any], places: dict[str, Any]
) -> None:
    await _grant(client, people, places["lagos"])  # state access, no clinical access
    await _confirm(client, people, paid["booking"]["id"])
    await _submit(client, paid)
    admin_types = {n["type"] for n in await _inbox(client, people["admin_h"])}
    assert "case_note.submitted" not in admin_types
    director_types = {n["type"] for n in await _inbox(client, people["director_h"])}
    assert "case_note.submitted" in director_types  # fallback reviewer

    note_id = (await client.get("/manage/case-notes", headers=people["director_h"])).json()["data"][
        "items"
    ][0]["id"]
    await client.post(
        f"/manage/case-notes/{note_id}/return",
        json={"comment": "Add vital signs"},
        headers=people["director_h"],
    )
    pro_types = {n["type"] for n in await _inbox(client, paid["pro"]["h"])}
    assert "case_note.returned" in pro_types


async def test_professional_review_decisions_are_notified(
    client: AsyncClient, people: dict[str, Any], make_pro: MakePro
) -> None:
    pro = await make_pro("Musa", "08060000001")
    response = await client.post(
        f"/manage/professionals/{pro['id']}/suspend",
        json={"reason": "Licence under review"},
        headers=people["director_h"],
    )
    assert response.status_code == 200
    notice = (await _inbox(client, pro["h"]))[0]
    assert notice["type"] == "professional.suspended"
    assert notice["body"] == "Reason: Licence under review"


# --------------------------------------------------------------------------- activity


async def test_last_seen_is_recorded_and_throttled(
    client: AsyncClient,
    people: dict[str, Any],
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    async def seen() -> datetime | None:
        async with session_factory() as db:
            user = await db.get(User, people["admin"].id)
            assert user is not None
            return user.last_seen_at

    assert await seen() is None
    await client.get("/notifications/unread-count", headers=people["admin_h"])
    first = await seen()
    assert first is not None
    await client.get("/notifications/unread-count", headers=people["admin_h"])
    assert await seen() == first  # within the interval: no extra write


# --------------------------------------------------------------------------- email job


async def test_delayed_email_waits_then_combines(
    client: AsyncClient,
    people: dict[str, Any],
    places: dict[str, Any],
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    for _ in range(2):
        await _book(client, people, places)  # two notifications for the director
    sender = ConsoleEmailSender()

    early = await notification_emails.run_once(session_factory, sender, now=_later(5))
    assert early.emails_sent == 0 and sender.sent == []

    result = await notification_emails.run_once(session_factory, sender, now=_later(16))
    assert (result.emails_sent, result.notifications_emailed) == (1, 2)
    email = sender.sent[0]
    assert email.to == "director@example.com"
    assert email.subject == "You have 2 new updates on Crediblis"
    assert "http://localhost:3000" in email.text and email.html
    assert PATIENT_NAME not in email.text

    again = await notification_emails.run_once(session_factory, sender, now=_later(30))
    assert again.emails_sent == 0  # never sent twice


async def test_no_email_if_read_or_active_since(
    client: AsyncClient,
    people: dict[str, Any],
    places: dict[str, Any],
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    await _book(client, people, places)
    await _set_seen(session_factory, people["director"].id, _later(1))  # active afterwards
    sender = ConsoleEmailSender()
    result = await notification_emails.run_once(session_factory, sender, now=_later(16))
    assert (result.emails_sent, result.skipped) == (0, 1)

    await _set_seen(session_factory, people["director"].id, None)
    await _book(client, people, places)
    await client.post("/notifications/read-all", headers=people["director_h"])
    result = await notification_emails.run_once(session_factory, sender, now=_later(16))
    assert result.emails_sent == 0 and sender.sent == []


async def test_immediate_types_email_even_when_active(
    client: AsyncClient,
    people: dict[str, Any],
    make_pro: MakePro,
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    pro = await make_pro("Musa", "08060000001")
    await client.post(
        f"/manage/professionals/{pro['id']}/suspend",
        json={"reason": "Licence under review"},
        headers=people["director_h"],
    )
    async with session_factory() as db:
        pro_user_id = await db.scalar(
            select(Notification.recipient_id).where(Notification.type == "professional.suspended")
        )
    await _set_seen(session_factory, pro_user_id, _later(1))
    sender = ConsoleEmailSender()
    result = await notification_emails.run_once(session_factory, sender, now=_later(1))
    assert result.emails_sent == 1
    assert sender.sent[0].subject == "Your account has been suspended"


class _FailingSender:
    async def send(self, message: EmailMessage) -> None:
        raise smtplib.SMTPException("provider down")


async def test_failed_emails_are_retried_then_given_up(
    client: AsyncClient,
    people: dict[str, Any],
    places: dict[str, Any],
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    await _book(client, people, places)
    now = _later(16)
    first = await notification_emails.run_once(session_factory, _FailingSender(), now=now)
    assert first.failed == 1
    (notification,) = await _all(session_factory)
    assert notification.email_attempts == 1 and notification.email_due_at is not None

    for minutes in range(1, notification_emails.MAX_ATTEMPTS + 1):
        await notification_emails.run_once(
            session_factory, _FailingSender(), now=now + timedelta(hours=minutes)
        )
    (notification,) = await _all(session_factory)
    assert notification.email_attempts == notification_emails.MAX_ATTEMPTS
    assert notification.email_due_at is None  # given up
    assert notification.read_at is None  # still in the app


# --------------------------------------------------------------------------- follow-up reminders


async def test_follow_up_reminders(
    client: AsyncClient,
    people: dict[str, Any],
    paid: dict[str, Any],
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    await _confirm(client, people, paid["booking"]["id"])
    await _submit(client, paid)
    today = date.today()
    async with session_factory() as db:
        for due in (today, today - timedelta(days=1), today + timedelta(days=3)):
            db.add(
                FollowUp(
                    booking_id=uuid.UUID(paid["booking"]["id"]),
                    due_on=due,
                    purpose="Check in",
                    status=FollowUpStatus.PENDING,
                )
            )
        await db.commit()

    assert await follow_up_reminders.run_once(session_factory, today=today) == 2
    reminders = [
        n for n in await _inbox(client, people["director_h"]) if n["type"] == "follow_up.due"
    ]
    assert [n["title"] for n in reminders] == ["2 follow-ups due"]
    assert await follow_up_reminders.run_once(session_factory, today=today) == 0  # once only


# --------------------------------------------------------------------------- email senders


def test_smtp_settings_need_a_host() -> None:
    with pytest.raises(ValueError, match="SMTP_HOST"):
        Settings(email_backend="smtp", _env_file=None)


def test_smtp_sender_uses_starttls_and_login(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[str] = []

    class FakeSMTP:
        def __init__(self, host: str, port: int, timeout: float) -> None:
            calls.append(f"connect {host}:{port}")

        def __enter__(self) -> "FakeSMTP":
            return self

        def __exit__(self, *exc: object) -> None:
            calls.append("quit")

        def starttls(self, context: object) -> None:
            calls.append("starttls")

        def login(self, user: str, password: str) -> None:
            calls.append(f"login {user}")

        def send_message(self, message: Any) -> None:
            calls.append(f"send {message['To']} {message['Subject']}")
            assert message.get_content_type() == "multipart/alternative"

    monkeypatch.setattr(smtplib, "SMTP", FakeSMTP)
    sender = SmtpEmailSender(
        host="smtp.resend.com", port=587, sender="Crediblis <no-reply@crediblis.com>",
        username="resend", password="re_test",
    )  # fmt: skip
    sender._send_blocking(
        sender._build(EmailMessage(to="a@example.com", subject="Hi", text="Hi", html="<p>Hi</p>"))
    )
    assert calls == [
        "connect smtp.resend.com:587",
        "starttls",
        "login resend",
        "send a@example.com Hi",
        "quit",
    ]
