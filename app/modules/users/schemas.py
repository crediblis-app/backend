import uuid
from datetime import datetime
from typing import Annotated

from pydantic import BaseModel, ConfigDict, EmailStr, Field, StringConstraints

from app.modules.users.models import UserRole

Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]
PhoneNumber = Annotated[str, StringConstraints(strip_whitespace=True, pattern=r"^\+?[0-9]{10,15}$")]
Password = Annotated[str, Field(min_length=8, max_length=128)]


class UserCreate(BaseModel):
    email: EmailStr
    phone_number: PhoneNumber
    first_name: Name
    last_name: Name
    password: Password


class AdminCreate(BaseModel):
    """Leave out `password` to send an invite link (recommended): the admin sets their own
    password, which also verifies their email. With a password, a verification email is sent."""

    email: EmailStr
    phone_number: PhoneNumber
    first_name: Name
    last_name: Name
    password: Password | None = None


class UserUpdate(BaseModel):
    phone_number: PhoneNumber | None = None
    first_name: Name | None = None
    last_name: Name | None = None


class UserRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    email: EmailStr
    phone_number: str
    first_name: str
    last_name: str
    role: UserRole
    is_active: bool
    email_verified: bool
    pending_email: str | None = Field(description="New address waiting for confirmation")
    created_at: datetime


class UserSummary(BaseModel):
    """Minimal user reference embedded in other resources."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    first_name: str
    last_name: str
    email: EmailStr


class AdminRead(UserRead):
    can_view_clinical_records: bool
    last_login_at: datetime | None


class AdminStatusUpdate(BaseModel):
    is_active: bool
