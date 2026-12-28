import uuid
from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field

from app.core.pagination import PageParams


class NotificationRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    type: str = Field(description="e.g. referral.received; use it to pick an icon")
    title: str
    body: str | None
    entity_type: str | None = Field(description="What to link to, e.g. booking or referral")
    entity_id: str | None
    read_at: datetime | None
    created_at: datetime


class UnreadCount(BaseModel):
    count: int


class MarkedRead(BaseModel):
    updated: int


class NotificationQuery(PageParams):
    unread: bool | None = Field(default=None, description="true: only unread")
