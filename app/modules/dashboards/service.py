"""Dashboards: read-only summaries for each role, built from grouped queries.

Director: platform-wide statistics for a period (the Director's generated reports).
Admin: the work waiting in the admin's states. Professional and patient: their own items.
"""

from collections import Counter
from datetime import UTC, date, datetime, timedelta
from typing import Any

from sqlalchemy import ColumnElement, Select, exists, func, select, true
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.clock import day_bounds_utc, local_date, local_today
from app.core.config import settings
from app.modules.access import service as access_service
from app.modules.access.models import AdminStateAccess, StateAccessStatus
from app.modules.bookings.models import Booking, BookingStatus, Referral, ReferralStatus
from app.modules.case_notes.models import CaseNote, CaseNoteStatus
from app.modules.dashboards.schemas import (
    AdminDashboard,
    BookingStats,
    CareStats,
    DailyCount,
    DirectorDashboard,
    EnquiryStats,
    MoneyStats,
    PatientDashboard,
    PeopleStats,
    Period,
    PeriodQuery,
    ProfessionalDashboard,
    ProfessionalStats,
    QueueItem,
    StateStats,
)
from app.modules.enquiries.models import Enquiry, EnquiryStatus
from app.modules.follow_ups.models import FollowUp, FollowUpStatus
from app.modules.locations.models import State
from app.modules.locations.schemas import StateRead
from app.modules.notifications import service as notifications_service
from app.modules.payouts import service as payouts_service
from app.modules.payouts.models import EarningStatus, Payout, PayoutStatus, ProfessionalEarning
from app.modules.payouts.schemas import PayoutRead
from app.modules.professionals.models import ProfessionalProfile, ProfessionalStatus
from app.modules.users.models import User, UserRole

_OPEN_ENQUIRIES = (EnquiryStatus.NEW, EnquiryStatus.IN_PROGRESS)
_IN_PROGRESS = (
    BookingStatus.PENDING,
    BookingStatus.REFERRED,
    BookingStatus.AWAITING_PAYMENT,
    BookingStatus.PAID,
)


async def _int(db: AsyncSession, statement: Select[Any]) -> int:
    return int(await db.scalar(statement) or 0)


def _in_states(column: Any, allowed: set[int] | None) -> ColumnElement[bool]:
    return true() if allowed is None else column.in_(allowed)


async def _queue(db: AsyncSession, oldest: Any, *where: Any, join: Any = None) -> QueueItem:
    query = select(func.count(), func.min(oldest))
    if join is not None:
        query = query.select_from(join)
    row = (await db.execute(query.where(*where))).one()
    return QueueItem(count=int(row[0] or 0), oldest_at=row[1])


# --------------------------------------------------------------------------- director


