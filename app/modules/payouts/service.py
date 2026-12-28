"""Professional earnings and payouts.

A professional earns `PROFESSIONAL_SHARE_PERCENT` of the booking fee when their case note
completes a booking. Admins pay professionals outside the platform (manually) and record
each payout here against the earnings it covers. Staff act on professionals in the states
they can access (the professional's own state); the Director everywhere.
"""

import uuid
from datetime import UTC, datetime

from sqlalchemy import ColumnElement, case, func, select, true
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.exceptions import BadRequestError, ConflictError, NotFoundError
from app.core.pagination import paginate
from app.modules.access import service as access_service
from app.modules.audit import service as audit
from app.modules.audit.models import AuditAction
from app.modules.bookings.models import Booking
from app.modules.notifications import service as notifications
from app.modules.notifications.types import NotificationType as N
from app.modules.payouts.models import (
    EarningStatus,
    Payout,
    PayoutAccount,
    PayoutMethod,
    PayoutStatus,
    ProfessionalEarning,
)
from app.modules.payouts.schemas import (
    BalanceQuery,
    EarningAdjust,
    EarningQuery,
    EarningsSummary,
    PayoutAccountWrite,
    PayoutCreate,
    PayoutQuery,
    StaffEarningQuery,
    StaffPayoutQuery,
)
from app.modules.professionals import service as professionals_service
from app.modules.professionals.models import ProfessionalProfile
from app.modules.users.models import User


def _masked(account_number: str) -> str:
    return "******" + account_number[-4:]


def earning_amount(fee_kobo: int | None) -> int:
    return (fee_kobo or 0) * settings.professional_share_percent // 100


def record_earning(db: AsyncSession, booking: Booking, professional_id: uuid.UUID) -> None:
    """Add the earning for a just-completed booking to the current transaction."""
    db.add(
        ProfessionalEarning(
            professional_id=professional_id,
            booking_id=booking.id,
            amount_kobo=earning_amount(booking.fee_kobo),
            status=EarningStatus.UNPAID,
        )
    )


# --------------------------------------------------------------------------- professionals


async def get_account(db: AsyncSession, professional_id: uuid.UUID) -> PayoutAccount:
    account = await db.scalar(
        select(PayoutAccount).where(PayoutAccount.professional_id == professional_id)
    )
    if account is None:
        raise NotFoundError("No payout account has been added yet")
    return account


async def set_account(
    db: AsyncSession, profile: ProfessionalProfile, data: PayoutAccountWrite
) -> PayoutAccount:
    account = await db.scalar(
        select(PayoutAccount).where(PayoutAccount.professional_id == profile.id)
    )
    previous = _masked(account.account_number) if account else None
    if account is None:
        account = PayoutAccount(professional_id=profile.id, **data.model_dump())
        db.add(account)
    else:
        for field, value in data.model_dump().items():
            setattr(account, field, value)
    await db.flush()
    # Changing where money goes is a fraud risk, so it's always on record (masked).
    audit.record(
        db,
        actor_id=profile.user_id,
        action=AuditAction.PAYOUT_ACCOUNT_UPDATED,
        entity_type="professional",
        entity_id=profile.id,
        details={
            "bank_name": data.bank_name,
            "account": _masked(data.account_number),
            "previous_account": previous,
        },
    )
    await db.commit()
    await db.refresh(account)
    return account


async def summary(db: AsyncSession, profile: ProfessionalProfile) -> EarningsSummary:
    unpaid = ProfessionalEarning.status == EarningStatus.UNPAID
    row = (
        await db.execute(
            select(
                func.count().filter(unpaid),
                func.coalesce(func.sum(case((unpaid, ProfessionalEarning.amount_kobo))), 0),
                func.coalesce(func.sum(case((~unpaid, ProfessionalEarning.amount_kobo))), 0),
            ).where(ProfessionalEarning.professional_id == profile.id)
        )
    ).one()
    return EarningsSummary(unpaid_count=row[0], unpaid_kobo=row[1], paid_kobo=row[2])


async def list_my_earnings(
    db: AsyncSession, profile: ProfessionalProfile, params: EarningQuery
) -> tuple[list[ProfessionalEarning], int]:
    query = (
        select(ProfessionalEarning)
        .where(ProfessionalEarning.professional_id == profile.id)
        .order_by(ProfessionalEarning.created_at.desc(), ProfessionalEarning.id)
    )
    if params.status is not None:
        query = query.where(ProfessionalEarning.status == params.status)
    return await paginate(db, query, params)


