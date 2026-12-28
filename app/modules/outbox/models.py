from datetime import datetime

from sqlalchemy import DateTime, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base
from app.core.models import TimestampMixin, UUIDPrimaryKeyMixin


class OutboundEmail(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """An account email (verification, password reset, invite, security alert).

    Saved in the same transaction as the change that needs it, sent right after the response,
    and retried by the scheduler if sending failed. Rows hold sign-in links, so they are
    deleted a few days after sending (see `purge_sent`).
    """

    __tablename__ = "outbound_emails"

    kind: Mapped[str] = mapped_column(String(40))
    to: Mapped[str] = mapped_column(String(255))
    subject: Mapped[str] = mapped_column(String(200))
    text: Mapped[str] = mapped_column(Text)
    html: Mapped[str | None] = mapped_column(Text)
    send_after: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), index=True)
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    attempts: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    last_error: Mapped[str | None] = mapped_column(String(300))
