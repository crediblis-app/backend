import uuid
from datetime import datetime
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from app.core.pagination import PageParams
from app.modules.auth.schemas import TokenPair
from app.modules.locations.schemas import LGARead, StateRead
from app.modules.professionals.models import DocumentKind, Profession, ProfessionalStatus
from app.modules.users.schemas import UserCreate, UserRead, UserSummary

LicenseNumber = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=3, max_length=50)
]
Workplace = Annotated[str, StringConstraints(strip_whitespace=True, min_length=2, max_length=200)]
Address = Annotated[str, StringConstraints(strip_whitespace=True, min_length=5, max_length=300)]
Bio = Annotated[str, StringConstraints(strip_whitespace=True, max_length=2000)]
Reason = Annotated[str, StringConstraints(strip_whitespace=True, min_length=3, max_length=500)]
Experience = Annotated[int, Field(ge=0, le=60)]


class _ProfileFields(BaseModel):
    profession: Profession
    license_number: LicenseNumber
    years_of_experience: Experience
    workplace: Workplace | None = None
    state_id: int = Field(description="State where they practise")
    lga_id: int | None = None
    address: Address
    bio: Bio | None = None


class ProfessionalRegister(UserCreate, _ProfileFields):
    """Account and professional details in one step. Documents are uploaded after signing in."""


class ProfessionalUpdate(BaseModel):
    """Only the fields sent are changed. Profession, licence number and location are locked
    once an admin has verified them."""

    profession: Profession | None = None
    license_number: LicenseNumber | None = None
    years_of_experience: Experience | None = None
    workplace: Workplace | None = None
    state_id: int | None = None
    lga_id: int | None = None
    address: Address | None = None
    bio: Bio | None = None


class StatusReason(BaseModel):
    reason: Reason


class DocumentRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    kind: DocumentKind
    content_type: str
    size_bytes: int
    original_filename: str | None
    created_at: datetime


class DocumentLink(BaseModel):
    url: str
    expires_in: int = Field(description="Seconds until the link stops working")


class ProfessionalRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    user: UserRead
    profession: Profession
    license_number: str
    years_of_experience: int
    workplace: str | None
    state: StateRead
    lga: LGARead | None
    address: str
    bio: str | None
    status: ProfessionalStatus
    status_note: str | None
    verified_by_id: uuid.UUID | None
    verified_at: datetime | None
    approved_by_id: uuid.UUID | None
    approved_at: datetime | None
    documents: list[DocumentRead]
    created_at: datetime
    updated_at: datetime


class ProfessionalSummary(BaseModel):
    """List item for staff."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    user: UserSummary
    profession: Profession
    years_of_experience: int
    workplace: str | None
    state: StateRead
    lga: LGARead | None
    status: ProfessionalStatus
    created_at: datetime


class ProfessionalRegistered(BaseModel):
    professional: ProfessionalRead
    tokens: TokenPair


class ProfessionalQuery(PageParams):
    status: ProfessionalStatus | None = None
    profession: Profession | None = None
    state_id: int | None = None
    q: str | None = Field(default=None, max_length=100, description="Search name or email")
