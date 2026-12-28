"""Patient payments through Paystack.

The patient starts a checkout for a booking awaiting payment and pays on Paystack. The result
reaches us two ways: the `charge.success` webhook, and the frontend calling verify after
Paystack redirects back. Both go through `_apply_result`, which is idempotent, so the order
they arrive in, or one of them never arriving, doesn't matter.

Money that arrives when it shouldn't (wrong amount, booking cancelled or already paid) is
recorded as successful and flagged `needs_review`. The booking is not marked paid, and staff
resolve it, e.g. by refunding from the Paystack dashboard.
"""

import json
import logging
import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import BadRequestError, ConflictError, NotFoundError, UnauthorizedError
from app.core.pagination import paginate
from app.modules.access import service as access_service
from app.modules.audit import service as audit
from app.modules.audit.models import AuditAction
from app.modules.bookings.models import Booking, BookingStatus
from app.modules.payments.gateway import PaymentGateway, TransactionResult
from app.modules.payments.models import Payment, PaymentStatus
from app.modules.payments.schemas import StaffPaymentQuery
from app.modules.users.models import User

logger = logging.getLogger(__name__)

# Paystack statuses that end a transaction without payment. Others ("abandoned", "ongoing",
# "pending", ...) can still turn into a success, so the payment stays pending.
_FAILED_STATUSES = frozenset({"failed", "reversed"})


def _new_reference() -> str:
    return f"CRP-{uuid.uuid4().hex}"


async def _locked(db: AsyncSession, reference: str) -> Payment | None:
    """The payment row, locked until commit so a webhook and a verify can't both apply."""
    return await db.scalar(
        select(Payment)
        .where(Payment.reference == reference)
        .with_for_update(of=Payment)
        .execution_options(populate_existing=True)
    )


# --------------------------------------------------------------------------- patients


async def start_checkout(
    db: AsyncSession, gateway: PaymentGateway, patient: User, booking: Booking
) -> Payment:
    if booking.status is not BookingStatus.AWAITING_PAYMENT or booking.fee_kobo is None:
        raise ConflictError("This booking is not awaiting payment")

    # Reuse an open checkout for the same amount (e.g. the patient clicked Pay twice), so one
    # booking doesn't collect several live Paystack transactions.
    existing = await db.scalar(
        select(Payment)
        .where(
            Payment.booking_id == booking.id,
            Payment.status == PaymentStatus.PENDING,
            Payment.amount_kobo == booking.fee_kobo,
            Payment.authorization_url.is_not(None),
        )
        .order_by(Payment.created_at.desc())
        .limit(1)
    )
    if existing is not None:
        return existing

    reference = _new_reference()
    # Talk to Paystack first: if it fails, nothing is saved. If saving fails afterwards, the
    # unused Paystack transaction just expires.
    checkout = await gateway.initialize(
        reference=reference,
        amount_kobo=booking.fee_kobo,
        email=patient.email,
        metadata={"booking_id": str(booking.id), "booking_reference": booking.reference},
    )
    payment = Payment(
        booking_id=booking.id,
        payer_id=patient.id,
        reference=reference,
        amount_kobo=booking.fee_kobo,
        status=PaymentStatus.PENDING,
        authorization_url=checkout.authorization_url,
        access_code=checkout.access_code,
    )
    db.add(payment)
    await db.flush()
    audit.record(
        db,
        actor_id=patient.id,
        action=AuditAction.PAYMENT_INITIATED,
        entity_type="payment",
        entity_id=payment.id,
        details={"booking_id": str(booking.id), "amount_kobo": payment.amount_kobo},
    )
    await db.commit()
    return payment


async def list_for_booking(db: AsyncSession, booking: Booking) -> list[Payment]:
    result = await db.scalars(
        select(Payment)
        .where(Payment.booking_id == booking.id)
        .order_by(Payment.created_at.desc(), Payment.id)
    )
    return list(result)


async def get_my_payment(db: AsyncSession, patient: User, reference: str) -> Payment:
    payment = await db.scalar(select(Payment).where(Payment.reference == reference))
    if payment is None or payment.booking.patient_id != patient.id:
        raise NotFoundError("Payment not found")
    return payment


async def verify(
    db: AsyncSession, gateway: PaymentGateway, payment: Payment, actor: User | None
) -> Payment:
    """Ask Paystack about a pending payment and record the answer."""
    if payment.status is PaymentStatus.SUCCESS:
        return payment
    result = await gateway.verify(payment.reference)
    return await _apply_result(db, payment.reference, result, actor_id=actor.id if actor else None)


# --------------------------------------------------------------------------- webhook


