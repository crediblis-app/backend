import uuid
from datetime import datetime
from typing import Annotated

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, StringConstraints

from app.core.pagination import PageParams
from app.modules.bookings.models import BookingStatus, Sex
from app.modules.bookings.schemas import ProfessionalRef, ServiceRef
from app.modules.case_notes.models import CaseNoteStatus, ConsultationMode
from app.modules.locations.schemas import LGARead, StateRead

Clinical = Annotated[str, StringConstraints(strip_whitespace=True, min_length=2, max_length=5000)]
Comment = Annotated[str, StringConstraints(strip_whitespace=True, min_length=3, max_length=1000)]
Purpose = Annotated[str, StringConstraints(strip_whitespace=True, min_length=3, max_length=500)]


class CaseNoteCreate(BaseModel):
    consulted_at: AwareDatetime = Field(
        description="When the consultation took place (with UTC offset)"
    )
    mode: ConsultationMode
    presenting_complaint: Clinical
    history: Clinical | None = None
    examination: Clinical | None = None
    assessment: Clinical = Field(description="Diagnosis or clinical impression")
    plan: Clinical = Field(description="Treatment, advice and any onward referral")
    prescriptions: Clinical | None = None
    follow_up_in_days: int | None = Field(
        default=None, ge=1, le=365, description="Recommend a follow-up this many days after"
    )
    follow_up_reason: Purpose | None = None


class CaseNoteUpdate(BaseModel):
    """Changes after a reviewer returned the note. Saving resubmits it."""

    consulted_at: AwareDatetime | None = None
    mode: ConsultationMode | None = None
    presenting_complaint: Clinical | None = None
    history: Clinical | None = None
    examination: Clinical | None = None
    assessment: Clinical | None = None
    plan: Clinical | None = None
    prescriptions: Clinical | None = None


class ReviewRequest(BaseModel):
    comment: Comment | None = None


class ReturnRequest(BaseModel):
    comment: Comment = Field(description="What the professional should change")


class CaseNoteBooking(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    reference: str
    status: BookingStatus
    service: ServiceRef | None
    complaint: str | None
    full_name: str
    sex: Sex
    age: int
    state: StateRead
    lga: LGARead


class CaseNoteSummary(BaseModel):
    """List entry: who and when, no clinical content."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    booking: CaseNoteBooking
    professional: ProfessionalRef
    consulted_at: datetime
    mode: ConsultationMode
    status: CaseNoteStatus
    submitted_at: datetime


class CaseNoteRead(CaseNoteSummary):
    presenting_complaint: str
    history: str | None
    examination: str | None
    assessment: str
    plan: str
    prescriptions: str | None
    follow_up_in_days: int | None
    review_comment: str | None
    reviewed_by_id: uuid.UUID | None
    reviewed_at: datetime | None
    created_at: datetime
    updated_at: datetime


class CaseNoteQuery(PageParams):
    status: CaseNoteStatus | None = None
    state_id: int | None = None
    booking_id: uuid.UUID | None = None
    professional_id: uuid.UUID | None = None
