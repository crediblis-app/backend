import uuid
from datetime import datetime
from typing import Annotated, Self

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

from app.core.pagination import PageParams
from app.modules.bookings.models import BookingStatus, ReferralStatus, Sex
from app.modules.locations.schemas import LGARead, StateRead
from app.modules.professionals.models import Profession
from app.modules.users.schemas import PhoneNumber, UserSummary

FullName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=2, max_length=150)]
Complaint = Annotated[str, StringConstraints(strip_whitespace=True, min_length=5, max_length=2000)]
Address = Annotated[str, StringConstraints(strip_whitespace=True, min_length=5, max_length=300)]
Reason = Annotated[str, StringConstraints(strip_whitespace=True, min_length=3, max_length=500)]
Note = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500)]


# --------------------------------------------------------------------------- input


class BookingCreate(BaseModel):
    """Details of the person who needs care (they may not be the account holder)."""

    service_id: uuid.UUID | None = None
    complaint: Complaint | None = Field(default=None, description="Symptoms or reason")
    full_name: FullName
    sex: Sex
    age: int = Field(ge=0, le=120)
    phone_number: PhoneNumber
    state_id: int
    lga_id: int
    address: Address | None = None

    @model_validator(mode="after")
    def _service_or_complaint(self) -> Self:
        if self.service_id is None and not self.complaint:
            raise ValueError("Choose a service or describe the complaint")
        return self


class CancelRequest(BaseModel):
    reason: Reason | None = None


class StaffCancelRequest(BaseModel):
    reason: Reason


class ReferRequest(BaseModel):
    professional_id: uuid.UUID
    fee_kobo: int = Field(
        gt=0, le=100_000_000, description="Fee the patient pays, in kobo (₦1 = 100 kobo)"
    )
    note: Note | None = Field(default=None, description="Shown to the professional")


class ReasonRequest(BaseModel):
    reason: Reason


class ConfirmPaymentRequest(BaseModel):
    note: Note | None = Field(
        default=None, description="How it was paid, e.g. bank transfer reference"
    )


# --------------------------------------------------------------------------- output


class ServiceRef(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    name: str
    slug: str


class ProfessionalRef(BaseModel):
    """A professional as shown on a booking."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    first_name: str
    last_name: str
    profession: Profession
    state: StateRead


class ReferralRead(BaseModel):
    """A referral as staff see it."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    professional: ProfessionalRef
    referred_by_id: uuid.UUID | None
    status: ReferralStatus
    note: str | None
    response_reason: str | None
    responded_at: datetime | None
    created_at: datetime


class _BookingBase(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    reference: str
    service: ServiceRef | None
    complaint: str | None
    full_name: str
    sex: Sex
    age: int
    state: StateRead
    lga: LGARead
    status: BookingStatus
    fee_kobo: int | None
    created_at: datetime


class PatientBookingRead(_BookingBase):
    phone_number: str
    address: str | None
    professional: ProfessionalRef | None = Field(
        description="Shown once a professional has accepted"
    )
    cancellation_reason: str | None
    cancelled_at: datetime | None


class StaffBookingSummary(_BookingBase):
    patient: UserSummary
    phone_number: str


class StaffBookingRead(StaffBookingSummary):
    address: str | None
    referrals: list[ReferralRead]
    cancellation_reason: str | None
    cancelled_by_id: uuid.UUID | None
    cancelled_at: datetime | None
    payment_confirmed_by_id: uuid.UUID | None
    payment_confirmed_at: datetime | None
    payment_note: str | None
    updated_at: datetime


class ProfessionalReferralRead(BaseModel):
    """A referral as the professional sees it. Contact details appear only after accepting."""

    id: uuid.UUID
    status: ReferralStatus
    note: str | None
    response_reason: str | None
    responded_at: datetime | None
    created_at: datetime
    booking_reference: str
    booking_status: BookingStatus = Field(description="Consult once the booking is 'paid'")
    service: ServiceRef | None
    complaint: str | None
    full_name: str
    sex: Sex
    age: int
    state: StateRead
    lga: LGARead
    fee_kobo: int | None
    phone_number: str | None = Field(description="Visible after you accept")
    address: str | None = Field(description="Visible after you accept")


class CandidateRead(BaseModel):
    """An approved professional who can be referred the booking (any state)."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    first_name: str
    last_name: str
    profession: Profession
    years_of_experience: int
    workplace: str | None
    state: StateRead
    lga: LGARead | None


# --------------------------------------------------------------------------- queries


class PatientBookingQuery(PageParams):
    status: BookingStatus | None = None


class StaffBookingQuery(PageParams):
    status: BookingStatus | None = None
    state_id: int | None = None
    service_id: uuid.UUID | None = None
    q: str | None = Field(
        default=None, max_length=100, description="Search reference, name or phone"
    )


class ReferralQuery(PageParams):
    status: ReferralStatus | None = None


class CandidateQuery(PageParams):
    profession: Profession | None = None
    state_id: int | None = None
    q: str | None = Field(default=None, max_length=100, description="Search name")
