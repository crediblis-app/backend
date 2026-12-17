import uuid
from datetime import datetime
from enum import StrEnum

from sqlalchemy import DateTime, Enum, ForeignKey, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base
from app.core.models import TimestampMixin, UUIDPrimaryKeyMixin
from app.modules.locations.models import LGA, State
from app.modules.users.models import User


class Profession(StrEnum):
    MEDICAL_DOCTOR = "medical_doctor"
    NURSE = "nurse"
    MIDWIFE = "midwife"
    PHYSIOTHERAPIST = "physiotherapist"
    PHARMACIST = "pharmacist"
    MEDICAL_LAB_SCIENTIST = "medical_lab_scientist"
    DENTIST = "dentist"
    OPTOMETRIST = "optometrist"
    DIETITIAN = "dietitian"
    PSYCHOLOGIST = "psychologist"
    COMMUNITY_HEALTH_WORKER = "community_health_worker"
    OTHER = "other"


class ProfessionalStatus(StrEnum):
    PENDING = "pending"  # registered, waiting for an admin to check the documents
    VERIFIED = "verified"  # documents checked, waiting for approval
    APPROVED = "approved"  # can receive referrals
    REJECTED = "rejected"  # can fix their details or documents and resubmit
    SUSPENDED = "suspended"  # was approved; temporarily cannot receive referrals


class DocumentKind(StrEnum):
    LICENCE = "licence"  # current practising licence; required before verification
    CERTIFICATE = "certificate"  # registration or qualification certificate
    GOVERNMENT_ID = "government_id"
    CV = "cv"
    OTHER = "other"


def _enum[E: StrEnum](enum_cls: type[E], name: str) -> Enum:
    return Enum(
        enum_cls,
        name=name,
        native_enum=False,
        length=30,
        values_callable=lambda enum: [member.value for member in enum],
    )


class ProfessionalProfile(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """A healthcare professional's application and working profile (one per user)."""

    __tablename__ = "professional_profiles"

    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), unique=True
    )
    profession: Mapped[Profession] = mapped_column(_enum(Profession, "profession"), index=True)
    license_number: Mapped[str] = mapped_column(String(50))
    years_of_experience: Mapped[int] = mapped_column(Integer)
    workplace: Mapped[str | None] = mapped_column(String(200))
    # Where they practise. Admins can only review professionals in states they're approved for.
    state_id: Mapped[int] = mapped_column(ForeignKey("states.id", ondelete="RESTRICT"), index=True)
    lga_id: Mapped[int | None] = mapped_column(ForeignKey("lgas.id", ondelete="RESTRICT"))
    address: Mapped[str] = mapped_column(String(300))
    bio: Mapped[str | None] = mapped_column(Text)

    status: Mapped[ProfessionalStatus] = mapped_column(
        _enum(ProfessionalStatus, "professional_status"),
        default=ProfessionalStatus.PENDING,
        index=True,
    )
    status_note: Mapped[str | None] = mapped_column(String(500))  # reason for reject/suspend
    verified_by_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    verified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    approved_by_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    user: Mapped[User] = relationship(foreign_keys=[user_id], lazy="joined")
    state: Mapped[State] = relationship(lazy="joined")
    lga: Mapped[LGA | None] = relationship(lazy="joined")
    documents: Mapped[list["ProfessionalDocument"]] = relationship(
        lazy="selectin",
        order_by="ProfessionalDocument.created_at",
        cascade="all, delete-orphan",
        back_populates="profile",
    )

    @property
    def first_name(self) -> str:
        return self.user.first_name

    @property
    def last_name(self) -> str:
        return self.user.last_name

    @property
    def is_operational(self) -> bool:
        """Can be referred patients: approved, and the account is active."""
        return self.status is ProfessionalStatus.APPROVED and self.user.is_active


class ProfessionalDocument(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """A file in private storage. Only reachable through short-lived signed links."""

    __tablename__ = "professional_documents"

    profile_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("professional_profiles.id", ondelete="CASCADE"), index=True
    )
    kind: Mapped[DocumentKind] = mapped_column(_enum(DocumentKind, "document_kind"))
    key: Mapped[str] = mapped_column(String(255), unique=True)
    content_type: Mapped[str] = mapped_column(String(50))
    size_bytes: Mapped[int] = mapped_column(Integer)
    original_filename: Mapped[str | None] = mapped_column(String(255))

    profile: Mapped[ProfessionalProfile] = relationship(back_populates="documents")
