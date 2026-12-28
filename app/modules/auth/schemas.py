from typing import Literal

from pydantic import BaseModel, EmailStr, Field

from app.modules.users.schemas import Password, UserRead


class LoginRequest(BaseModel):
    email: EmailStr
    password: str


class RefreshRequest(BaseModel):
    refresh_token: str


class TokenPair(BaseModel):
    access_token: str
    refresh_token: str
    token_type: Literal["bearer"] = "bearer"  # noqa: S105
    expires_in: int


class AuthResult(BaseModel):
    user: UserRead
    tokens: TokenPair


class TokenRequest(BaseModel):
    token: str = Field(min_length=10, max_length=2000, description="From the emailed link")


class CodeRequest(BaseModel):
    code: str = Field(pattern=r"^\d{6}$", description="The 6-digit code from the email")


class EmailRequest(BaseModel):
    email: EmailStr


class NewPasswordRequest(TokenRequest):
    password: Password


class ChangePasswordRequest(BaseModel):
    current_password: str = Field(max_length=128)
    new_password: Password


class ChangeEmailRequest(BaseModel):
    new_email: EmailStr
    password: str = Field(max_length=128, description="Your current password, to confirm")
