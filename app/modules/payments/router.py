import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Header, Query, Request
from fastapi.responses import JSONResponse

from app.core.deps import DbSession, StaffUser, require_roles
from app.core.pagination import Page
from app.core.responses import ApiResponse, success_response
from app.modules.bookings import service as bookings_service
from app.modules.bookings.schemas import ReasonRequest
from app.modules.payments import service
from app.modules.payments.gateway import PaymentGateway, get_payment_gateway
from app.modules.payments.models import Payment
from app.modules.payments.schemas import (
    CheckoutRead,
    PaymentOutcome,
    PaymentRead,
    StaffPaymentQuery,
    StaffPaymentRead,
)
from app.modules.users.models import User, UserRole

router = APIRouter(tags=["Payments"])

PatientUser = Annotated[User, Depends(require_roles(UserRole.PATIENT))]
Gateway = Annotated[PaymentGateway, Depends(get_payment_gateway)]


def _outcome(payment: Payment) -> PaymentOutcome:
    return PaymentOutcome(
        payment=PaymentRead.model_validate(payment), booking_status=payment.booking.status
    )


# --------------------------------------------------------------------------- patients


@router.post(
    "/bookings/{booking_id}/pay",
    response_model=ApiResponse[CheckoutRead],
    summary="Start paying for a booking that a professional has accepted (patient)",
)
async def pay(
    booking_id: uuid.UUID, user: PatientUser, db: DbSession, gateway: Gateway
) -> JSONResponse:
    booking = await bookings_service.get_my_booking(db, user, booking_id)
    payment = await service.start_checkout(db, gateway, user, booking)
    assert payment.authorization_url and payment.access_code  # noqa: S101 - set at checkout
    checkout = CheckoutRead(
        payment_id=payment.id,
        reference=payment.reference,
        amount_kobo=payment.amount_kobo,
        authorization_url=payment.authorization_url,
        access_code=payment.access_code,
    )
    return success_response(checkout, "Checkout ready")


@router.get(
    "/bookings/{booking_id}/payments",
    response_model=ApiResponse[list[PaymentRead]],
    summary="Payment attempts for one of my bookings (patient)",
)
async def booking_payments(booking_id: uuid.UUID, user: PatientUser, db: DbSession) -> JSONResponse:
    booking = await bookings_service.get_my_booking(db, user, booking_id)
    payments = await service.list_for_booking(db, booking)
    return success_response([PaymentRead.model_validate(p) for p in payments], "Payments retrieved")


@router.post(
    "/payments/{reference}/verify",
    response_model=ApiResponse[PaymentOutcome],
    summary="Check a payment after Paystack redirects back (patient)",
)
async def verify_payment(
    reference: str, user: PatientUser, db: DbSession, gateway: Gateway
) -> JSONResponse:
    payment = await service.get_my_payment(db, user, reference)
    payment = await service.verify(db, gateway, payment, user)
    return success_response(_outcome(payment), f"Payment {payment.status.value}")


@router.post(
    "/payments/paystack/webhook",
    response_model=ApiResponse[None],
    summary="Paystack webhook (signed with the secret key; not for frontend use)",
)
async def paystack_webhook(
    request: Request,
    db: DbSession,
    gateway: Gateway,
    x_paystack_signature: Annotated[str | None, Header()] = None,
) -> JSONResponse:
    await service.handle_webhook(db, gateway, await request.body(), x_paystack_signature)
    return success_response(message="Webhook received")


# --------------------------------------------------------------------------- staff


@router.get(
    "/manage/payments",
    response_model=ApiResponse[Page[StaffPaymentRead]],
    summary="Payments for bookings in the states you can access (director/admin)",
)
async def list_payments(
    params: Annotated[StaffPaymentQuery, Query()], staff: StaffUser, db: DbSession
) -> JSONResponse:
    items, total = await service.list_for_staff(db, staff, params)
    page = Page.build([StaffPaymentRead.model_validate(p) for p in items], total, params)
    return success_response(page, "Payments retrieved")


@router.get(
    "/manage/payments/{payment_id}",
    response_model=ApiResponse[StaffPaymentRead],
    summary="One payment (director/admin)",
)
async def get_payment(payment_id: uuid.UUID, staff: StaffUser, db: DbSession) -> JSONResponse:
    payment = await service.get_for_staff(db, staff, payment_id)
    return success_response(StaffPaymentRead.model_validate(payment), "Payment retrieved")


@router.post(
    "/manage/payments/{payment_id}/verify",
    response_model=ApiResponse[StaffPaymentRead],
    summary="Re-check a pending payment with Paystack, e.g. if a webhook was missed",
)
async def staff_verify_payment(
    payment_id: uuid.UUID, staff: StaffUser, db: DbSession, gateway: Gateway
) -> JSONResponse:
    payment = await service.get_for_staff(db, staff, payment_id)
    payment = await service.verify(db, gateway, payment, staff)
    return success_response(StaffPaymentRead.model_validate(payment), "Payment checked")


@router.post(
    "/manage/payments/{payment_id}/resolve",
    response_model=ApiResponse[StaffPaymentRead],
    summary="Mark a flagged payment as handled, e.g. after a refund on Paystack",
)
async def resolve_payment(
    payment_id: uuid.UUID, payload: ReasonRequest, staff: StaffUser, db: DbSession
) -> JSONResponse:
    payment = await service.get_for_staff(db, staff, payment_id)
    payment = await service.resolve_review(db, staff, payment, payload.reason)
    return success_response(StaffPaymentRead.model_validate(payment), "Payment review resolved")
