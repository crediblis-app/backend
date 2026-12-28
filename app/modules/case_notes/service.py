"""Case notes: the professional's clinical record of a consultation.

A professional submits one per paid booking they accepted, which completes the booking.
Staff with clinical-records permission (and access to the booking's state) review it, or
return it for changes. Clinical content is never shown to other staff or to the patient.
"""

import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import BadRequestError, ConflictError, NotFoundError
from app.core.pagination import paginate
from app.modules.access import service as access_service
from app.modules.audit import service as audit
from app.modules.audit.models import AuditAction
from app.modules.bookings.models import Booking, BookingStatus, Referral, ReferralStatus
from app.modules.case_notes.models import CaseNote, CaseNoteStatus
from app.modules.case_notes.schemas import CaseNoteCreate, CaseNoteQuery, CaseNoteUpdate
from app.modules.follow_ups import service as follow_ups_service
from app.modules.notifications import service as notifications
from app.modules.notifications.types import NotificationType as N
from app.modules.payouts import service as payouts_service
from app.modules.professionals.models import ProfessionalProfile
from app.modules.users.models import User

_CLOCK_SKEW = timedelta(minutes=5)


def _now() -> datetime:
    return datetime.now(UTC)


def _check_consulted_at(consulted_at: datetime, booking: Booking) -> None:
    if consulted_at > _now() + _CLOCK_SKEW:
        raise BadRequestError("The consultation time can't be in the future")
    if consulted_at < booking.created_at.replace(tzinfo=booking.created_at.tzinfo or UTC):
        raise BadRequestError("The consultation can't be before the booking was made")


async def _reload(db: AsyncSession, note_id: uuid.UUID) -> CaseNote:
    note = await db.get(CaseNote, note_id, populate_existing=True)
    if note is None:
        raise NotFoundError("Case note not found")
    return note


# --------------------------------------------------------------------------- professionals


async def submit(
    db: AsyncSession, profile: ProfessionalProfile, referral: Referral, data: CaseNoteCreate
) -> CaseNote:
    booking = referral.booking
    if referral.status is not ReferralStatus.ACCEPTED:
        raise ConflictError("You can only write case notes for referrals you accepted")
    if booking.status is BookingStatus.COMPLETED:
        raise ConflictError("A case note has already been submitted for this booking")
    if booking.status is not BookingStatus.PAID:
        raise ConflictError("The booking must be paid before the consultation is recorded")
    _check_consulted_at(data.consulted_at, booking)

    fields = data.model_dump(exclude={"follow_up_reason"})
    note = CaseNote(
        booking_id=booking.id,
        professional_id=profile.id,
        status=CaseNoteStatus.SUBMITTED,
        submitted_at=_now(),
        **fields,
    )
    db.add(note)
    booking.status = BookingStatus.COMPLETED
    payouts_service.record_earning(db, booking, profile.id)
    try:
        await db.flush()
    except IntegrityError as exc:
        await db.rollback()
        raise ConflictError("A case note has already been submitted for this booking") from exc

    if data.follow_up_in_days is not None:
        follow_up = follow_ups_service.schedule(
            db,
            booking,
            due_on=(data.consulted_at + timedelta(days=data.follow_up_in_days)).date(),
            purpose=data.follow_up_reason or "Follow-up recommended by the professional",
            actor_id=profile.user_id,
        )
        await db.flush()
        audit.record(
            db,
            actor_id=profile.user_id,
            action=AuditAction.FOLLOW_UP_CREATED,
            entity_type="follow_up",
            entity_id=follow_up.id,
            details={"booking_id": str(booking.id), "from_case_note": str(note.id)},
        )
    audit.record(
        db,
        actor_id=profile.user_id,
        action=AuditAction.CASE_NOTE_SUBMITTED,
        entity_type="case_note",
        entity_id=note.id,
        details={"booking_id": str(booking.id)},
    )
    await _notify_reviewers(db, booking, "Case note submitted")
    await db.commit()
    return await _reload(db, note.id)


async def _notify_reviewers(db: AsyncSession, booking: Booking, title: str) -> None:
    notifications.notify(
        db,
        await notifications.staff_for_state(db, booking.state_id, clinical=True),
        N.CASE_NOTE_SUBMITTED,
        f"{title} for booking {booking.reference}",
        "It is waiting for review.",
        entity=("booking", booking.id),
    )


async def get_mine(db: AsyncSession, profile: ProfessionalProfile, referral: Referral) -> CaseNote:
    note = await db.scalar(
        select(CaseNote).where(
            CaseNote.booking_id == referral.booking_id, CaseNote.professional_id == profile.id
        )
    )
    if note is None:
        raise NotFoundError("No case note for this referral yet")
    return note


