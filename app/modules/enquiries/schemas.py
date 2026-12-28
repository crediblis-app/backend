import uuid
from datetime import datetime
from typing import Annotated

from pydantic import BaseModel, ConfigDict, EmailStr, Field, StringConstraints

from app.core.pagination import PageParams
from app.modules.enquiries.models import CompanySize, EnquiryKind, EnquiryStatus
from app.modules.locations.schemas import StateRead
from app.modules.users.schemas import PhoneNumber, UserSummary

FullName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=2, max_length=150)]
Subject = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
Message = Annotated[str, StringConstraints(strip_whitespace=True, min_length=10, max_length=5000)]
CompanyName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=2, max_length=200)]
StaffNote = Annotated[str, StringConstraints(strip_whitespace=True, max_length=5000)]


class _SpamTrap(BaseModel):
    website: str | None = Field(
        default=None,
        max_length=200,
        description="Spam trap: render as a hidden field and leave empty. Bots fill it in.",
    )


class ContactMessageCreate(_SpamTrap):
    full_name: FullName
    email: EmailStr
    phone_number: PhoneNumber | None = None
    subject: Subject
    message: Message


class CorporateEnquiryCreate(_SpamTrap):
    company_name: CompanyName
    full_name: FullName = Field(description="Contact person")
    email: EmailStr
    phone_number: PhoneNumber
    company_size: CompanySize
    state_id: int | None = Field(default=None, description="Where the company is based")
    message: Message


class EnquiryUpdate(BaseModel):
    status: EnquiryStatus | None = None
    staff_note: StaffNote | None = None


class EnquiryRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    kind: EnquiryKind
    status: EnquiryStatus
    full_name: str
    email: str
    phone_number: str | None
    subject: str | None
    message: str
    company_name: str | None
    company_size: CompanySize | None
    state: StateRead | None
    handled_by: UserSummary | None
    handled_at: datetime | None
    staff_note: str | None
    created_at: datetime


class EnquiryQuery(PageParams):
    kind: EnquiryKind | None = None
    status: EnquiryStatus | None = None
    q: str | None = Field(default=None, max_length=100, description="Search name, email or company")
