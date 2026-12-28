from datetime import datetime
from enum import StrEnum

from sqlalchemy import Boolean, DateTime, Enum, Integer, String, false
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base
from app.core.models import TimestampMixin, UUIDPrimaryKeyMixin


class UserRole(StrEnum):
    DIRECTOR = "director"  # superior admin
    ADMIN = "admin"
    PROFESSIONAL = "professional"
    PATIENT = "patient"


class User(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "users"

    email: Mapped[str] = mapped_column(String(255), unique=True, index=True)
    phone_number: Mapped[str] = mapped_column(String(20), unique=True, index=True)
    first_name: Mapped[str] = mapped_column(String(100))
    last_name: Mapped[str] = mapped_column(String(100))
    password_hash: Mapped[str] = mapped_column(String(255))
    role: Mapped[UserRole] = mapped_column(
        Enum(
            UserRole,
            name="user_role",
            native_enum=False,
            length=20,
            values_callable=lambda enum: [member.value for member in enum],
        ),
        index=True,
    )
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    token_version: Mapped[int] = mapped_column(Integer, default=0)
    last_login_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Last authenticated request (updated at most once a minute). Used to skip fallback emails
    # for people who are active in the app.
    last_seen_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    can_view_clinical_records: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default=false()
    )

    @property
    def full_name(self) -> str:
        return f"{self.first_name} {self.last_name}"