async def handle_webhook(
    db: AsyncSession, gateway: PaymentGateway, body: bytes, signature: str | None
) -> None:
    if not gateway.valid_signature(body, signature):
        raise UnauthorizedError("Invalid webhook signature")
    try:
        event: dict[str, Any] = json.loads(body)
        name = event["event"]
        data = event["data"]
    except (ValueError, KeyError, TypeError) as exc:
        raise BadRequestError("Malformed webhook payload") from exc

    if name != "charge.success":
        return  # other events need no action yet
    try:
        result = TransactionResult.from_paystack(data)
    except (KeyError, TypeError, ValueError) as exc:
        raise BadRequestError("Malformed webhook payload") from exc
    if await db.scalar(select(Payment.id).where(Payment.reference == result.reference)) is None:
        # Not ours (e.g. another integration on the same Paystack account): acknowledge it.
        logger.info("Ignoring Paystack webhook for unknown reference %s", result.reference)
        return
    await _apply_result(db, result.reference, result, actor_id=None)


# --------------------------------------------------------------------------- shared


def _review_reason(payment: Payment, booking: Booking, result: TransactionResult) -> str | None:
    if result.currency.upper() != payment.currency or result.amount_kobo != payment.amount_kobo:
        return (
            f"Paid {result.amount_kobo} {result.currency} but expected "
            f"{payment.amount_kobo} {payment.currency}"
        )
    if booking.status is not BookingStatus.AWAITING_PAYMENT:
        return f"Booking was '{booking.status.value}' when the payment arrived"
    if booking.fee_kobo != payment.amount_kobo:
        return f"Booking fee changed to {booking.fee_kobo} after this checkout started"
    return None


async def _apply_result(
    db: AsyncSession, reference: str, result: TransactionResult, *, actor_id: uuid.UUID | None
) -> Payment:
    payment = await _locked(db, reference)
    if payment is None:
        raise NotFoundError("Payment not found")
    if payment.status is PaymentStatus.SUCCESS or result.reference != payment.reference:
        await db.commit()  # nothing to do; release the lock
        return payment

    # Lock the booking too (a bare id select: FOR UPDATE can't cover its outer joins on
    # Postgres), then reload it so the checks below see its latest status.
    await db.execute(select(Booking.id).where(Booking.id == payment.booking_id).with_for_update())
    booking = payment.booking
    await db.refresh(booking)
    payment.gateway_id = result.gateway_id or payment.gateway_id
    payment.channel = result.channel or payment.channel
    payment.gateway_response = (result.gateway_response or "")[:300] or payment.gateway_response

    if result.status == "success":
        payment.status = PaymentStatus.SUCCESS
        payment.paid_at = result.paid_at or datetime.now(UTC)
        reason = _review_reason(payment, booking, result)
        if reason is None:
            booking.status = BookingStatus.PAID
        else:
            payment.needs_review = True
            payment.review_reason = reason
            logger.warning("Payment %s needs review: %s", payment.reference, reason)
        audit.record(
            db,
            actor_id=actor_id,
            action=AuditAction.PAYMENT_SUCCEEDED,
            entity_type="payment",
            entity_id=payment.id,
            details={
                "booking_id": str(booking.id),
                "amount_kobo": result.amount_kobo,
                "needs_review": reason is not None,
            },
        )
        # TODO(notifications): receipt to the patient; tell the professional to proceed.
    elif result.status in _FAILED_STATUSES and payment.status is not PaymentStatus.FAILED:
        payment.status = PaymentStatus.FAILED
        audit.record(
            db,
            actor_id=actor_id,
            action=AuditAction.PAYMENT_FAILED,
            entity_type="payment",
            entity_id=payment.id,
            details={"booking_id": str(booking.id), "gateway_status": result.status},
        )
    await db.commit()
    await db.refresh(payment)
    return payment


# --------------------------------------------------------------------------- staff


async def list_for_staff(
    db: AsyncSession, staff: User, params: StaffPaymentQuery
) -> tuple[list[Payment], int]:
    query = (
        select(Payment)
        .join(Booking, Booking.id == Payment.booking_id)
        .order_by(Payment.created_at.desc(), Payment.id)
    )
    allowed = await access_service.accessible_state_ids(db, staff)
    if allowed is not None:
        query = query.where(Booking.state_id.in_(allowed))
    if params.status is not None:
        query = query.where(Payment.status == params.status)
    if params.booking_id is not None:
        query = query.where(Payment.booking_id == params.booking_id)
    if params.needs_review is not None:
        query = query.where(Payment.needs_review.is_(params.needs_review))
    return await paginate(db, query, params)


async def get_for_staff(db: AsyncSession, staff: User, payment_id: uuid.UUID) -> Payment:
    payment = await db.get(Payment, payment_id, populate_existing=True)
    if payment is None:
        raise NotFoundError("Payment not found")
    await access_service.ensure_state_access(db, staff, payment.booking.state_id)
    return payment


async def resolve_review(db: AsyncSession, staff: User, payment: Payment, note: str) -> Payment:
    """Record how staff settled a flagged payment (the refund itself happens on Paystack)."""
    if not payment.needs_review:
        raise ConflictError("This payment is not flagged for review")
    audit.record(
        db,
        actor_id=staff.id,
        action=AuditAction.PAYMENT_REVIEW_RESOLVED,
        entity_type="payment",
        entity_id=payment.id,
        details={"reason": payment.review_reason, "note": note},
    )
    payment.needs_review = False
    await db.commit()
    await db.refresh(payment)
    return payment
