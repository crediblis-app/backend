import uuid
from datetime import datetime
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator

from app.core.pagination import PageParams
from app.modules.access.models import StateAccessStatus
from app.modules.locations.schemas import StateRead
from app.modules.users.schemas import AdminRead, UserSummary

Note = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500)]


class StateAccessRequestCreate(BaseModel):
    state_id: int
    note: Note | None = None


class StateAccessGrant(BaseModel):
    """One or more states to grant an admin in a single call."""

    state_ids: list[int] = Field(min_length=1, max_length=37)
    note: Note | None = None

    @field_validator("state_ids")
    @classmethod
    def _drop_duplicates(cls, value: list[int]) -> list[int]:
        return list(dict.fromkeys(value))


class StateAccessApprove(BaseModel):
    note: Note | None = None


class StateAccessReason(BaseModel):
    reason: Note


class ClinicalAccessUpdate(BaseModel):
    enabled: bool


class StateAccessRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    admin: UserSummary
    state: StateRead
    status: StateAccessStatus
    request_note: str | None
    decision_note: str | None
    decided_by_id: uuid.UUID | None
    decided_at: datetime | None
    created_at: datetime


class StateAccessGrantResult(BaseModel):
    granted: list[StateAccessRead]
    already_granted: list[StateRead]


class AccessSummary(BaseModel):
    """Everything an admin is currently allowed to do."""

    admin: AdminRead
    approved_states: list[StateRead]
    pending_requests: list[StateAccessRead]


class StateAccessQuery(PageParams):
    status: StateAccessStatus | None = None
    admin_id: uuid.UUID | None = None
    state_id: int | None = None
