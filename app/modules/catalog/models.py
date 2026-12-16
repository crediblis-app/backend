import uuid

from sqlalchemy import Boolean, ForeignKey, Integer, String, Text, true
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base
from app.core.models import TimestampMixin, UUIDPrimaryKeyMixin
from app.modules.media.models import MediaFile


class Service(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """A healthcare service patients can book. There is no price here: the admin sets the
    fee on each booking."""

    __tablename__ = "services"

    name: Mapped[str] = mapped_column(String(150), unique=True)
    slug: Mapped[str] = mapped_column(String(200), unique=True)
    summary: Mapped[str] = mapped_column(String(300))
    description: Mapped[str | None] = mapped_column(Text)  # sanitised HTML
    image_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("media_files.id", ondelete="SET NULL")
    )
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, server_default=true())
    display_order: Mapped[int] = mapped_column(Integer, default=0, server_default="0")

    image: Mapped[MediaFile | None] = relationship(lazy="joined")
