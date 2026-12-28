import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Query, status
from fastapi.responses import JSONResponse

from app.core.deps import DbSession, StaffUser, require_roles
from app.core.pagination import Page
from app.core.responses import ApiResponse, success_response
from app.modules.bookings import service as bookings_service
from app.modules.case_notes import service
from app.modules.case_notes.schemas import (
    CaseNoteCreate,
    CaseNoteQuery,
    CaseNoteRead,
    CaseNoteSummary,
    CaseNoteUpdate,
    ReturnRequest,
    ReviewRequest,
)
from app.modules.professionals import service as professionals_service
from app.modules.users.models import User, UserRole

router = APIRouter(tags=["Case notes"])

ProfessionalUser = Annotated[User, Depends(require_roles(UserRole.PROFESSIONAL))]
NOTE_PATH = "/professionals/me/referrals/{referral_id}/case-note"


# --------------------------------------------------------------------------- professionals


@router.post(
    NOTE_PATH,
    response_model=ApiResponse[CaseNoteRead],
    status_code=status.HTTP_201_CREATED,
    summary="Submit the case note for a paid consultation; completes the booking (professional)",
)
async def submit_case_note(
    referral_id: uuid.UUID, payload: CaseNoteCreate, user: ProfessionalUser, db: DbSession
) -> JSONResponse:
    profile = await professionals_service.get_my_profile(db, user)
    referral = await bookings_service.get_my_referral(db, profile, referral_id)
    note = await service.submit(db, profile, referral, payload)
    return success_response(
        CaseNoteRead.model_validate(note), "Case note submitted", status.HTTP_201_CREATED
    )


@router.get(
    NOTE_PATH,
    response_model=ApiResponse[CaseNoteRead],
    summary="My case note for a referral (professional)",
)
async def my_case_note(
    referral_id: uuid.UUID, user: ProfessionalUser, db: DbSession
) -> JSONResponse:
    profile = await professionals_service.get_my_profile(db, user)
    referral = await bookings_service.get_my_referral(db, profile, referral_id)
    note = await service.get_mine(db, profile, referral)
    return success_response(CaseNoteRead.model_validate(note), "Case note retrieved")


@router.patch(
    NOTE_PATH,
    response_model=ApiResponse[CaseNoteRead],
    summary="Correct a returned case note and resubmit it (professional)",
)
async def amend_case_note(
    referral_id: uuid.UUID, payload: CaseNoteUpdate, user: ProfessionalUser, db: DbSession
) -> JSONResponse:
    profile = await professionals_service.get_my_profile(db, user)
    referral = await bookings_service.get_my_referral(db, profile, referral_id)
    note = await service.get_mine(db, profile, referral)
    note = await service.amend(db, profile, note, payload)
    return success_response(CaseNoteRead.model_validate(note), "Case note resubmitted")


# --------------------------------------------------------------------------- staff


@router.get(
    "/manage/case-notes",
    response_model=ApiResponse[Page[CaseNoteSummary]],
    summary="Case notes in your states, without clinical content (clinical access needed)",
)
async def list_case_notes(
    params: Annotated[CaseNoteQuery, Query()], staff: StaffUser, db: DbSession
) -> JSONResponse:
    items, total = await service.list_for_staff(db, staff, params)
    page = Page.build([CaseNoteSummary.model_validate(n) for n in items], total, params)
    return success_response(page, "Case notes retrieved")


@router.get(
    "/manage/case-notes/{note_id}",
    response_model=ApiResponse[CaseNoteRead],
    summary="Open a case note in full; the view is audited (clinical access needed)",
)
async def get_case_note(note_id: uuid.UUID, staff: StaffUser, db: DbSession) -> JSONResponse:
    note = await service.view_for_staff(db, staff, note_id)
    return success_response(CaseNoteRead.model_validate(note), "Case note retrieved")


@router.post(
    "/manage/case-notes/{note_id}/review",
    response_model=ApiResponse[CaseNoteRead],
    summary="Accept a case note after review (clinical access needed)",
)
async def review_case_note(
    note_id: uuid.UUID, payload: ReviewRequest, staff: StaffUser, db: DbSession
) -> JSONResponse:
    note = await service.review(db, staff, note_id, payload.comment)
    return success_response(CaseNoteRead.model_validate(note), "Case note reviewed")


@router.post(
    "/manage/case-notes/{note_id}/return",
    response_model=ApiResponse[CaseNoteRead],
    summary="Send a case note back to the professional for changes (clinical access needed)",
)
async def return_case_note(
    note_id: uuid.UUID, payload: ReturnRequest, staff: StaffUser, db: DbSession
) -> JSONResponse:
    note = await service.return_for_changes(db, staff, note_id, payload.comment)
    return success_response(CaseNoteRead.model_validate(note), "Case note returned for changes")
