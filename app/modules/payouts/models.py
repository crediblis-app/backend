import uuid
from datetime import date, datetime
from enum import StrEnum

from sqlalchemy import Date, DateTime, Enum, ForeignKey, Integer, String
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base
from app.core.models import TimestampMixin, UUIDPrimaryKeyMixin
from app.modules.bookings.models import Booking
from app.modules.professionals.models import ProfessionalProfile


class EarningStatus(StrEnum):
    UNPAID = "unpaid"
    PAID = "paid"


class PayoutMethod(StrEnum):
    BANK_TRANSFER = "bank_transfer"
    CASH = "cash"
    MOBILE_MONEY = "mobile_money"
    OTHER = "other"


class PayoutStatus(StrEnum):
    RECORDED = "recorded"
    VOIDED = "voided"  # recorded by mistake; its earnings are unpaid again


def _enum[E: StrEnum](enum_cls: type[E], name: str) -> Enum:
    return Enum(
        enum_cls,
        name=name,
        native_enum=False,
        length=20,
        values_callable=lambda enum: [member.value for member in enum],
    )


class PayoutAccount(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Where a professional wants to be paid. Kept by the professional; changes are audited."""

    __tablename__ = "payout_accounts"

    professional_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("professional_profiles.id", ondelete="CASCADE"), unique=True
    )
    bank_name: Mapped[str] = mapped_column(String(100))
    account_number: Mapped[str] = mapped_column(String(10))  # NUBAN
    account_name: Mapped[str] = mapped_column(String(150))


class Payout(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """A payment an admin made to a professional outside the platform, covering one or more
    earnings. The bank details used are copied in, so later account changes don't rewrite
    history."""

    __tablename__ = "payouts"

    professional_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("professional_profiles.id", ondelete="RESTRICT"), index=True
    )
    amount_kobo: Mapped[int] = mapped_column(Integer)
    method: Mapped[PayoutMethod] = mapped_column(_enum(PayoutMethod, "payout_method"))
    reference: Mapped[str | None] = mapped_column(String(100))  # bank/transfer reference
    paid_on: Mapped[date] = mapped_column(Date)
    note: Mapped[str | None] = mapped_column(String(500))
    bank_name: Mapped[str | None] = mapped_column(String(100))
    account_number: Mapped[str | None] = mapped_column(String(10))
    account_name: Mapped[str | None] = mapped_column(String(150))
    status: Mapped[PayoutStatus] = mapped_column(
        _enum(PayoutStatus, "payout_status"), default=PayoutStatus.RECORDED, index=True
    )
    recorded_by_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    voided_by_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    voided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    void_reason: Mapped[str | None] = mapped_column(String(500))

    professional: Mapped[ProfessionalProfile] = relationship(lazy="joined")
    earnings: Mapped[list["ProfessionalEarning"]] = relationship(
        lazy="selectin", back_populates="payout", order_by="ProfessionalEarning.created_at"
    )


class ProfessionalEarning(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """What a professional is owed for one completed booking."""

    __tablename__ = "professional_earnings"

    professional_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("professional_profiles.id", ondelete="RESTRICT"), index=True
    )
    booking_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("bookings.id", ondelete="RESTRICT"), unique=True
    )
    amount_kobo: Mapped[int] = mapped_column(Integer)
    status: Mapped[EarningStatus] = mapped_column(
        _enum(EarningStatus, "earning_status"), default=EarningStatus.UNPAID, index=True
    )
    payout_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("payouts.id", ondelete="SET NULL"), index=True
    )
    adjusted_by_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    adjustment_note: Mapped[str | None] = mapped_column(String(300))

    booking: Mapped[Booking] = relationship(lazy="joined")
    professional: Mapped[ProfessionalProfile] = relationship(lazy="joined")
    payout: Mapped[Payout | None] = relationship(back_populates="earnings", lazy="raise")