async def list_my_payouts(
    db: AsyncSession, profile: ProfessionalProfile, params: PayoutQuery
) -> tuple[list[Payout], int]:
    query = (
        select(Payout)
        .where(Payout.professional_id == profile.id)
        .order_by(Payout.paid_on.desc(), Payout.created_at.desc(), Payout.id)
    )
    if params.status is not None:
        query = query.where(Payout.status == params.status)
    return await paginate(db, query, params)


# --------------------------------------------------------------------------- staff


async def _state_filter(db: AsyncSession, staff: User) -> ColumnElement[bool]:
    """Condition limiting a query joined to ProfessionalProfile to the staff member's states."""
    allowed = await access_service.accessible_state_ids(db, staff)
    return true() if allowed is None else ProfessionalProfile.state_id.in_(allowed)


async def balances(
    db: AsyncSession, staff: User, params: BalanceQuery
) -> tuple[list[tuple[ProfessionalProfile, int, int, bool]], int]:
    """Professionals with unpaid earnings, largest balance first."""
    unpaid_count = func.count(ProfessionalEarning.id).label("unpaid_count")
    unpaid_kobo = func.sum(ProfessionalEarning.amount_kobo).label("unpaid_kobo")
    query = (
        select(ProfessionalEarning.professional_id, unpaid_count, unpaid_kobo)
        .join(ProfessionalProfile, ProfessionalProfile.id == ProfessionalEarning.professional_id)
        .where(ProfessionalEarning.status == EarningStatus.UNPAID)
        .group_by(ProfessionalEarning.professional_id)
    )
    query = query.where(await _state_filter(db, staff))
    if params.state_id is not None:
        query = query.where(ProfessionalProfile.state_id == params.state_id)

    total = await db.scalar(select(func.count()).select_from(query.subquery())) or 0
    rows = (
        await db.execute(
            query.order_by(unpaid_kobo.desc(), ProfessionalEarning.professional_id)
            .offset(params.offset)
            .limit(params.page_size)
        )
    ).all()
    ids = [row[0] for row in rows]
    profiles = {
        p.id: p
        for p in await db.scalars(
            select(ProfessionalProfile).where(ProfessionalProfile.id.in_(ids))
        )
    }
    with_account = set(
        await db.scalars(
            select(PayoutAccount.professional_id).where(PayoutAccount.professional_id.in_(ids))
        )
    )
    items = [(profiles[pid], count, amount, pid in with_account) for pid, count, amount in rows]
    return items, total


async def list_earnings(
    db: AsyncSession, staff: User, params: StaffEarningQuery
) -> tuple[list[ProfessionalEarning], int]:
    query = (
        select(ProfessionalEarning)
        .join(ProfessionalProfile, ProfessionalProfile.id == ProfessionalEarning.professional_id)
        .order_by(ProfessionalEarning.created_at.desc(), ProfessionalEarning.id)
    )
    query = query.where(await _state_filter(db, staff))
    if params.status is not None:
        query = query.where(ProfessionalEarning.status == params.status)
    if params.professional_id is not None:
        query = query.where(ProfessionalEarning.professional_id == params.professional_id)
    return await paginate(db, query, params)


async def get_earning(db: AsyncSession, staff: User, earning_id: uuid.UUID) -> ProfessionalEarning:
    earning = await db.get(ProfessionalEarning, earning_id, populate_existing=True)
    if earning is None:
        raise NotFoundError("Earning not found")
    await access_service.ensure_state_access(db, staff, earning.professional.state_id)
    return earning


async def adjust_earning(
    db: AsyncSession, staff: User, earning: ProfessionalEarning, data: EarningAdjust
) -> ProfessionalEarning:
    if earning.status is not EarningStatus.UNPAID:
        raise ConflictError("Paid earnings can't be changed; void the payout first")
    previous = earning.amount_kobo
    earning.amount_kobo = data.amount_kobo
    earning.adjusted_by_id = staff.id
    earning.adjustment_note = data.note
    audit.record(
        db,
        actor_id=staff.id,
        action=AuditAction.EARNING_ADJUSTED,
        entity_type="earning",
        entity_id=earning.id,
        details={"from_kobo": previous, "to_kobo": data.amount_kobo, "note": data.note},
    )
    await db.commit()
    return await get_earning(db, staff, earning.id)


async def get_account_for_staff(
    db: AsyncSession, staff: User, professional_id: uuid.UUID
) -> PayoutAccount:
    await professionals_service.get_for_staff(db, staff, professional_id)
    return await get_account(db, professional_id)


async def _reload_payout(db: AsyncSession, payout_id: uuid.UUID) -> Payout:
    payout = await db.get(Payout, payout_id, populate_existing=True)
    if payout is None:
        raise NotFoundError("Payout not found")
    await db.refresh(payout, ["earnings"])
    return payout


