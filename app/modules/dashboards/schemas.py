from datetime import date, datetime, timedelta
from typing import Self

from pydantic import BaseModel, Field, model_validator

from app.core.clock import local_today
from app.modules.locations.schemas import StateRead
from app.modules.payouts.schemas import EarningsSummary, PayoutRead
from app.modules.professionals.models import ProfessionalStatus

MAX_PERIOD_DAYS = 366
DEFAULT_PERIOD_DAYS = 30


class PeriodQuery(BaseModel):
    """Inclusive local dates (APP_TIMEZONE). Defaults to the last 30 days."""

    date_from: date | None = None
    date_to: date | None = None

    @model_validator(mode="after")
    def _defaults_and_bounds(self) -> Self:
        self.date_to = self.date_to or local_today()
        self.date_from = self.date_from or self.date_to - timedelta(days=DEFAULT_PERIOD_DAYS - 1)
        if self.date_from > self.date_to:
            raise ValueError("date_from must be on or before date_to")
        if (self.date_to - self.date_from).days + 1 > MAX_PERIOD_DAYS:
            raise ValueError(f"The period can be at most {MAX_PERIOD_DAYS} days")
        return self


class Period(BaseModel):
    date_from: date
    date_to: date
    timezone: str


# --------------------------------------------------------------------------- director


class DailyCount(BaseModel):
    day: date
    count: int


class BookingStats(BaseModel):
    created: int = Field(description="Bookings made in the period")
    by_status: dict[str, int] = Field(description="Current status of those bookings")
    consultations: int = Field(description="Consultations recorded (case notes) in the period")
    daily: list[DailyCount] = Field(description="Bookings made per local day")


class StateStats(BaseModel):
    state: StateRead
    bookings: int
    completed: int
    cancelled: int
    in_progress: int


class MoneyStats(BaseModel):
    fees_confirmed_kobo: int = Field(description="Booking payments confirmed in the period")
    earnings_accrued_kobo: int = Field(description="Owed to professionals for the period's work")
    payouts_kobo: int = Field(description="Paid to professionals in the period (not voided)")
    outstanding_kobo: int = Field(description="Owed to professionals right now, all time")


class ProfessionalStats(BaseModel):
    by_status: dict[str, int]
    awaiting_review: int = Field(description="Pending or verified applications")
    registered: int = Field(description="Registered in the period")


class PeopleStats(BaseModel):
    patients: int
    new_patients: int = Field(description="Signed up in the period")
    active_admins: int


class CareStats(BaseModel):
    case_notes_awaiting_review: int
    follow_ups_pending: int
    follow_ups_overdue: int


class EnquiryStats(BaseModel):
    received: int = Field(description="Received in the period")
    open: int = Field(description="New or in progress, all time")


class DirectorDashboard(BaseModel):
    period: Period
    bookings: BookingStats
    states: list[StateStats] = Field(
        description="States with bookings in the period, busiest first"
    )
    money: MoneyStats
    professionals: ProfessionalStats
    people: PeopleStats
    care: CareStats
    enquiries: EnquiryStats
    states_without_admin: list[StateRead] = Field(
        description="No admin is approved for these states, so their work falls to the Director"
    )
    generated_at: datetime


# --------------------------------------------------------------------------- admin


class QueueItem(BaseModel):
    count: int
    oldest_at: datetime | None = Field(description="How long the oldest one has waited")


class AdminDashboard(BaseModel):
    """Work waiting in the states you can access."""

    states: list[StateRead] | None = Field(description="Your states; null means all (Director)")
    bookings_to_refer: QueueItem
    referrals_awaiting_response: QueueItem
    bookings_awaiting_payment: QueueItem
    bookings_awaiting_consultation: QueueItem
    applications_to_review: QueueItem
    case_notes_to_review: QueueItem | None = Field(description="Null without clinical access")
    follow_ups_due_today: int
    follow_ups_overdue: int
    professionals_owed: int
    owed_kobo: int
    open_enquiries: int
    unread_notifications: int


# --------------------------------------------------------------------------- professional


class ProfessionalDashboard(BaseModel):
    status: ProfessionalStatus
    status_note: str | None
    referrals_awaiting_response: int
    bookings_awaiting_payment: int
    ready_to_consult: int = Field(description="Paid bookings waiting for your case note")
    case_notes_to_correct: int = Field(description="Returned by a reviewer")
    completed_this_month: int
    completed_total: int
    earnings: EarningsSummary
    last_payout: PayoutRead | None
    unread_notifications: int


# --------------------------------------------------------------------------- patient


class PatientDashboard(BaseModel):
    bookings_by_status: dict[str, int]
    awaiting_payment: int
    unread_notifications: int
