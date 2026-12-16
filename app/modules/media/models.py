import uuid

from sqlalchemy import ForeignKey, Integer, String
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base
from app.core.models import TimestampMixin, UUIDPrimaryKeyMixin
from app.core.storage import get_storage


class MediaFile(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """A file in storage. Other tables point at it (service images, article covers)."""

    __tablename__ = "media_files"

    key: Mapped[str] = mapped_column(String(255), unique=True)  # path inside the storage
    content_type: Mapped[str] = mapped_column(String(50))
    size_bytes: Mapped[int] = mapped_column(Integer)
    original_filename: Mapped[str | None] = mapped_column(String(255))
    uploaded_by_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), index=True
    )

    @property
    def url(self) -> str:
        return get_storage().url(self.key)
