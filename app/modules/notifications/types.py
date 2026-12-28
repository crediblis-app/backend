from enum import StrEnum


class EmailPolicy(StrEnum):
    NEVER = "never"  # in-app only
    DELAYED = "delayed"  # email if still unread after the delay and the user wasn't active
    IMMEDIATE = "immediate"  # always email (unless already read by the time the job runs)


class NotificationType(StrEnum):
    BOOKING_CREATED = "booking.created"
    BOOKING_ACCEPTED = "booking.accepted"
    BOOKING_PAID = "booking.paid"
    BOOKING_CANCELLED = "booking.cancelled"
    REFERRAL_RECEIVED = "referral.received"
    REFERRAL_ACCEPTED = "referral.accepted"
    REFERRAL_DECLINED = "referral.declined"
    REFERRAL_WITHDRAWN = "referral.withdrawn"
    CASE_NOTE_SUBMITTED = "case_note.submitted"
    CASE_NOTE_RETURNED = "case_note.returned"
    CASE_NOTE_REVIEWED = "case_note.reviewed"
    FOLLOW_UPS_DUE = "follow_up.due"
    APPLICATION_RECEIVED = "professional.application_received"
    APPLICATION_VERIFIED = "professional.verified"
    APPLICATION_APPROVED = "professional.approved"
    APPLICATION_REJECTED = "professional.rejected"
    PROFESSIONAL_SUSPENDED = "professional.suspended"
    PROFESSIONAL_REINSTATED = "professional.reinstated"
    PAYOUT_RECORDED = "payout.recorded"


EMAIL_POLICY: dict[NotificationType, EmailPolicy] = {
    NotificationType.BOOKING_CREATED: EmailPolicy.DELAYED,
    NotificationType.BOOKING_ACCEPTED: EmailPolicy.DELAYED,
    NotificationType.BOOKING_PAID: EmailPolicy.DELAYED,
    NotificationType.BOOKING_CANCELLED: EmailPolicy.DELAYED,
    NotificationType.REFERRAL_RECEIVED: EmailPolicy.DELAYED,
    NotificationType.REFERRAL_ACCEPTED: EmailPolicy.DELAYED,
    NotificationType.REFERRAL_DECLINED: EmailPolicy.DELAYED,
    NotificationType.REFERRAL_WITHDRAWN: EmailPolicy.DELAYED,
    NotificationType.CASE_NOTE_SUBMITTED: EmailPolicy.DELAYED,
    NotificationType.CASE_NOTE_RETURNED: EmailPolicy.DELAYED,
    NotificationType.CASE_NOTE_REVIEWED: EmailPolicy.NEVER,
    NotificationType.FOLLOW_UPS_DUE: EmailPolicy.DELAYED,
    NotificationType.APPLICATION_RECEIVED: EmailPolicy.DELAYED,
    NotificationType.APPLICATION_VERIFIED: EmailPolicy.NEVER,
    NotificationType.APPLICATION_APPROVED: EmailPolicy.IMMEDIATE,
    NotificationType.APPLICATION_REJECTED: EmailPolicy.IMMEDIATE,
    NotificationType.PROFESSIONAL_SUSPENDED: EmailPolicy.IMMEDIATE,
    NotificationType.PROFESSIONAL_REINSTATED: EmailPolicy.IMMEDIATE,
    NotificationType.PAYOUT_RECORDED: EmailPolicy.DELAYED,
}
