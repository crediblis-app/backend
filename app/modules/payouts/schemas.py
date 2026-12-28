import uuid
from datetime import date, datetime
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from app.core.pagination import PageParams
from app.modules.bookings.schemas import ProfessionalRef
from app.modules.payouts.models import EarningStatus, PayoutMethod, PayoutStatus

BankName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=2, max_length=100)]
AccountNumber = Annotated[str, StringConstraints(pattern=r"^[0-9]{10}$")]
AccountName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=2, max_length=150)]
Note = Annotated[str, StringConstraints(strip_whitespace=True, min_length=3, max_length=500)]
Reference = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]


# --------------------------------------------------------------------------- input


class PayoutAccountWrite(BaseModel):
    bank_name: BankName
    account_number: AccountNumber = Field(description="10-digit NUBAN")
    account_name: AccountName


class EarningAdjust(BaseModel):
    amount_kobo: int = Field(ge=0, le=100_000_000)
    note: Note = Field(description="Why the amount changed")


class PayoutCreate(BaseModel):
    professional_id: uuid.UUID
    earning_ids: list[uuid.UUID] = Field(min_length=1, max_length=200)
    method: PayoutMethod
    reference: Reference | None = None
    paid_on: date
    note: Note | None = None


class VoidRequest(BaseModel):
    reason: Note


# --------------------------------------------------------------------------- output


class PayoutAccountRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    bank_name: str
    account_number: str
    account_name: str
    updated_at: datetime


class EarningBooking(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    reference: str
    full_name: str
    fee_kobo: int | None


class EarningRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    booking: EarningBooking
    amount_kobo: int
    status: EarningStatus
    payout_id: uuid.UUID | None
    adjustment_note: str | None
    created_at: datetime


class StaffEarningRead(EarningRead):
    professional: ProfessionalRef
    adjusted_by_id: uuid.UUID | None
    updated_at: datetime


class PayoutEarning(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    booking: EarningBooking
    amount_kobo: int


class PayoutRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    amount_kobo: int
    method: PayoutMethod
    reference: str | None
    paid_on: date
    note: str | None
    bank_name: str | None
    account_number: str | None
    account_name: str | None
    status: PayoutStatus
    earnings: list[PayoutEarning] = Field(description="Empty once voided")
    created_at: datetime


class StaffPayoutRead(PayoutRead):
    professional: ProfessionalRef
    recorded_by_id: uuid.UUID | None
    voided_by_id: uuid.UUID | None
    voided_at: datetime | None
    void_reason: str | None
    updated_at: datetime


class EarningsSummary(BaseModel):
    unpaid_count: int
    unpaid_kobo: int
    paid_kobo: int


class BalanceRead(BaseModel):
    """A professional who is owed money."""

    professional: ProfessionalRef
    unpaid_count: int
    unpaid_kobo: int
    has_payout_account: bool


# --------------------------------------------------------------------------- queries


class EarningQuery(PageParams):
    status: EarningStatus | None = None


class StaffEarningQuery(EarningQuery):
    professional_id: uuid.UUID | None = None


class PayoutQuery(PageParams):
    status: PayoutStatus | None = None


class StaffPayoutQuery(PayoutQuery):
    professional_id: uuid.UUID | None = None
    state_id: int | None = None


class BalanceQuery(PageParams):
    state_id: int | None = None
