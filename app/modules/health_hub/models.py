import math
import uuid
from datetime import datetime
from enum import StrEnum

from sqlalchemy import DateTime, Enum, ForeignKey, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base
from app.core.models import TimestampMixin, UUIDPrimaryKeyMixin
from app.core.text import plain_text
from app.modules.media.models import MediaFile
from app.modules.users.models import User

WORDS_PER_MINUTE = 200
AUTO_SUMMARY_LENGTH = 200


class ArticleStatus(StrEnum):
    DRAFT = "draft"
    PUBLISHED = "published"


class ArticleCategory(Base):
    __tablename__ = "article_categories"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(100), unique=True)
    slug: Mapped[str] = mapped_column(String(120), unique=True)
    description: Mapped[str | None] = mapped_column(String(300))


class Article(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """A Health Hub blog article, written by an admin or the Director."""

    __tablename__ = "articles"

    title: Mapped[str] = mapped_column(String(200))
    slug: Mapped[str] = mapped_column(String(220), unique=True)
    excerpt: Mapped[str | None] = mapped_column(String(500))
    body: Mapped[str] = mapped_column(Text, default="")  # sanitised HTML
    cover_image_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("media_files.id", ondelete="SET NULL")
    )
    category_id: Mapped[int | None] = mapped_column(
        ForeignKey("article_categories.id", ondelete="RESTRICT"), index=True
    )
    author_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), index=True
    )
    status: Mapped[ArticleStatus] = mapped_column(
        Enum(
            ArticleStatus,
            name="article_status",
            native_enum=False,
            length=20,
            values_callable=lambda enum: [member.value for member in enum],
        ),
        default=ArticleStatus.DRAFT,
        index=True,
    )
    # Set on first publication and kept afterwards, even if the article is unpublished.
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), index=True)

    cover_image: Mapped[MediaFile | None] = relationship(lazy="joined")
    category: Mapped[ArticleCategory | None] = relationship(lazy="joined")
    author: Mapped[User | None] = relationship(lazy="joined")

    @property
    def summary(self) -> str:
        """The excerpt, or the start of the body when no excerpt was written."""
        if self.excerpt:
            return self.excerpt
        text = plain_text(self.body or "")
        if len(text) <= AUTO_SUMMARY_LENGTH:
            return text
        return text[:AUTO_SUMMARY_LENGTH].rsplit(" ", 1)[0] + "…"

    @property
    def reading_minutes(self) -> int:
        words = len(plain_text(self.body or "").split())
        return max(1, math.ceil(words / WORDS_PER_MINUTE))
