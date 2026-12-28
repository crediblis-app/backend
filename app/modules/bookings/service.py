"""Bookings and referrals.

Flow: a patient books -> an admin with access to the booking's state sets the fee and refers
it to an approved professional (any state) -> the professional accepts or declines. A decline
or withdrawal puts the booking back in the queue. Payment, consultation and case notes
follow in later modules.
"""

import secrets
import uuid
from datetime import UTC, datetime

from sqlalchemy import or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import BadRequestError, ConflictError, ForbiddenError, NotFoundError
from app.core.pagination import paginate
from app.modules.access import service as access_service
from app.modules.audit import service as audit
from app.modules.audit.models import AuditAction
from app.modules.bookings.models import (
    CANCELLABLE_STATUSES,
    Booking,
    BookingStatus,
    Referral,
    ReferralStatus,
)
from app.modules.bookings.schemas import (
    BookingCreate,
    CandidateQuery,
    PatientBookingQuery,
    ReferralQuery,
    ReferRequest,
    StaffBookingQuery,
)
from app.modules.catalog.models import Service
from app.modules.locations.models import LGA
from app.modules.notifications import service as notifications
from app.modules.notifications.types import NotificationType as N
from app.modules.professionals import service as professionals_service
from app.modules.professionals.models import ProfessionalProfile, ProfessionalStatus
from app.modules.users.models import User

_REFERENCE_ALPHABET = "23456789ABCDEFGHJKMNPQRSTUVWXYZ"
_REFERENCE_ATTEMPTS = 5


def _now() -> datetime:
    return datetime.now(UTC)


def _new_reference() -> str:
    return "CR-" + "".join(secrets.choice(_REFERENCE_ALPHABET) for _ in range(6))


async def _unique_reference(db: AsyncSession) -> str:
    for _ in range(_REFERENCE_ATTEMPTS):
        reference = _new_reference()
        if await db.scalar(select(Booking.id).where(Booking.reference == reference)) is None:
            return reference
    raise ConflictError("Could not allocate a booking reference, please try again")


async def _reload(db: AsyncSession, booking_id: uuid.UUID) -> Booking:
    booking = await db.get(Booking, booking_id, populate_existing=True)
    if booking is None:
        raise NotFoundError("Booking not found")
    await db.refresh(booking, ["referrals"])
    return booking


# --------------------------------------------------------------------------- patients


async def create_booking(db: AsyncSession, patient: User, data: BookingCreate) -> Booking:
    if not patient.email_verified:
        raise ForbiddenError(
            "Please verify your email address before booking",
            data={"reason": "email_not_verified"},
        )
    lga = await db.get(LGA, data.lga_id)
    if lga is None or lga.state_id != data.state_id:
        raise BadRequestError("Choose a valid state and LGA")
    if data.service_id is not None:
        service = await db.get(Service, data.service_id)
        if service is None or not service.is_active:
            raise BadRequestError("This service is not available")

    booking = Booking(
        reference=await _unique_reference(db),
        patient_id=patient.id,
        status=BookingStatus.PENDING,
        **data.model_dump(),
    )
    db.add(booking)
    await db.flush()
    audit.record(
        db,
        actor_id=patient.id,
        action=AuditAction.BOOKING_CREATED,
        entity_type="booking",
        entity_id=booking.id,
        details={"reference": booking.reference, "state_id": booking.state_id},
    )
    notifications.notify(
        db,
        await notifications.staff_for_state(db, booking.state_id),
        N.BOOKING_CREATED,
        f"New booking {booking.reference}",
        "A patient is waiting to be matched with a professional.",
        entity=("booking", booking.id),
    )
    await db.commit()
    return await _reload(db, booking.id)


async def list_my_bookings(
    db: AsyncSession, patient: User, params: PatientBookingQuery
) -> tuple[list[Booking], int]:
    query = (
        select(Booking)
        .where(Booking.patient_id == patient.id)
        .order_by(Booking.created_at.desc(), Booking.id)
    )
    if params.status is not None:
        query = query.where(Booking.status == params.status)
    return await paginate(db, query, params)


