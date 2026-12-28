import uuid
from datetime import date, datetime
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from app.core.pagination import PageParams
from app.modules.bookings.models import BookingStatus
from app.modules.follow_ups.models import FollowUpStatus
from app.modules.locations.schemas import StateRead

Purpose = Annotated[str, StringConstraints(strip_whitespace=True, min_length=3, max_length=500)]
Outcome = Annotated[str, StringConstraints(strip_whitespace=True, min_length=3, max_length=2000)]


class FollowUpCreate(BaseModel):
    due_on: date
    purpose: Purpose


class FollowUpUpdate(BaseModel):
    due_on: date | None = None
    purpose: Purpose | None = None


class FollowUpComplete(BaseModel):
    outcome: Outcome


class FollowUpCancel(BaseModel):
    reason: Outcome


class FollowUpBooking(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    reference: str
    full_name: str
    phone_number: str
    state: StateRead
    status: BookingStatus


class FollowUpRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    booking: FollowUpBooking
    due_on: date
    purpose: str
    status: FollowUpStatus
    outcome: str | None
    created_by_id: uuid.UUID | None
    closed_by_id: uuid.UUID | None
    closed_at: datetime | None
    created_at: datetime
    updated_at: datetime


class FollowUpQuery(PageParams):
    status: FollowUpStatus | None = None
    state_id: int | None = None
    booking_id: uuid.UUID | None = None
    due_before: date | None = Field(default=None, description="Due on or before this date")
    overdue: bool | None = Field(default=None, description="Pending and due before today")
