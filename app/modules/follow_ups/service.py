"""Follow-ups: post-consultation check-ins that staff schedule and close.

Created by staff, or automatically when a professional recommends one in the case note.
Visible to staff with access to the booking's state.
"""

import uuid
from datetime import UTC, date, datetime

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.clock import local_today
from app.core.exceptions import BadRequestError, ConflictError, NotFoundError
from app.core.pagination import paginate
from app.modules.access import service as access_service
from app.modules.audit import service as audit
from app.modules.audit.models import AuditAction
from app.modules.bookings.models import Booking, BookingStatus
from app.modules.follow_ups.models import FollowUp, FollowUpStatus
from app.modules.follow_ups.schemas import FollowUpCreate, FollowUpQuery, FollowUpUpdate
from app.modules.users.models import User


def _today() -> date:
    return local_today()


def _check_due(due_on: date) -> None:
    if due_on < _today():
        raise BadRequestError("A follow-up can't be due in the past")


def schedule(
    db: AsyncSession, booking: Booking, *, due_on: date, purpose: str, actor_id: uuid.UUID | None
) -> FollowUp:
    """Add a follow-up to the current transaction (the caller commits)."""
    follow_up = FollowUp(
        booking_id=booking.id,
        due_on=due_on,
        purpose=purpose,
        status=FollowUpStatus.PENDING,
        created_by_id=actor_id,
    )
    db.add(follow_up)
    return follow_up


async def _reload(db: AsyncSession, follow_up_id: uuid.UUID) -> FollowUp:
    follow_up = await db.get(FollowUp, follow_up_id, populate_existing=True)
    if follow_up is None:
        raise NotFoundError("Follow-up not found")
    return follow_up


async def create(db: AsyncSession, staff: User, booking: Booking, data: FollowUpCreate) -> FollowUp:
    if booking.status is not BookingStatus.COMPLETED:
        raise ConflictError("Follow-ups can be scheduled once the consultation is completed")
    _check_due(data.due_on)
    follow_up = schedule(db, booking, due_on=data.due_on, purpose=data.purpose, actor_id=staff.id)
    await db.flush()
    audit.record(
        db,
        actor_id=staff.id,
        action=AuditAction.FOLLOW_UP_CREATED,
        entity_type="follow_up",
        entity_id=follow_up.id,
        details={"booking_id": str(booking.id), "due_on": data.due_on.isoformat()},
    )
    await db.commit()
    return await _reload(db, follow_up.id)


async def list_for_staff(
    db: AsyncSession, staff: User, params: FollowUpQuery
) -> tuple[list[FollowUp], int]:
    query = (
        select(FollowUp)
        .join(Booking, Booking.id == FollowUp.booking_id)
        .order_by(FollowUp.due_on, FollowUp.created_at, FollowUp.id)
    )
    allowed = await access_service.accessible_state_ids(db, staff)
    if allowed is not None:
        query = query.where(Booking.state_id.in_(allowed))
    if params.status is not None:
        query = query.where(FollowUp.status == params.status)
    if params.state_id is not None:
        query = query.where(Booking.state_id == params.state_id)
    if params.booking_id is not None:
        query = query.where(FollowUp.booking_id == params.booking_id)
    if params.due_before is not None:
        query = query.where(FollowUp.due_on <= params.due_before)
    if params.overdue is not None:
        overdue = (FollowUp.status == FollowUpStatus.PENDING) & (FollowUp.due_on < _today())
        query = query.where(overdue if params.overdue else ~overdue)
    return await paginate(db, query, params)


async def get_for_staff(db: AsyncSession, staff: User, follow_up_id: uuid.UUID) -> FollowUp:
    follow_up = await _reload(db, follow_up_id)
    await access_service.ensure_state_access(db, staff, follow_up.booking.state_id)
    return follow_up


def _ensure_pending(follow_up: FollowUp) -> None:
    if follow_up.status is not FollowUpStatus.PENDING:
        raise ConflictError("This follow-up is already closed")


async def update(
    db: AsyncSession, staff: User, follow_up: FollowUp, data: FollowUpUpdate
) -> FollowUp:
    _ensure_pending(follow_up)
    changes = data.model_dump(exclude_unset=True, exclude_none=True)
    if not changes:
        raise BadRequestError("Nothing to update")
    if "due_on" in changes:
        _check_due(changes["due_on"])
        follow_up.reminded_at = None  # remind again on the new date
    for field, value in changes.items():
        setattr(follow_up, field, value)
    audit.record(
        db,
        actor_id=staff.id,
        action=AuditAction.FOLLOW_UP_UPDATED,
        entity_type="follow_up",
        entity_id=follow_up.id,
        details={k: str(v) for k, v in changes.items()},
    )
    await db.commit()
    return await _reload(db, follow_up.id)


async def _close(
    db: AsyncSession,
    staff: User,
    follow_up: FollowUp,
    status: FollowUpStatus,
    outcome: str,
    action: AuditAction,
) -> FollowUp:
    _ensure_pending(follow_up)
    follow_up.status = status
    follow_up.outcome = outcome
    follow_up.closed_by_id = staff.id
    follow_up.closed_at = datetime.now(UTC)
    audit.record(
        db,
        actor_id=staff.id,
        action=action,
        entity_type="follow_up",
        entity_id=follow_up.id,
        details={"booking_id": str(follow_up.booking_id)},
    )
    await db.commit()
    return await _reload(db, follow_up.id)


async def complete(db: AsyncSession, staff: User, follow_up: FollowUp, outcome: str) -> FollowUp:
    return await _close(
        db, staff, follow_up, FollowUpStatus.COMPLETED, outcome, AuditAction.FOLLOW_UP_COMPLETED
    )


async def cancel(db: AsyncSession, staff: User, follow_up: FollowUp, reason: str) -> FollowUp:
    return await _close(
        db, staff, follow_up, FollowUpStatus.CANCELLED, reason, AuditAction.FOLLOW_UP_CANCELLED
    )