async def amend(
    db: AsyncSession, profile: ProfessionalProfile, note: CaseNote, data: CaseNoteUpdate
) -> CaseNote:
    if note.status is not CaseNoteStatus.RETURNED:
        raise ConflictError("Case notes can only be changed after a reviewer returns them")
    changes = data.model_dump(exclude_unset=True, exclude_none=True)
    if not changes:
        raise BadRequestError("Nothing to update")
    if "consulted_at" in changes:
        _check_consulted_at(changes["consulted_at"], note.booking)
    for field, value in changes.items():
        setattr(note, field, value)
    note.status = CaseNoteStatus.SUBMITTED
    note.submitted_at = _now()
    audit.record(
        db,
        actor_id=profile.user_id,
        action=AuditAction.CASE_NOTE_UPDATED,
        entity_type="case_note",
        entity_id=note.id,
        details={"fields": sorted(changes)},  # names only: no clinical content in the log
    )
    await _notify_reviewers(db, note.booking, "Case note resubmitted")
    await db.commit()
    return await _reload(db, note.id)


# --------------------------------------------------------------------------- staff


async def list_for_staff(
    db: AsyncSession, staff: User, params: CaseNoteQuery
) -> tuple[list[CaseNote], int]:
    access_service.ensure_clinical_access(staff)
    query = (
        select(CaseNote)
        .join(Booking, Booking.id == CaseNote.booking_id)
        .order_by(CaseNote.submitted_at.desc(), CaseNote.id)
    )
    allowed = await access_service.accessible_state_ids(db, staff)
    if allowed is not None:
        query = query.where(Booking.state_id.in_(allowed))
    if params.status is not None:
        query = query.where(CaseNote.status == params.status)
    if params.state_id is not None:
        query = query.where(Booking.state_id == params.state_id)
    if params.booking_id is not None:
        query = query.where(CaseNote.booking_id == params.booking_id)
    if params.professional_id is not None:
        query = query.where(CaseNote.professional_id == params.professional_id)
    return await paginate(db, query, params)


async def _get_for_staff(db: AsyncSession, staff: User, note_id: uuid.UUID) -> CaseNote:
    access_service.ensure_clinical_access(staff)
    note = await _reload(db, note_id)
    await access_service.ensure_state_access(db, staff, note.booking.state_id)
    return note


async def view_for_staff(db: AsyncSession, staff: User, note_id: uuid.UUID) -> CaseNote:
    """Open a case note in full. Every staff view is audited."""
    note = await _get_for_staff(db, staff, note_id)
    audit.record(
        db,
        actor_id=staff.id,
        action=AuditAction.CASE_NOTE_VIEWED,
        entity_type="case_note",
        entity_id=note.id,
        details={"booking_id": str(note.booking_id)},
    )
    await db.commit()
    return note


async def _decide(
    db: AsyncSession,
    staff: User,
    note_id: uuid.UUID,
    status: CaseNoteStatus,
    comment: str | None,
    action: AuditAction,
) -> CaseNote:
    note = await _get_for_staff(db, staff, note_id)
    if note.status is not CaseNoteStatus.SUBMITTED:
        raise ConflictError("Only submitted case notes can be reviewed")
    note.status = status
    note.review_comment = comment
    note.reviewed_by_id = staff.id
    note.reviewed_at = _now()
    audit.record(
        db,
        actor_id=staff.id,
        action=action,
        entity_type="case_note",
        entity_id=note.id,
        details={"booking_id": str(note.booking_id)},
    )
    referral = note.booking.active_referral
    returned = status is CaseNoteStatus.RETURNED
    notifications.notify(
        db,
        [note.professional.user_id],
        N.CASE_NOTE_RETURNED if returned else N.CASE_NOTE_REVIEWED,
        f"Case note for booking {note.booking.reference} "
        + ("needs changes" if returned else "was reviewed"),
        "Please see the reviewer's comment and resubmit." if returned else None,
        entity=("referral", referral.id) if referral else ("booking", note.booking_id),
    )
    await db.commit()
    return await _reload(db, note.id)


async def review(
    db: AsyncSession, staff: User, note_id: uuid.UUID, comment: str | None
) -> CaseNote:
    return await _decide(
        db, staff, note_id, CaseNoteStatus.REVIEWED, comment, AuditAction.CASE_NOTE_REVIEWED
    )


async def return_for_changes(
    db: AsyncSession, staff: User, note_id: uuid.UUID, comment: str
) -> CaseNote:
    return await _decide(
        db, staff, note_id, CaseNoteStatus.RETURNED, comment, AuditAction.CASE_NOTE_RETURNED
    )