async def get_my_booking(db: AsyncSession, patient: User, booking_id: uuid.UUID) -> Booking:
    booking = await db.get(Booking, booking_id)
    if booking is None or booking.patient_id != patient.id:
        raise NotFoundError("Booking not found")
    return await _reload(db, booking.id)


# --------------------------------------------------------------------------- staff


async def list_for_staff(
    db: AsyncSession, staff: User, params: StaffBookingQuery
) -> tuple[list[Booking], int]:
    query = select(Booking).order_by(Booking.created_at.desc(), Booking.id)
    allowed = await access_service.accessible_state_ids(db, staff)
    if allowed is not None:  # admins: only bookings in their approved states
        query = query.where(Booking.state_id.in_(allowed))
    if params.status is not None:
        query = query.where(Booking.status == params.status)
    if params.state_id is not None:
        query = query.where(Booking.state_id == params.state_id)
    if params.service_id is not None:
        query = query.where(Booking.service_id == params.service_id)
    if params.q:
        term = params.q.strip()
        query = query.where(
            or_(
                Booking.reference.icontains(term, autoescape=True),
                Booking.full_name.icontains(term, autoescape=True),
                Booking.phone_number.icontains(term, autoescape=True),
            )
        )
    return await paginate(db, query, params)


async def get_for_staff(db: AsyncSession, staff: User, booking_id: uuid.UUID) -> Booking:
    booking = await _reload(db, booking_id)
    await access_service.ensure_state_access(db, staff, booking.state_id)
    return booking


async def list_candidates(
    db: AsyncSession, booking: Booking, params: CandidateQuery
) -> tuple[list[ProfessionalProfile], int]:
    """Professionals who can take this booking: approved, active, and not already declined it.
    Any state is allowed (cross-state referrals)."""
    declined = select(Referral.professional_id).where(
        Referral.booking_id == booking.id, Referral.status == ReferralStatus.DECLINED
    )
    query = (
        select(ProfessionalProfile)
        .join(User, User.id == ProfessionalProfile.user_id)
        .where(
            ProfessionalProfile.status == ProfessionalStatus.APPROVED,
            User.is_active.is_(True),
            ProfessionalProfile.id.not_in(declined),
        )
        .order_by(User.first_name, User.last_name, ProfessionalProfile.id)
    )
    if params.profession is not None:
        query = query.where(ProfessionalProfile.profession == params.profession)
    if params.state_id is not None:
        query = query.where(ProfessionalProfile.state_id == params.state_id)
    if params.q:
        term = params.q.strip()
        query = query.where(
            or_(
                User.first_name.icontains(term, autoescape=True),
                User.last_name.icontains(term, autoescape=True),
            )
        )
    return await paginate(db, query, params)


async def refer(db: AsyncSession, staff: User, booking: Booking, data: ReferRequest) -> Booking:
    if booking.status is not BookingStatus.PENDING:
        raise ConflictError("Only bookings waiting for a professional can be referred")
    professional = await professionals_service.get_operational(db, data.professional_id)
    if any(
        r.professional_id == professional.id and r.status is ReferralStatus.DECLINED
        for r in booking.referrals
    ):
        raise ConflictError("This professional has already declined this booking")

    referral = Referral(
        booking_id=booking.id,
        professional_id=professional.id,
        referred_by_id=staff.id,
        status=ReferralStatus.PENDING,
        note=data.note,
    )
    db.add(referral)
    booking.fee_kobo = data.fee_kobo
    booking.status = BookingStatus.REFERRED
    try:
        await db.flush()
    except IntegrityError as exc:
        await db.rollback()
        raise ConflictError("This booking has just been referred by someone else") from exc
    audit.record(
        db,
        actor_id=staff.id,
        action=AuditAction.BOOKING_REFERRED,
        entity_type="booking",
        entity_id=booking.id,
        details={
            "referral_id": str(referral.id),
            "professional_id": str(professional.id),
            "fee_kobo": data.fee_kobo,
            "cross_state": professional.state_id != booking.state_id,
        },
    )
    notifications.notify(
        db,
        [professional.user_id],
        N.REFERRAL_RECEIVED,
        f"New referral {booking.reference}",
        "Please accept or decline it.",
        entity=("referral", referral.id),
    )
    await db.commit()
    return await _reload(db, booking.id)


