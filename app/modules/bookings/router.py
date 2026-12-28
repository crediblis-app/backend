import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Query, status
from fastapi.responses import JSONResponse

from app.core.deps import DbSession, StaffUser, require_roles
from app.core.pagination import Page
from app.core.responses import ApiResponse, success_response
from app.modules.bookings import service
from app.modules.bookings.models import Booking, Referral, ReferralStatus
from app.modules.bookings.schemas import (
    BookingCreate,
    CancelRequest,
    CandidateQuery,
    CandidateRead,
    ConfirmPaymentRequest,
    PatientBookingQuery,
    PatientBookingRead,
    ProfessionalReferralRead,
    ReasonRequest,
    ReferralQuery,
    ReferRequest,
    StaffBookingQuery,
    StaffBookingRead,
    StaffBookingSummary,
    StaffCancelRequest,
)
from app.modules.professionals import service as professionals_service
from app.modules.users.models import User, UserRole

router = APIRouter(tags=["Bookings"])

PatientUser = Annotated[User, Depends(require_roles(UserRole.PATIENT))]
ProfessionalUser = Annotated[User, Depends(require_roles(UserRole.PROFESSIONAL))]


def _patient_read(booking: Booking) -> PatientBookingRead:
    return PatientBookingRead.model_validate(booking)


def _staff_read(booking: Booking) -> StaffBookingRead:
    return StaffBookingRead.model_validate(booking)


def _referral_read(referral: Referral) -> ProfessionalReferralRead:
    booking = referral.booking
    show_contact = referral.status is ReferralStatus.ACCEPTED
    return ProfessionalReferralRead.model_validate(
        {
            "id": referral.id,
            "status": referral.status,
            "note": referral.note,
            "response_reason": referral.response_reason,
            "responded_at": referral.responded_at,
            "created_at": referral.created_at,
            "booking_reference": booking.reference,
            "booking_status": booking.status,
            "service": booking.service,
            "complaint": booking.complaint,
            "full_name": booking.full_name,
            "sex": booking.sex,
            "age": booking.age,
            "state": booking.state,
            "lga": booking.lga,
            "fee_kobo": booking.fee_kobo,
            "phone_number": booking.phone_number if show_contact else None,
            "address": booking.address if show_contact else None,
        },
        from_attributes=True,
    )


# --------------------------------------------------------------------------- patients


@router.post(
    "/bookings",
    response_model=ApiResponse[PatientBookingRead],
    status_code=status.HTTP_201_CREATED,
    summary="Book a service or consultation (patient)",
)
async def create_booking(payload: BookingCreate, user: PatientUser, db: DbSession) -> JSONResponse:
    booking = await service.create_booking(db, user, payload)
    return success_response(
        _patient_read(booking),
        "Booking received. We will match you with a professional shortly.",
        status.HTTP_201_CREATED,
    )


@router.get(
    "/bookings",
    response_model=ApiResponse[Page[PatientBookingRead]],
    summary="My bookings (patient)",
)
async def my_bookings(
    params: Annotated[PatientBookingQuery, Query()], user: PatientUser, db: DbSession
) -> JSONResponse:
    items, total = await service.list_my_bookings(db, user, params)
    page = Page.build([_patient_read(b) for b in items], total, params)
    return success_response(page, "Bookings retrieved")


@router.get(
    "/bookings/{booking_id}",
    response_model=ApiResponse[PatientBookingRead],
    summary="One of my bookings (patient)",
)
async def my_booking(booking_id: uuid.UUID, user: PatientUser, db: DbSession) -> JSONResponse:
    booking = await service.get_my_booking(db, user, booking_id)
    return success_response(_patient_read(booking), "Booking retrieved")


@router.post(
    "/bookings/{booking_id}/cancel",
    response_model=ApiResponse[PatientBookingRead],
    summary="Cancel one of my bookings before payment (patient)",
)
async def cancel_my_booking(
    booking_id: uuid.UUID, payload: CancelRequest, user: PatientUser, db: DbSession
) -> JSONResponse:
    booking = await service.get_my_booking(db, user, booking_id)
    booking = await service.cancel(db, user, booking, payload.reason)
    return success_response(_patient_read(booking), "Booking cancelled")


# --------------------------------------------------------------------------- staff


@router.get(
    "/manage/bookings",
    response_model=ApiResponse[Page[StaffBookingSummary]],
    summary="Bookings in the states you can access (director/admin)",
)
async def list_bookings(
    params: Annotated[StaffBookingQuery, Query()], staff: StaffUser, db: DbSession
) -> JSONResponse:
    items, total = await service.list_for_staff(db, staff, params)
    page = Page.build([StaffBookingSummary.model_validate(b) for b in items], total, params)
    return success_response(page, "Bookings retrieved")


@router.get(
    "/manage/bookings/{booking_id}",
    response_model=ApiResponse[StaffBookingRead],
    summary="A booking with its referral history (director/admin)",
)
async def get_booking(booking_id: uuid.UUID, staff: StaffUser, db: DbSession) -> JSONResponse:
    booking = await service.get_for_staff(db, staff, booking_id)
    return success_response(_staff_read(booking), "Booking retrieved")