async def director(db: AsyncSession, params: PeriodQuery) -> DirectorDashboard:
    assert params.date_from and params.date_to  # noqa: S101 - filled in by the schema
    first, last = params.date_from, params.date_to
    start, end = day_bounds_utc(first, last)

    def during(column: Any) -> ColumnElement[bool]:
        result: ColumnElement[bool] = (column >= start) & (column < end)
        return result

    # Bookings made in the period, by current status and by state.
    by_state_status = (
        await db.execute(
            select(Booking.state_id, Booking.status, func.count())
            .where(during(Booking.created_at))
            .group_by(Booking.state_id, Booking.status)
        )
    ).all()
    by_status: Counter[str] = Counter()
    per_state: dict[int, Counter[str]] = {}
    for state_id, status, count in by_state_status:
        by_status[status.value] += count
        per_state.setdefault(state_id, Counter())[status.value] += count

    states = {
        s.id: s for s in await db.scalars(select(State).where(State.id.in_(per_state.keys())))
    }
    state_stats = sorted(
        (
            StateStats(
                state=StateRead.model_validate(states[state_id]),
                bookings=sum(counts.values()),
                completed=counts[BookingStatus.COMPLETED.value],
                cancelled=counts[BookingStatus.CANCELLED.value],
                in_progress=sum(counts[s.value] for s in _IN_PROGRESS),
            )
            for state_id, counts in per_state.items()
        ),
        key=lambda s: (-s.bookings, s.state.name),
    )

    # Per local day. Bucketed here so days follow APP_TIMEZONE on any database.
    days: Counter[date] = Counter(
        local_date(created)
        for created in await db.scalars(
            select(Booking.created_at).where(during(Booking.created_at))
        )
    )
    daily = [
        DailyCount(day=first + timedelta(days=i), count=days[first + timedelta(days=i)])
        for i in range((last - first).days + 1)
    ]

    professionals_by_status = {
        status.value: count
        for status, count in (
            await db.execute(
                select(ProfessionalProfile.status, func.count()).group_by(
                    ProfessionalProfile.status
                )
            )
        ).all()
    }
    approved_admin_exists = exists(
        select(AdminStateAccess.id)
        .join(User, User.id == AdminStateAccess.admin_id)
        .where(
            AdminStateAccess.state_id == State.id,
            AdminStateAccess.status == StateAccessStatus.APPROVED,
            User.is_active.is_(True),
        )
    )
    uncovered = await db.scalars(select(State).where(~approved_admin_exists).order_by(State.name))
    today = local_today()
    pending_follow_ups = FollowUp.status == FollowUpStatus.PENDING

    return DirectorDashboard(
        period=Period(date_from=first, date_to=last, timezone=settings.app_timezone),
        bookings=BookingStats(
            created=sum(by_status.values()),
            by_status=dict(by_status),
            consultations=await _int(db, select(func.count()).where(during(CaseNote.consulted_at))),
            daily=daily,
        ),
        states=state_stats,
        money=MoneyStats(
            fees_confirmed_kobo=await _int(
                db,
                select(func.sum(Booking.fee_kobo)).where(during(Booking.payment_confirmed_at)),
            ),
            earnings_accrued_kobo=await _int(
                db,
                select(func.sum(ProfessionalEarning.amount_kobo)).where(
                    during(ProfessionalEarning.created_at)
                ),
            ),
            payouts_kobo=await _int(
                db,
                select(func.sum(Payout.amount_kobo)).where(
                    Payout.status == PayoutStatus.RECORDED,
                    Payout.paid_on >= first,
                    Payout.paid_on <= last,
                ),
            ),
            outstanding_kobo=await _int(
                db,
                select(func.sum(ProfessionalEarning.amount_kobo)).where(
                    ProfessionalEarning.status == EarningStatus.UNPAID
                ),
            ),
        ),
        professionals=ProfessionalStats(
            by_status=professionals_by_status,
            awaiting_review=professionals_by_status.get(ProfessionalStatus.PENDING.value, 0)
            + professionals_by_status.get(ProfessionalStatus.VERIFIED.value, 0),
            registered=await _int(
                db, select(func.count()).where(during(ProfessionalProfile.created_at))
            ),
        ),
        people=PeopleStats(
            patients=await _int(db, select(func.count()).where(User.role == UserRole.PATIENT)),
            new_patients=await _int(
                db,
                select(func.count()).where(User.role == UserRole.PATIENT, during(User.created_at)),
            ),
            active_admins=await _int(
                db,
                select(func.count()).where(User.role == UserRole.ADMIN, User.is_active.is_(True)),
            ),
        ),
        care=CareStats(
            case_notes_awaiting_review=await _int(
                db, select(func.count()).where(CaseNote.status == CaseNoteStatus.SUBMITTED)
            ),
            follow_ups_pending=await _int(db, select(func.count()).where(pending_follow_ups)),
            follow_ups_overdue=await _int(
                db, select(func.count()).where(pending_follow_ups, FollowUp.due_on < today)
            ),
        ),
        enquiries=EnquiryStats(
            received=await _int(db, select(func.count()).where(during(Enquiry.created_at))),
            open=await _int(db, select(func.count()).where(Enquiry.status.in_(_OPEN_ENQUIRIES))),
        ),
        states_without_admin=[StateRead.model_validate(s) for s in uncovered],
        generated_at=datetime.now(UTC),
    )


# --------------------------------------------------------------------------- admin


