import uuid
from datetime import datetime
from enum import StrEnum

from sqlalchemy import DateTime, Enum, ForeignKey, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base
from app.core.models import TimestampMixin, UUIDPrimaryKeyMixin
from app.modules.bookings.models import Booking
from app.modules.professionals.models import ProfessionalProfile


class ConsultationMode(StrEnum):
    HOME_VISIT = "home_visit"
    CLINIC = "clinic"
    TELECONSULTATION = "teleconsultation"


class CaseNoteStatus(StrEnum):
    SUBMITTED = "submitted"  # waiting for review
    RETURNED = "returned"  # reviewer asked the professional for changes
    REVIEWED = "reviewed"  # accepted; locked


def _enum[E: StrEnum](enum_cls: type[E], name: str) -> Enum:
    return Enum(
        enum_cls,
        name=name,
        native_enum=False,
        length=20,
        values_callable=lambda enum: [member.value for member in enum],
    )


class CaseNote(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """The professional's clinical record of a consultation. One per booking.

    Clinical data: readable only by its author and by staff with clinical-records permission
    for the booking's state. Staff views are audited.
    """

    __tablename__ = "case_notes"

    booking_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("bookings.id", ondelete="RESTRICT"), unique=True
    )
    professional_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("professional_profiles.id", ondelete="RESTRICT"), index=True
    )
    consulted_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    mode: Mapped[ConsultationMode] = mapped_column(_enum(ConsultationMode, "consultation_mode"))
    presenting_complaint: Mapped[str] = mapped_column(Text)
    history: Mapped[str | None] = mapped_column(Text)
    examination: Mapped[str | None] = mapped_column(Text)
    assessment: Mapped[str] = mapped_column(Text)  # diagnosis or clinical impression
    plan: Mapped[str] = mapped_column(Text)  # treatment, advice, referrals
    prescriptions: Mapped[str | None] = mapped_column(Text)
    follow_up_in_days: Mapped[int | None] = mapped_column(Integer)

    status: Mapped[CaseNoteStatus] = mapped_column(
        _enum(CaseNoteStatus, "case_note_status"), default=CaseNoteStatus.SUBMITTED, index=True
    )
    submitted_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    review_comment: Mapped[str | None] = mapped_column(String(1000))
    reviewed_by_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    booking: Mapped[Booking] = relationship(lazy="joined")
    professional: Mapped[ProfessionalProfile] = relationship(lazy="joined")