@router.get(
    "/manage/bookings/{booking_id}/candidates",
    response_model=ApiResponse[Page[CandidateRead]],
    summary="Approved professionals (any state) who can take this booking (director/admin)",
)
async def list_candidates(
    booking_id: uuid.UUID,
    params: Annotated[CandidateQuery, Query()],
    staff: StaffUser,
    db: DbSession,
) -> JSONResponse:
    booking = await service.get_for_staff(db, staff, booking_id)
    items, total = await service.list_candidates(db, booking, params)
    page = Page.build([CandidateRead.model_validate(p) for p in items], total, params)
    return success_response(page, "Candidates retrieved")


@router.post(
    "/manage/bookings/{booking_id}/refer",
    response_model=ApiResponse[StaffBookingRead],
    summary="Set the fee and refer the booking to a professional (director/admin)",
)
async def refer_booking(
    booking_id: uuid.UUID, payload: ReferRequest, staff: StaffUser, db: DbSession
) -> JSONResponse:
    booking = await service.get_for_staff(db, staff, booking_id)
    booking = await service.refer(db, staff, booking, payload)
    return success_response(_staff_read(booking), "Booking referred")


@router.post(
    "/manage/bookings/{booking_id}/withdraw-referral",
    response_model=ApiResponse[StaffBookingRead],
    summary="Take the booking back from its professional (director/admin)",
)
async def withdraw_referral(
    booking_id: uuid.UUID, payload: ReasonRequest, staff: StaffUser, db: DbSession
) -> JSONResponse:
    booking = await service.get_for_staff(db, staff, booking_id)
    booking = await service.withdraw_referral(db, staff, booking, payload.reason)
    return success_response(_staff_read(booking), "Referral withdrawn")


@router.post(
    "/manage/bookings/{booking_id}/confirm-payment",
    response_model=ApiResponse[StaffBookingRead],
    summary="Record that the patient has paid outside the platform (director/admin)",
)
async def confirm_payment(
    booking_id: uuid.UUID, payload: ConfirmPaymentRequest, staff: StaffUser, db: DbSession
) -> JSONResponse:
    booking = await service.get_for_staff(db, staff, booking_id)
    booking = await service.confirm_payment(db, staff, booking, payload.note)
    return success_response(_staff_read(booking), "Payment confirmed")


@router.post(
    "/manage/bookings/{booking_id}/cancel",
    response_model=ApiResponse[StaffBookingRead],
    summary="Cancel a booking before payment (director/admin)",
)
async def cancel_booking(
    booking_id: uuid.UUID, payload: StaffCancelRequest, staff: StaffUser, db: DbSession
) -> JSONResponse:
    booking = await service.get_for_staff(db, staff, booking_id)
    booking = await service.cancel(db, staff, booking, payload.reason)
    return success_response(_staff_read(booking), "Booking cancelled")


# --------------------------------------------------------------------------- professionals


@router.get(
    "/professionals/me/referrals",
    response_model=ApiResponse[Page[ProfessionalReferralRead]],
    summary="Referrals sent to me (professional)",
)
async def my_referrals(
    params: Annotated[ReferralQuery, Query()], user: ProfessionalUser, db: DbSession
) -> JSONResponse:
    profile = await professionals_service.get_my_profile(db, user)
    items, total = await service.list_my_referrals(db, profile, params)
    page = Page.build([_referral_read(r) for r in items], total, params)
    return success_response(page, "Referrals retrieved")


@router.get(
    "/professionals/me/referrals/{referral_id}",
    response_model=ApiResponse[ProfessionalReferralRead],
    summary="One referral (professional)",
)
async def my_referral(
    referral_id: uuid.UUID, user: ProfessionalUser, db: DbSession
) -> JSONResponse:
    profile = await professionals_service.get_my_profile(db, user)
    referral = await service.get_my_referral(db, profile, referral_id)
    return success_response(_referral_read(referral), "Referral retrieved")


@router.post(
    "/professionals/me/referrals/{referral_id}/accept",
    response_model=ApiResponse[ProfessionalReferralRead],
    summary="Accept a referral (professional)",
)
async def accept_referral(
    referral_id: uuid.UUID, user: ProfessionalUser, db: DbSession
) -> JSONResponse:
    profile = await professionals_service.get_my_profile(db, user)
    referral = await service.get_my_referral(db, profile, referral_id)
    referral = await service.accept(db, profile, referral)
    return success_response(_referral_read(referral), "Referral accepted")


@router.post(
    "/professionals/me/referrals/{referral_id}/decline",
    response_model=ApiResponse[ProfessionalReferralRead],
    summary="Decline a referral (professional)",
)
async def decline_referral(
    referral_id: uuid.UUID, payload: ReasonRequest, user: ProfessionalUser, db: DbSession
) -> JSONResponse:
    profile = await professionals_service.get_my_profile(db, user)
    referral = await service.get_my_referral(db, profile, referral_id)
    referral = await service.decline(db, profile, referral, payload.reason)
    return success_response(_referral_read(referral), "Referral declined")
