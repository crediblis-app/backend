import uuid
from datetime import datetime
from enum import StrEnum
from typing import Any

from sqlalchemy import JSON, DateTime, ForeignKey, Index, String, func
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base
from app.core.models import UUIDPrimaryKeyMixin


class AuditAction(StrEnum):
    USER_CREATED = "user.created"
    USER_ACTIVATED = "user.activated"
    USER_DEACTIVATED = "user.deactivated"
    USER_INVITED = "user.invited"
    USER_EMAIL_VERIFIED = "user.email_verified"
    USER_EMAIL_CHANGED = "user.email_changed"
    USER_PASSWORD_RESET = "user.password_reset"  # noqa: S105 - an action name
    USER_PASSWORD_CHANGED = "user.password_changed"  # noqa: S105 - an action name
    USER_LOCKED_OUT = "user.locked_out"
    STATE_ACCESS_REQUESTED = "state_access.requested"
    STATE_ACCESS_APPROVED = "state_access.approved"
    STATE_ACCESS_REJECTED = "state_access.rejected"
    STATE_ACCESS_REVOKED = "state_access.revoked"
    STATE_ACCESS_GRANTED = "state_access.granted"
    CLINICAL_ACCESS_GRANTED = "clinical_access.granted"
    CLINICAL_ACCESS_REVOKED = "clinical_access.revoked"
    SERVICE_CREATED = "service.created"
    SERVICE_UPDATED = "service.updated"
    ARTICLE_PUBLISHED = "article.published"
    ARTICLE_UNPUBLISHED = "article.unpublished"
    ARTICLE_DELETED = "article.deleted"
    PROFESSIONAL_VERIFIED = "professional.verified"
    PROFESSIONAL_APPROVED = "professional.approved"
    PROFESSIONAL_REJECTED = "professional.rejected"
    PROFESSIONAL_SUSPENDED = "professional.suspended"
    PROFESSIONAL_REINSTATED = "professional.reinstated"
    PROFESSIONAL_DOCUMENT_VIEWED = "professional.document_viewed"
    BOOKING_CREATED = "booking.created"
    BOOKING_CANCELLED = "booking.cancelled"
    BOOKING_REFERRED = "booking.referred"
    REFERRAL_ACCEPTED = "referral.accepted"
    REFERRAL_DECLINED = "referral.declined"
    REFERRAL_WITHDRAWN = "referral.withdrawn"
    BOOKING_PAYMENT_CONFIRMED = "booking.payment_confirmed"
    CASE_NOTE_SUBMITTED = "case_note.submitted"
    CASE_NOTE_UPDATED = "case_note.updated"
    CASE_NOTE_VIEWED = "case_note.viewed"
    CASE_NOTE_REVIEWED = "case_note.reviewed"
    CASE_NOTE_RETURNED = "case_note.returned"
    FOLLOW_UP_CREATED = "follow_up.created"
    FOLLOW_UP_UPDATED = "follow_up.updated"
    FOLLOW_UP_COMPLETED = "follow_up.completed"
    FOLLOW_UP_CANCELLED = "follow_up.cancelled"
    EARNING_ADJUSTED = "earning.adjusted"
    PAYOUT_RECORDED = "payout.recorded"
    PAYOUT_VOIDED = "payout.voided"
    PAYOUT_ACCOUNT_UPDATED = "payout_account.updated"
    PAYMENT_INITIATED = "payment.initiated"
    PAYMENT_SUCCEEDED = "payment.succeeded"
    PAYMENT_FAILED = "payment.failed"
    PAYMENT_REVIEW_RESOLVED = "payment.review_resolved"


class AuditLog(UUIDPrimaryKeyMixin, Base):
    """Append-only record of sensitive actions. Rows are never updated or deleted."""

    __tablename__ = "audit_logs"
    __table_args__ = (Index("ix_audit_logs_entity", "entity_type", "entity_id"),)

    actor_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), index=True
    )
    action: Mapped[str] = mapped_column(String(64), index=True)
    entity_type: Mapped[str] = mapped_column(String(50))
    entity_id: Mapped[str] = mapped_column(String(64))
    details: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), index=True
    )
