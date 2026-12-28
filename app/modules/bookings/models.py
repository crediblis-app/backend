import uuid
from datetime import datetime
from enum import StrEnum

from sqlalchemy import DateTime, Enum, ForeignKey, Index, Integer, String, Text, text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base
from app.core.models import TimestampMixin, UUIDPrimaryKeyMixin
from app.modules.catalog.models import Service
from app.modules.locations.models import LGA, State
from app.modules.professionals.models import ProfessionalProfile
from app.modules.users.models import User


class Sex(StrEnum):
    MALE = "male"
    FEMALE = "female"


class BookingStatus(StrEnum):
    PENDING = "pending"
    REFERRED = "referred"
    AWAITING_PAYMENT = "awaiting_payment"
    PAID = "paid"  # confirmed by staff (payment happens outside the platform for now)
    COMPLETED = "completed"  # consultation done and case note submitted
    CANCELLED = "cancelled"


class ReferralStatus(StrEnum):
    PENDING = "pending"
    ACCEPTED = "accepted"
    DECLINED = "declined"
    WITHDRAWN = "withdrawn"


ACTIVE_REFERRAL_STATUSES = (ReferralStatus.PENDING, ReferralStatus.ACCEPTED)
CANCELLABLE_STATUSES = (
    BookingStatus.PENDING,
    BookingStatus.REFERRED,
    BookingStatus.AWAITING_PAYMENT,
)


def _enum[E: StrEnum](enum_cls: type[E], name: str) -> Enum:
    return Enum(
        enum_cls,
        name=name,
        native_enum=False,
        length=30,
        values_callable=lambda enum: [member.value for member in enum],
    )


class Booking(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """A patient's request for care. The details describe the person who needs care, who
    may not be the account holder (e.g. a parent booking for a child)."""

    __tablename__ = "bookings"

    reference: Mapped[str] = mapped_column(String(12), unique=True)  # e.g. CR-7K3Q9X
    patient_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="RESTRICT"), index=True
    )
    service_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("services.id", ondelete="RESTRICT"), index=True
    )
    complaint: Mapped[str | None] = mapped_column(Text)

    full_name: Mapped[str] = mapped_column(String(150))
    sex: Mapped[Sex] = mapped_column(_enum(Sex, "sex"))
    age: Mapped[int] = mapped_column(Integer)
    phone_number: Mapped[str] = mapped_column(String(20))
    # Admins handle bookings in states they're approved for.
    state_id: Mapped[int] = mapped_column(ForeignKey("states.id", ondelete="RESTRICT"), index=True)
    lga_id: Mapped[int] = mapped_column(ForeignKey("lgas.id", ondelete="RESTRICT"))
    address: Mapped[str | None] = mapped_column(String(300))

    status: Mapped[BookingStatus] = mapped_column(
        _enum(BookingStatus, "booking_status"), default=BookingStatus.PENDING, index=True
    )
    fee_kobo: Mapped[int | None] = mapped_column(Integer)  # set by the admin when referring
    cancelled_by_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    cancelled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    cancellation_reason: Mapped[str | None] = mapped_column(String(500))
    # Payment received outside the platform and confirmed by staff.
    payment_confirmed_by_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    payment_confirmed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    payment_note: Mapped[str | None] = mapped_column(String(300))  # e.g. transfer reference

    patient: Mapped[User] = relationship(foreign_keys=[patient_id], lazy="joined")
    service: Mapped[Service | None] = relationship(lazy="joined")
    state: Mapped[State] = relationship(lazy="joined")
    lga: Mapped[LGA] = relationship(lazy="joined")
    referrals: Mapped[list["Referral"]] = relationship(
        lazy="selectin", order_by="Referral.created_at", back_populates="booking"
    )

    @property
    def active_referral(self) -> "Referral | None":
        return next((r for r in self.referrals if r.status in ACTIVE_REFERRAL_STATUSES), None)

    @property
    def professional(self) -> ProfessionalProfile | None:
        """The professional who accepted the booking, if any."""
        active = self.active_referral
        return active.professional if active and active.status is ReferralStatus.ACCEPTED else None


class Referral(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """One attempt to place a booking with a professional. Declined and withdrawn referrals
    are kept as history; a booking has at most one active (pending or accepted) referral."""

    __tablename__ = "referrals"
    __table_args__ = (
        Index(
            "uq_referrals_active_booking",
            "booking_id",
            unique=True,
            postgresql_where=text("status IN ('pending', 'accepted')"),
            sqlite_where=text("status IN ('pending', 'accepted')"),
        ),
    )

    booking_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("bookings.id", ondelete="CASCADE"), index=True
    )
    professional_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("professional_profiles.id", ondelete="RESTRICT"), index=True
    )
    referred_by_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    status: Mapped[ReferralStatus] = mapped_column(
        _enum(ReferralStatus, "referral_status"), default=ReferralStatus.PENDING, index=True
    )
    note: Mapped[str | None] = mapped_column(String(500))  # admin's note to the professional
    response_reason: Mapped[str | None] = mapped_column(String(500))  # why declined/withdrawn
    responded_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    booking: Mapped[Booking] = relationship(back_populates="referrals", lazy="joined")
    professional: Mapped[ProfessionalProfile] = relationship(lazy="joined")
