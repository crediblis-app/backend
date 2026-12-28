"""In-app notifications, plus the queue for fallback emails.

Other modules call `notify(...)` inside their own transaction, so a notification exists only
if the change it describes was saved. Emails are sent later by
`app.jobs.notification_emails`; a failing email provider never breaks a request.
"""

import uuid
from collections.abc import Iterable
from datetime import UTC, datetime, timedelta

from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.exceptions import NotFoundError
from app.core.pagination import paginate
from app.modules.access.models import AdminStateAccess, StateAccessStatus
from app.modules.notifications.models import Notification
from app.modules.notifications.schemas import NotificationQuery
from app.modules.notifications.types import EMAIL_POLICY, EmailPolicy, NotificationType
from app.modules.users.models import User, UserRole


def _email_due(kind: NotificationType, now: datetime) -> datetime | None:
    policy = EMAIL_POLICY[kind]
    if policy is EmailPolicy.IMMEDIATE:
        return now
    if policy is EmailPolicy.DELAYED:
        return now + timedelta(minutes=settings.notification_email_delay_minutes)
    return None


def notify(
    db: AsyncSession,
    recipients: Iterable[uuid.UUID],
    kind: NotificationType,
    title: str,
    body: str | None = None,
    *,
    entity: tuple[str, uuid.UUID | str] | None = None,
    exclude: uuid.UUID | None = None,
) -> None:
    """Queue a notification for each recipient in the current transaction (no commit).

    `exclude` skips the person who caused the event (no notifying yourself).
    Never put patient names or clinical details in `title` or `body`: they go into emails.
    """
    now = datetime.now(UTC)
    entity_type, entity_id = (entity[0], str(entity[1])) if entity else (None, None)
    for recipient_id in dict.fromkeys(recipients):  # de-duplicate, keep order
        if recipient_id == exclude:
            continue
        db.add(
            Notification(
                recipient_id=recipient_id,
                type=kind.value,
                title=title,
                body=body,
                entity_type=entity_type,
                entity_id=entity_id,
                email_due_at=_email_due(kind, now),
            )
        )


async def staff_for_state(
    db: AsyncSession, state_id: int, *, clinical: bool = False
) -> list[uuid.UUID]:
    """Admins approved for the state (with clinical access if `clinical`). If there are none,
    the Director(s) instead, so nothing goes unseen."""
    query = (
        select(User.id)
        .join(AdminStateAccess, AdminStateAccess.admin_id == User.id)
        .where(
            AdminStateAccess.state_id == state_id,
            AdminStateAccess.status == StateAccessStatus.APPROVED,
            User.role == UserRole.ADMIN,
            User.is_active.is_(True),
        )
    )
    if clinical:
        query = query.where(User.can_view_clinical_records.is_(True))
    admins = list(await db.scalars(query))
    if admins:
        return admins
    directors = await db.scalars(
        select(User.id).where(User.role == UserRole.DIRECTOR, User.is_active.is_(True))
    )
    return list(directors)


# --------------------------------------------------------------------------- the user's inbox


async def list_mine(
    db: AsyncSession, user: User, params: NotificationQuery
) -> tuple[list[Notification], int]:
    query = (
        select(Notification)
        .where(Notification.recipient_id == user.id)
        .order_by(Notification.created_at.desc(), Notification.id)
    )
    if params.unread is True:
        query = query.where(Notification.read_at.is_(None))
    elif params.unread is False:
        query = query.where(Notification.read_at.is_not(None))
    return await paginate(db, query, params)


async def unread_count(db: AsyncSession, user: User) -> int:
    count = await db.scalar(
        select(func.count())
        .select_from(Notification)
        .where(Notification.recipient_id == user.id, Notification.read_at.is_(None))
    )
    return count or 0


async def mark_read(db: AsyncSession, user: User, notification_id: uuid.UUID) -> Notification:
    notification = await db.get(Notification, notification_id)
    if notification is None or notification.recipient_id != user.id:
        raise NotFoundError("Notification not found")
    if notification.read_at is None:
        notification.read_at = datetime.now(UTC)
        await db.commit()
    return notification


async def mark_all_read(db: AsyncSession, user: User) -> int:
    result = await db.execute(
        update(Notification)
        .where(Notification.recipient_id == user.id, Notification.read_at.is_(None))
        .values(read_at=datetime.now(UTC))
    )
    await db.commit()
    return int(result.rowcount or 0)  # type: ignore[attr-defined]
