import uuid
from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field

from app.core.pagination import PageParams
from app.modules.bookings.models import BookingStatus
from app.modules.payments.models import PaymentStatus


class CheckoutRead(BaseModel):
    """Send the patient to `authorization_url`, or open Paystack Popup with `access_code`."""

    payment_id: uuid.UUID
    reference: str
    amount_kobo: int
    authorization_url: str
    access_code: str


class PaymentRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    booking_id: uuid.UUID
    reference: str
    amount_kobo: int
    currency: str
    status: PaymentStatus
    channel: str | None
    paid_at: datetime | None
    created_at: datetime


class PaymentOutcome(BaseModel):
    payment: PaymentRead
    booking_status: BookingStatus


class BookingRef(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    reference: str
    full_name: str
    state_id: int
    status: BookingStatus


class StaffPaymentRead(PaymentRead):
    booking: BookingRef
    payer_id: uuid.UUID | None
    gateway_id: str | None
    gateway_response: str | None
    needs_review: bool
    review_reason: str | None
    updated_at: datetime


class StaffPaymentQuery(PageParams):
    status: PaymentStatus | None = None
    booking_id: uuid.UUID | None = None
    needs_review: bool | None = Field(default=None, description="Only payments staff must resolve")
