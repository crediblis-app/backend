import uuid
from datetime import datetime
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator

from app.core.pagination import PageParams
from app.core.text import SLUG_PATTERN, sanitize_html
from app.modules.health_hub.models import ArticleStatus
from app.modules.media.schemas import MediaRead
from app.modules.users.schemas import UserSummary

CategoryName = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=2, max_length=100)
]
ShortText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=300)]
Title = Annotated[str, StringConstraints(strip_whitespace=True, min_length=3, max_length=200)]
Excerpt = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500)]
Slug = Annotated[str, StringConstraints(pattern=SLUG_PATTERN, max_length=220)]
Search = Annotated[str | None, Field(default=None, max_length=100, description="Search titles")]

MAX_BODY_LENGTH = 200_000


# --------------------------------------------------------------------------- categories


class CategoryCreate(BaseModel):
    name: CategoryName
    description: ShortText | None = None


class CategoryUpdate(BaseModel):
    name: CategoryName | None = None
    description: ShortText | None = None


class CategoryRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    slug: str
    description: str | None


# --------------------------------------------------------------------------- articles (input)


class _BodyMixin(BaseModel):
    @field_validator("body", check_fields=False)
    @classmethod
    def _clean(cls, value: str | None) -> str | None:
        return sanitize_html(value) if value else value


class ArticleCreate(_BodyMixin):
    title: Title
    body: str = Field(default="", max_length=MAX_BODY_LENGTH, description="HTML; sanitised")
    excerpt: Excerpt | None = None
    cover_image_id: uuid.UUID | None = None
    category_id: int | None = None


class ArticleUpdate(_BodyMixin):
    """Only the fields sent are changed. Send `null` to clear excerpt, cover or category.

    The slug can only be changed before the article is first published, so shared links
    never break.
    """

    title: Title | None = None
    slug: Slug | None = None
    body: str | None = Field(default=None, max_length=MAX_BODY_LENGTH)
    excerpt: Excerpt | None = None
    cover_image_id: uuid.UUID | None = None
    category_id: int | None = None


# --------------------------------------------------------------------------- articles (output)


class AuthorPublic(BaseModel):
    """What readers see about an author: no contact details."""

    model_config = ConfigDict(from_attributes=True)

    first_name: str
    last_name: str


class ArticleSummary(BaseModel):
    """Public list item."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    title: str
    slug: str
    summary: str
    cover_image: MediaRead | None
    category: CategoryRead | None
    author: AuthorPublic | None
    published_at: datetime | None
    reading_minutes: int


class ArticlePublic(ArticleSummary):
    body: str


class ArticleManageSummary(BaseModel):
    """Staff list item."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    title: str
    slug: str
    status: ArticleStatus
    excerpt: str | None
    summary: str
    cover_image: MediaRead | None
    category: CategoryRead | None
    author: UserSummary | None
    published_at: datetime | None
    reading_minutes: int
    created_at: datetime
    updated_at: datetime


class ArticleManageRead(ArticleManageSummary):
    body: str


# --------------------------------------------------------------------------- queries


class PublicArticleQuery(PageParams):
    category: str | None = Field(default=None, description="Category slug")
    q: Search = None


class ManageArticleQuery(PageParams):
    status: ArticleStatus | None = None
    author_id: uuid.UUID | None = None
    category_id: int | None = None
    q: Search = None