def _close_active_referral(booking: Booking, status: ReferralStatus, reason: str | None) -> None:
    active = booking.active_referral
    if active is not None:
        active.status = status
        active.response_reason = reason
        active.responded_at = _now()


async def withdraw_referral(
    db: AsyncSession, staff: User, booking: Booking, reason: str
) -> Booking:
    """Take the booking back from its professional and return it to the queue."""
    active = booking.active_referral
    if active is None or booking.status not in (
        BookingStatus.REFERRED,
        BookingStatus.AWAITING_PAYMENT,
    ):
        raise ConflictError("This booking has no referral to withdraw")
    _close_active_referral(booking, ReferralStatus.WITHDRAWN, reason)
    booking.status = BookingStatus.PENDING
    audit.record(
        db,
        actor_id=staff.id,
        action=AuditAction.REFERRAL_WITHDRAWN,
        entity_type="referral",
        entity_id=active.id,
        details={"booking_id": str(booking.id), "reason": reason},
    )
    notifications.notify(
        db,
        [active.professional.user_id],
        N.REFERRAL_WITHDRAWN,
        f"Referral {booking.reference} withdrawn",
        "Our team has reassigned this booking. No action is needed.",
        entity=("referral", active.id),
    )
    await db.commit()
    return await _reload(db, booking.id)


async def confirm_payment(
    db: AsyncSession, staff: User, booking: Booking, note: str | None
) -> Booking:
    """Payment is taken outside the platform for now; staff confirm it here."""
    if booking.status is not BookingStatus.AWAITING_PAYMENT:
        raise ConflictError("Only bookings awaiting payment can be marked as paid")
    booking.status = BookingStatus.PAID
    booking.payment_confirmed_by_id = staff.id
    booking.payment_confirmed_at = _now()
    booking.payment_note = note
    audit.record(
        db,
        actor_id=staff.id,
        action=AuditAction.BOOKING_PAYMENT_CONFIRMED,
        entity_type="booking",
        entity_id=booking.id,
        details={"fee_kobo": booking.fee_kobo, "note": note},
    )
    accepted = booking.active_referral
    if accepted is not None:
        notifications.notify(
            db,
            [accepted.professional.user_id],
            N.BOOKING_PAID,
            f"Booking {booking.reference} is paid",
            "You can go ahead with the consultation.",
            entity=("referral", accepted.id),
        )
    notifications.notify(
        db,
        [booking.patient_id],
        N.BOOKING_PAID,
        f"Payment confirmed for booking {booking.reference}",
        "Your professional will contact you to arrange the consultation.",
        entity=("booking", booking.id),
    )
    await db.commit()
    return await _reload(db, booking.id)


