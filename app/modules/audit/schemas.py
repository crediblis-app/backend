import uuid
from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict

from app.core.pagination import PageParams
from app.modules.audit.models import AuditAction


class AuditLogRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    actor_id: uuid.UUID | None
    action: str
    entity_type: str
    entity_id: str
    details: dict[str, Any] | None
    created_at: datetime


class AuditLogQuery(PageParams):
    actor_id: uuid.UUID | None = None
    action: AuditAction | None = None
    entity_type: str | None = None
    entity_id: str | None = None