async def admin(db: AsyncSession, staff: User) -> AdminDashboard:
    allowed = await access_service.accessible_state_ids(db, staff)
    in_booking_states = _in_states(Booking.state_id, allowed)
    booking_join = Referral.__table__.join(Booking.__table__, Booking.id == Referral.booking_id)
    states = (
        None
        if allowed is None
        else [
            StateRead.model_validate(s)
            for s in await db.scalars(
                select(State).where(State.id.in_(allowed)).order_by(State.name)
            )
        ]
    )
    case_notes = None
    if access_service.has_clinical_access(staff):
        case_notes = await _queue(
            db,
            CaseNote.submitted_at,
            CaseNote.status == CaseNoteStatus.SUBMITTED,
            in_booking_states,
            join=CaseNote.__table__.join(Booking.__table__, Booking.id == CaseNote.booking_id),
        )

    today = local_today()
    follow_up_join = FollowUp.__table__.join(Booking.__table__, Booking.id == FollowUp.booking_id)
    pending_follow_up = FollowUp.status == FollowUpStatus.PENDING
    owed = (
        await db.execute(
            select(
                func.count(func.distinct(ProfessionalEarning.professional_id)),
                func.sum(ProfessionalEarning.amount_kobo),
            )
            .join(
                ProfessionalProfile, ProfessionalProfile.id == ProfessionalEarning.professional_id
            )
            .where(
                ProfessionalEarning.status == EarningStatus.UNPAID,
                _in_states(ProfessionalProfile.state_id, allowed),
            )
        )
    ).one()

    return AdminDashboard(
        states=states,
        bookings_to_refer=await _queue(
            db, Booking.created_at, Booking.status == BookingStatus.PENDING, in_booking_states
        ),
        referrals_awaiting_response=await _queue(
            db,
            Referral.created_at,
            Referral.status == ReferralStatus.PENDING,
            in_booking_states,
            join=booking_join,
        ),
        bookings_awaiting_payment=await _queue(
            db,
            Booking.updated_at,
            Booking.status == BookingStatus.AWAITING_PAYMENT,
            in_booking_states,
        ),
        bookings_awaiting_consultation=await _queue(
            db,
            Booking.payment_confirmed_at,
            Booking.status == BookingStatus.PAID,
            in_booking_states,
        ),
        applications_to_review=await _queue(
            db,
            ProfessionalProfile.updated_at,
            ProfessionalProfile.status.in_(
                (ProfessionalStatus.PENDING, ProfessionalStatus.VERIFIED)
            ),
            _in_states(ProfessionalProfile.state_id, allowed),
        ),
        case_notes_to_review=case_notes,
        follow_ups_due_today=await _int(
            db,
            select(func.count())
            .select_from(follow_up_join)
            .where(pending_follow_up, FollowUp.due_on == today, in_booking_states),
        ),
        follow_ups_overdue=await _int(
            db,
            select(func.count())
            .select_from(follow_up_join)
            .where(pending_follow_up, FollowUp.due_on < today, in_booking_states),
        ),
        professionals_owed=int(owed[0] or 0),
        owed_kobo=int(owed[1] or 0),
        open_enquiries=await _int(
            db, select(func.count()).where(Enquiry.status.in_(_OPEN_ENQUIRIES))
        ),
        unread_notifications=await notifications_service.unread_count(db, staff),
    )


# --------------------------------------------------------------------------- professional


async def professional(
    db: AsyncSession, user: User, profile: ProfessionalProfile
) -> ProfessionalDashboard:
    mine = Referral.professional_id == profile.id
    referral_booking = Referral.__table__.join(Booking.__table__, Booking.id == Referral.booking_id)
    accepted = Referral.status == ReferralStatus.ACCEPTED
    month_start, _ = day_bounds_utc(local_today().replace(day=1), local_today())
    last_payout = await db.scalar(
        select(Payout)
        .where(Payout.professional_id == profile.id, Payout.status == PayoutStatus.RECORDED)
        .order_by(Payout.paid_on.desc(), Payout.created_at.desc())
        .limit(1)
    )

    return ProfessionalDashboard(
        status=profile.status,
        status_note=profile.status_note,
        referrals_awaiting_response=await _int(
            db, select(func.count()).where(mine, Referral.status == ReferralStatus.PENDING)
        ),
        bookings_awaiting_payment=await _int(
            db,
            select(func.count())
            .select_from(referral_booking)
            .where(mine, accepted, Booking.status == BookingStatus.AWAITING_PAYMENT),
        ),
        ready_to_consult=await _int(
            db,
            select(func.count())
            .select_from(referral_booking)
            .where(mine, accepted, Booking.status == BookingStatus.PAID),
        ),
        case_notes_to_correct=await _int(
            db,
            select(func.count()).where(
                CaseNote.professional_id == profile.id,
                CaseNote.status == CaseNoteStatus.RETURNED,
            ),
        ),
        completed_this_month=await _int(
            db,
            select(func.count()).where(
                CaseNote.professional_id == profile.id, CaseNote.consulted_at >= month_start
            ),
        ),
        completed_total=await _int(
            db, select(func.count()).where(CaseNote.professional_id == profile.id)
        ),
        earnings=await payouts_service.summary(db, profile),
        last_payout=PayoutRead.model_validate(last_payout) if last_payout else None,
        unread_notifications=await notifications_service.unread_count(db, user),
    )


# --------------------------------------------------------------------------- patient


async def patient(db: AsyncSession, user: User) -> PatientDashboard:
    by_status = {
        status.value: count
        for status, count in (
            await db.execute(
                select(Booking.status, func.count())
                .where(Booking.patient_id == user.id)
                .group_by(Booking.status)
            )
        ).all()
    }
    return PatientDashboard(
        bookings_by_status=by_status,
        awaiting_payment=by_status.get(BookingStatus.AWAITING_PAYMENT.value, 0),
        unread_notifications=await notifications_service.unread_count(db, user),
    )
