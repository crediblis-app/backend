import uuid
from datetime import datetime
from enum import StrEnum

from sqlalchemy import DateTime, Enum, ForeignKey, Index, String, text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base
from app.core.models import TimestampMixin, UUIDPrimaryKeyMixin
from app.modules.locations.models import State
from app.modules.users.models import User


class StateAccessStatus(StrEnum):
    PENDING = "pending"
    APPROVED = "approved"
    REJECTED = "rejected"
    REVOKED = "revoked"


ACTIVE_STATUSES = (StateAccessStatus.PENDING, StateAccessStatus.APPROVED)

_ACTIVE_ONLY = text("status IN ('pending', 'approved')")


class AdminStateAccess(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """An admin's permission to work in one state, requested by the admin or granted by the
    Director. Rows are never deleted, so the table doubles as the history of each grant."""

    __tablename__ = "admin_state_access"
    __table_args__ = (
        Index(
            "uq_admin_state_access_active",
            "admin_id",
            "state_id",
            unique=True,
            postgresql_where=_ACTIVE_ONLY,
            sqlite_where=_ACTIVE_ONLY,
        ),
    )

    admin_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    state_id: Mapped[int] = mapped_column(ForeignKey("states.id", ondelete="RESTRICT"), index=True)
    status: Mapped[StateAccessStatus] = mapped_column(
        Enum(
            StateAccessStatus,
            name="state_access_status",
            native_enum=False,
            length=20,
            values_callable=lambda enum: [member.value for member in enum],
        ),
        index=True,
    )
    request_note: Mapped[str | None] = mapped_column(String(500))
    decided_by_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    decision_note: Mapped[str | None] = mapped_column(String(500))

    admin: Mapped[User] = relationship(foreign_keys=[admin_id], lazy="joined")
    state: Mapped[State] = relationship(lazy="joined")
