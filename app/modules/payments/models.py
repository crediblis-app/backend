import uuid
from datetime import datetime
from enum import StrEnum

from sqlalchemy import Boolean, DateTime, Enum, ForeignKey, Integer, String, false
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base
from app.core.models import TimestampMixin, UUIDPrimaryKeyMixin
from app.modules.bookings.models import Booking


class PaymentStatus(StrEnum):
    PENDING = "pending"  # checkout created, not paid yet
    SUCCESS = "success"
    FAILED = "failed"  # declined, abandoned or reversed at the gateway


class Payment(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """One checkout attempt for a booking. A booking can have several (e.g. a failed card,
    then a retry); at most one should succeed."""

    __tablename__ = "payments"

    booking_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("bookings.id", ondelete="RESTRICT"), index=True
    )
    payer_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), index=True
    )
    reference: Mapped[str] = mapped_column(String(64), unique=True)  # sent to Paystack
    amount_kobo: Mapped[int] = mapped_column(Integer)
    currency: Mapped[str] = mapped_column(String(3), default="NGN", server_default="NGN")
    status: Mapped[PaymentStatus] = mapped_column(
        Enum(
            PaymentStatus,
            name="payment_status",
            native_enum=False,
            length=20,
            values_callable=lambda enum: [member.value for member in enum],
        ),
        default=PaymentStatus.PENDING,
        index=True,
    )
    authorization_url: Mapped[str | None] = mapped_column(String(500))
    access_code: Mapped[str | None] = mapped_column(String(100))
    gateway_id: Mapped[str | None] = mapped_column(String(50))
    channel: Mapped[str | None] = mapped_column(String(30))  # card, bank_transfer, ussd, ...
    gateway_response: Mapped[str | None] = mapped_column(String(300))
    paid_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Money arrived but something is off (wrong amount, or the booking was cancelled or
    # already paid). Staff must sort it out, e.g. by refunding from the Paystack dashboard.
    needs_review: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default=false(), index=True
    )
    review_reason: Mapped[str | None] = mapped_column(String(300))

    booking: Mapped[Booking] = relationship(lazy="joined")
