import uuid
from datetime import datetime

from pydantic import BaseModel, ConfigDict

from app.core.pagination import PageParams


class MediaRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    url: str
    content_type: str
    size_bytes: int
    original_filename: str | None
    uploaded_by_id: uuid.UUID | None
    created_at: datetime


class MediaQuery(PageParams):
    uploaded_by_id: uuid.UUID | None = None
