import uuid
from datetime import datetime
from enum import StrEnum

from sqlalchemy import DateTime, Enum, ForeignKey, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base
from app.core.models import TimestampMixin, UUIDPrimaryKeyMixin
from app.modules.locations.models import State
from app.modules.users.models import User


class EnquiryKind(StrEnum):
    CONTACT = "contact"  # Contact page
    CORPORATE = "corporate"  # Corporate entry point: companies asking about staff care


class EnquiryStatus(StrEnum):
    NEW = "new"
    IN_PROGRESS = "in_progress"
    CLOSED = "closed"


class CompanySize(StrEnum):
    S_1_10 = "1-10"
    S_11_50 = "11-50"
    S_51_200 = "51-200"
    S_201_500 = "201-500"
    S_500_PLUS = "500+"


def _enum[E: StrEnum](enum_cls: type[E], name: str) -> Enum:
    return Enum(
        enum_cls,
        name=name,
        native_enum=False,
        length=20,
        values_callable=lambda enum: [member.value for member in enum],
    )


class Enquiry(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """A message sent through the public site. Read and handled by staff."""

    __tablename__ = "enquiries"

    kind: Mapped[EnquiryKind] = mapped_column(_enum(EnquiryKind, "enquiry_kind"), index=True)
    status: Mapped[EnquiryStatus] = mapped_column(
        _enum(EnquiryStatus, "enquiry_status"), default=EnquiryStatus.NEW, index=True
    )
    full_name: Mapped[str] = mapped_column(String(150))
    email: Mapped[str] = mapped_column(String(255))
    phone_number: Mapped[str | None] = mapped_column(String(20))
    subject: Mapped[str | None] = mapped_column(String(200))
    message: Mapped[str] = mapped_column(Text)

    # Corporate enquiries only.
    company_name: Mapped[str | None] = mapped_column(String(200))
    company_size: Mapped[CompanySize | None] = mapped_column(_enum(CompanySize, "company_size"))
    state_id: Mapped[int | None] = mapped_column(
        ForeignKey("states.id", ondelete="RESTRICT"), index=True
    )

    # Staff handling.
    handled_by_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    handled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    staff_note: Mapped[str | None] = mapped_column(Text)

    state: Mapped[State | None] = relationship(lazy="joined")
    handled_by: Mapped[User | None] = relationship(lazy="joined")
