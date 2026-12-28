"""Outbox for account emails: queue in the transaction, deliver after commit, retry on failure."""

import logging
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from fastapi import BackgroundTasks
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.email import EmailMessage, EmailSender
from app.modules.outbox.models import OutboundEmail

logger = logging.getLogger(__name__)

MAX_ATTEMPTS = 5
RETRY_STEP = timedelta(minutes=2)
KEEP_SENT_FOR = timedelta(days=3)


def queue(db: AsyncSession, kind: str, message: EmailMessage) -> OutboundEmail:
    """Add an email to the current transaction (the caller commits)."""
    email = OutboundEmail(
        kind=kind,
        to=message.to,
        subject=message.subject,
        text=message.text,
        html=message.html,
        send_after=datetime.now(UTC),
    )
    db.add(email)
    return email


def deliver_soon(
    tasks: BackgroundTasks,
    session_factory: async_sessionmaker[AsyncSession],
    sender: EmailSender,
    emails: Sequence[OutboundEmail],
) -> None:
    """Send these right after the response. Call after commit. Failures are retried later."""
    ids = [email.id for email in emails]
    if ids:
        tasks.add_task(deliver, session_factory, sender, ids)


@dataclass
class DeliveryResult:
    sent: int = 0
    failed: int = 0


async def deliver(
    session_factory: async_sessionmaker[AsyncSession],
    sender: EmailSender,
    ids: Sequence[uuid.UUID] | None = None,
    *,
    now: datetime | None = None,
    batch: int = 100,
) -> DeliveryResult:
    """Send the given emails, or every one that is due. Safe to run concurrently: each email
    is claimed (FOR UPDATE SKIP LOCKED), sent and committed in its own transaction."""
    now = now or datetime.now(UTC)
    result = DeliveryResult()
    tried: set[uuid.UUID] = set()
    for _ in range(batch):
        async with session_factory() as db:
            query = (
                select(OutboundEmail)
                .where(
                    OutboundEmail.sent_at.is_(None),
                    OutboundEmail.send_after.is_not(None),
                    OutboundEmail.send_after <= now,
                )
                .order_by(OutboundEmail.created_at, OutboundEmail.id)
                .limit(1)
                .with_for_update(skip_locked=True)
            )
            if ids is not None:
                query = query.where(OutboundEmail.id.in_(ids))
            if tried:
                query = query.where(OutboundEmail.id.not_in(tried))
            email = await db.scalar(query)
            if email is None:
                return result
            tried.add(email.id)
            try:
                await sender.send(
                    EmailMessage(
                        to=email.to, subject=email.subject, text=email.text, html=email.html
                    )
                )
            except Exception as exc:
                logger.exception("Sending %s email %s failed", email.kind, email.id)
                result.failed += 1
                email.attempts += 1
                email.last_error = str(exc)[:300]
                email.send_after = (
                    None if email.attempts >= MAX_ATTEMPTS else now + RETRY_STEP * email.attempts
                )
            else:
                result.sent += 1
                email.sent_at = now
                email.last_error = None
            await db.commit()
    return result


async def purge_sent(session_factory: async_sessionmaker[AsyncSession]) -> int:
    """Delete sent (or abandoned) emails after a few days: they contain sign-in links."""
    cutoff = datetime.now(UTC) - KEEP_SENT_FOR
    async with session_factory() as db:
        result = await db.execute(
            delete(OutboundEmail).where(
                OutboundEmail.created_at < cutoff,
                (OutboundEmail.sent_at.is_not(None)) | (OutboundEmail.send_after.is_(None)),
            )
        )
        await db.commit()
    return int(result.rowcount or 0)  # type: ignore[attr-defined]