async def cancel(db: AsyncSession, actor: User, booking: Booking, reason: str | None) -> Booking:
    """Cancel a booking that hasn't been paid for. Used by the patient and by staff."""
    if booking.status not in CANCELLABLE_STATUSES:
        raise ConflictError("This booking can no longer be cancelled")
    active = booking.active_referral
    _close_active_referral(booking, ReferralStatus.WITHDRAWN, "Booking cancelled")
    booking.status = BookingStatus.CANCELLED
    booking.cancelled_by_id = actor.id
    booking.cancelled_at = _now()
    booking.cancellation_reason = reason
    audit.record(
        db,
        actor_id=actor.id,
        action=AuditAction.BOOKING_CANCELLED,
        entity_type="booking",
        entity_id=booking.id,
        details={"by_role": actor.role.value, "reason": reason},
    )
    if active is not None:
        notifications.notify(
            db,
            [active.professional.user_id],
            N.BOOKING_CANCELLED,
            f"Booking {booking.reference} was cancelled",
            "No action is needed.",
            entity=("referral", active.id),
        )
    others = (
        await notifications.staff_for_state(db, booking.state_id)
        if actor.id == booking.patient_id
        else [booking.patient_id]
    )
    notifications.notify(
        db,
        others,
        N.BOOKING_CANCELLED,
        f"Booking {booking.reference} was cancelled",
        entity=("booking", booking.id),
        exclude=actor.id,
    )
    await db.commit()
    return await _reload(db, booking.id)


# --------------------------------------------------------------------------- professionals


async def list_my_referrals(
    db: AsyncSession, profile: ProfessionalProfile, params: ReferralQuery
) -> tuple[list[Referral], int]:
    query = (
        select(Referral)
        .where(Referral.professional_id == profile.id)
        .order_by(Referral.created_at.desc(), Referral.id)
    )
    if params.status is not None:
        query = query.where(Referral.status == params.status)
    return await paginate(db, query, params)


async def get_my_referral(
    db: AsyncSession, profile: ProfessionalProfile, referral_id: uuid.UUID
) -> Referral:
    referral = await db.get(Referral, referral_id, populate_existing=True)
    if referral is None or referral.professional_id != profile.id:
        raise NotFoundError("Referral not found")
    return referral


def _ensure_pending(referral: Referral) -> None:
    if referral.status is not ReferralStatus.PENDING:
        raise ConflictError("This referral has already been answered or withdrawn")


async def accept(db: AsyncSession, profile: ProfessionalProfile, referral: Referral) -> Referral:
    _ensure_pending(referral)
    if not profile.is_operational:
        raise BadRequestError("Your account is not approved to take referrals")
    referral.status = ReferralStatus.ACCEPTED
    referral.responded_at = _now()
    referral.booking.status = BookingStatus.AWAITING_PAYMENT
    audit.record(
        db,
        actor_id=profile.user_id,
        action=AuditAction.REFERRAL_ACCEPTED,
        entity_type="referral",
        entity_id=referral.id,
        details={"booking_id": str(referral.booking_id)},
    )
    booking = referral.booking
    notifications.notify(
        db,
        [booking.patient_id],
        N.BOOKING_ACCEPTED,
        f"A professional has accepted booking {booking.reference}",
        "Next step: payment. Our team will contact you with the details.",
        entity=("booking", booking.id),
    )
    notifications.notify(
        db,
        await notifications.staff_for_state(db, booking.state_id),
        N.REFERRAL_ACCEPTED,
        f"Referral accepted for booking {booking.reference}",
        "The patient can now pay.",
        entity=("booking", booking.id),
    )
    await db.commit()
    return await get_my_referral(db, profile, referral.id)


async def decline(
    db: AsyncSession, profile: ProfessionalProfile, referral: Referral, reason: str
) -> Referral:
    _ensure_pending(referral)
    referral.status = ReferralStatus.DECLINED
    referral.response_reason = reason
    referral.responded_at = _now()
    referral.booking.status = BookingStatus.PENDING
    audit.record(
        db,
        actor_id=profile.user_id,
        action=AuditAction.REFERRAL_DECLINED,
        entity_type="referral",
        entity_id=referral.id,
        details={"booking_id": str(referral.booking_id), "reason": reason},
    )
    notifications.notify(
        db,
        await notifications.staff_for_state(db, referral.booking.state_id),
        N.REFERRAL_DECLINED,
        f"Referral declined for booking {referral.booking.reference}",
        "Please refer the booking to another professional.",
        entity=("booking", referral.booking_id),
    )
    await db.commit()
    return await get_my_referral(db, profile, referral.id)