async def record_payout(db: AsyncSession, staff: User, data: PayoutCreate) -> Payout:
    professional = await professionals_service.get_for_staff(db, staff, data.professional_id)
    if data.paid_on > datetime.now(UTC).date():
        raise BadRequestError("The payment date can't be in the future")

    earning_ids = set(data.earning_ids)
    # Lock the earnings so two admins can't pay the same ones at once. A bare select on
    # this table: Postgres can't lock the outer-joined side of the eager loads.
    locked = set(
        await db.scalars(
            select(ProfessionalEarning.id)
            .where(
                ProfessionalEarning.id.in_(earning_ids),
                ProfessionalEarning.professional_id == professional.id,
                ProfessionalEarning.status == EarningStatus.UNPAID,
            )
            .with_for_update()
        )
    )
    if locked != earning_ids:
        raise ConflictError(
            "Some earnings are already paid or don't belong to this professional",
            data={"invalid_earning_ids": sorted(str(i) for i in earning_ids - locked)},
        )
    earnings = list(
        await db.scalars(
            select(ProfessionalEarning)
            .where(ProfessionalEarning.id.in_(earning_ids))
            .execution_options(populate_existing=True)
        )
    )

    account = await db.scalar(
        select(PayoutAccount).where(PayoutAccount.professional_id == professional.id)
    )
    if data.method is PayoutMethod.BANK_TRANSFER and account is None:
        raise BadRequestError("The professional hasn't added a bank account yet")

    payout = Payout(
        professional_id=professional.id,
        amount_kobo=sum(e.amount_kobo for e in earnings),
        method=data.method,
        reference=data.reference,
        paid_on=data.paid_on,
        note=data.note,
        status=PayoutStatus.RECORDED,
        recorded_by_id=staff.id,
    )
    if account is not None and data.method is PayoutMethod.BANK_TRANSFER:
        payout.bank_name = account.bank_name
        payout.account_number = account.account_number
        payout.account_name = account.account_name
    db.add(payout)
    await db.flush()
    for earning in earnings:
        earning.status = EarningStatus.PAID
        earning.payout_id = payout.id
    audit.record(
        db,
        actor_id=staff.id,
        action=AuditAction.PAYOUT_RECORDED,
        entity_type="payout",
        entity_id=payout.id,
        details={
            "professional_id": str(professional.id),
            "amount_kobo": payout.amount_kobo,
            "earning_ids": sorted(str(e.id) for e in earnings),
            "method": data.method.value,
        },
    )
    notifications.notify(
        db,
        [professional.user_id],
        N.PAYOUT_RECORDED,
        f"Payout of ₦{payout.amount_kobo / 100:,.2f} recorded",
        f"Paid on {payout.paid_on.isoformat()} by {data.method.value.replace('_', ' ')}.",
        entity=("payout", payout.id),
    )
    await db.commit()
    return await _reload_payout(db, payout.id)


async def list_payouts(
    db: AsyncSession, staff: User, params: StaffPayoutQuery
) -> tuple[list[Payout], int]:
    query = (
        select(Payout)
        .join(ProfessionalProfile, ProfessionalProfile.id == Payout.professional_id)
        .order_by(Payout.paid_on.desc(), Payout.created_at.desc(), Payout.id)
    )
    query = query.where(await _state_filter(db, staff))
    if params.status is not None:
        query = query.where(Payout.status == params.status)
    if params.professional_id is not None:
        query = query.where(Payout.professional_id == params.professional_id)
    if params.state_id is not None:
        query = query.where(ProfessionalProfile.state_id == params.state_id)
    return await paginate(db, query, params)


async def get_payout(db: AsyncSession, staff: User, payout_id: uuid.UUID) -> Payout:
    payout = await _reload_payout(db, payout_id)
    await access_service.ensure_state_access(db, staff, payout.professional.state_id)
    return payout


async def void_payout(db: AsyncSession, staff: User, payout: Payout, reason: str) -> Payout:
    """Undo a payout recorded by mistake: its earnings become unpaid again."""
    if payout.status is PayoutStatus.VOIDED:
        raise ConflictError("This payout is already voided")
    earning_ids = sorted(str(e.id) for e in payout.earnings)
    for earning in payout.earnings:
        earning.status = EarningStatus.UNPAID
        earning.payout_id = None
    payout.status = PayoutStatus.VOIDED
    payout.voided_by_id = staff.id
    payout.voided_at = datetime.now(UTC)
    payout.void_reason = reason
    audit.record(
        db,
        actor_id=staff.id,
        action=AuditAction.PAYOUT_VOIDED,
        entity_type="payout",
        entity_id=payout.id,
        details={"reason": reason, "earning_ids": earning_ids},
    )
    await db.commit()
    return await _reload_payout(db, payout.id)
