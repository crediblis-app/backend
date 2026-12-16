import uuid
from datetime import datetime
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator

from app.core.pagination import PageParams
from app.core.text import SLUG_PATTERN, sanitize_html
from app.modules.media.schemas import MediaRead

ServiceName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=2, max_length=150)]
Summary = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=300)]
Slug = Annotated[str, StringConstraints(pattern=SLUG_PATTERN, max_length=200)]


class _DescriptionMixin(BaseModel):
    description: str | None = Field(default=None, max_length=20_000)

    @field_validator("description")
    @classmethod
    def _clean(cls, value: str | None) -> str | None:
        return sanitize_html(value) if value else value


class ServiceCreate(_DescriptionMixin):
    name: ServiceName
    summary: Summary
    image_id: uuid.UUID | None = None
    is_active: bool = True
    display_order: int = Field(default=0, ge=0, le=10_000)


class ServiceUpdate(_DescriptionMixin):
    """Only the fields sent are changed. Send `image_id: null` to remove the image."""

    name: ServiceName | None = None
    slug: Slug | None = None
    summary: Summary | None = None
    image_id: uuid.UUID | None = None
    is_active: bool | None = None
    display_order: int | None = Field(default=None, ge=0, le=10_000)


class ServiceRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    name: str
    slug: str
    summary: str
    description: str | None
    image: MediaRead | None
    is_active: bool
    display_order: int
    created_at: datetime
    updated_at: datetime


class ServiceQuery(PageParams):
    is_active: bool | None = None
    q: str | None = Field(default=None, max_length=100, description="Search by name")
