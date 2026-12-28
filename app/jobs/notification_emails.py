"""Send fallback emails for notifications that are still unread.

A notification is emailed when its `email_due_at` has passed and it is still unread.
Delayed types are skipped if the user has been active in the app since it was created
(they've seen the badge). Several notifications for one person become one email. Rows are
claimed with FOR UPDATE SKIP LOCKED, so overlapping runs never send the same email twice.
"""

import html
import logging
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from sqlalchemy import ColumnElement, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import settings
from app.core.email import EmailMessage, EmailSender
from app.modules.notifications.models import Notification
from app.modules.notifications.types import EMAIL_POLICY, EmailPolicy, NotificationType
from app.modules.users.models import User

logger = logging.getLogger(__name__)

MAX_ATTEMPTS = 5
RETRY_STEP = timedelta(minutes=5)


@dataclass
class RunResult:
    emails_sent: int = 0
    notifications_emailed: int = 0
    skipped: int = 0
    failed: int = 0


def _aware(value: datetime) -> datetime:
    return value if value.tzinfo else value.replace(tzinfo=UTC)  # SQLite returns naive


def _due(now: datetime) -> ColumnElement[bool]:
    return (
        Notification.email_due_at.is_not(None)
        & (Notification.email_due_at <= now)
        & Notification.emailed_at.is_(None)
        & Notification.read_at.is_(None)
    )


def _policy(notification: Notification) -> EmailPolicy:
    try:
        return EMAIL_POLICY[NotificationType(notification.type)]
    except ValueError:  # a type that no longer exists
        return EmailPolicy.DELAYED


def _seen_since(user: User, notification: Notification) -> bool:
    return user.last_seen_at is not None and _aware(user.last_seen_at) >= _aware(
        notification.created_at
    )


def compose(user: User, notifications: list[Notification]) -> EmailMessage:
    """One email for one or more notifications. Titles and bodies never hold clinical data."""
    many = len(notifications) > 1
    subject = (
        f"You have {len(notifications)} new updates on Crediblis"
        if many
        else notifications[0].title
    )
    lines = [f"Hello {user.first_name},", ""]
    if many:
        lines += ["Here is what's new:", ""]
    for n in notifications:
        lines.append(f"- {n.title}")
        if n.body:
            lines.append(f"  {n.body}")
    lines += [
        "",
        f"Sign in to see the details: {settings.frontend_url}",
        "",
        "Crediblis",
        "You're receiving this because you have unread notifications on Crediblis.",
    ]
    items = "".join(
        f"<li><strong>{html.escape(n.title)}</strong>"
        + (f"<br>{html.escape(n.body)}" if n.body else "")
        + "</li>"
        for n in notifications
    )
    url = html.escape(settings.frontend_url, quote=True)
    body_html = (
        f"<p>Hello {html.escape(user.first_name)},</p>"
        + ("<p>Here is what's new:</p>" if many else "")
        + f"<ul>{items}</ul>"
        + f'<p><a href="{url}">Sign in to see the details</a></p>'
        + '<p style="color:#666;font-size:12px">You\'re receiving this because you have '
        + "unread notifications on Crediblis.</p>"
    )
    return EmailMessage(to=user.email, subject=subject, text="\n".join(lines), html=body_html)


async def _process_recipient(
    db: AsyncSession, sender: EmailSender, recipient_id: uuid.UUID, now: datetime, result: RunResult
) -> None:
    rows = list(
        await db.scalars(
            select(Notification)
            .where(Notification.recipient_id == recipient_id, _due(now))
            .order_by(Notification.created_at, Notification.id)
            .with_for_update(skip_locked=True)
        )
    )
    if not rows:
        return  # another run has them
    user = await db.get(User, recipient_id)

    to_send: list[Notification] = []
    for notification in rows:
        skip = (
            user is None
            or not user.is_active
            or (_policy(notification) is EmailPolicy.DELAYED and _seen_since(user, notification))
        )
        if skip:
            notification.email_due_at = None
            result.skipped += 1
        else:
            to_send.append(notification)

    if to_send and user is not None:
        try:
            await sender.send(compose(user, to_send))
        except Exception:
            logger.exception("Notification email to user %s failed", recipient_id)
            result.failed += len(to_send)
            for notification in to_send:
                notification.email_attempts += 1
                notification.email_due_at = (
                    None
                    if notification.email_attempts >= MAX_ATTEMPTS
                    else now + RETRY_STEP * notification.email_attempts
                )
        else:
            result.emails_sent += 1
            result.notifications_emailed += len(to_send)
            for notification in to_send:
                notification.emailed_at = now
    await db.commit()


async def run_once(
    session_factory: async_sessionmaker[AsyncSession],
    sender: EmailSender,
    *,
    now: datetime | None = None,
) -> RunResult:
    now = now or datetime.now(UTC)
    result = RunResult()
    async with session_factory() as db:
        recipients = list(
            await db.scalars(select(Notification.recipient_id).where(_due(now)).distinct())
        )
    for recipient_id in recipients:
        # One transaction per person: a failure for one never holds up the others.
        async with session_factory() as db:
            await _process_recipient(db, sender, recipient_id, now, result)
    return result
