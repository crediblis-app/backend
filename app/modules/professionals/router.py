import uuid
from typing import Annotated

from fastapi import APIRouter, BackgroundTasks, Depends, File, Form, Query, UploadFile, status
from fastapi.responses import JSONResponse

from app.core.deps import DbSession, Mailer, SessionFactory, StaffUser, require_roles
from app.core.pagination import Page
from app.core.responses import ApiResponse, success_response
from app.core.storage import PrivateStorage, get_private_storage
from app.modules.outbox import service as outbox
from app.modules.professionals import service
from app.modules.professionals.models import DocumentKind, ProfessionalProfile
from app.modules.professionals.schemas import (
    DocumentLink,
    ProfessionalQuery,
    ProfessionalRead,
    ProfessionalRegister,
    ProfessionalRegistered,
    ProfessionalSummary,
    ProfessionalUpdate,
    StatusReason,
)
from app.modules.security import rate_limit
from app.modules.users.models import User, UserRole

router = APIRouter(tags=["Professionals"])

ProfessionalUser = Annotated[User, Depends(require_roles(UserRole.PROFESSIONAL))]
Private = Annotated[PrivateStorage, Depends(get_private_storage)]


def _read(profile: ProfessionalProfile) -> ProfessionalRead:
    return ProfessionalRead.model_validate(profile)


# --------------------------------------------------------------------------- self-service


@router.post(
    "/professionals/register",
    response_model=ApiResponse[ProfessionalRegistered],
    status_code=status.HTTP_201_CREATED,
    summary="Register as a healthcare professional; a verification code is emailed (public)",
    dependencies=[Depends(rate_limit.per_ip(rate_limit.REGISTER))],
)
async def register(
    payload: ProfessionalRegister,
    db: DbSession,
    tasks: BackgroundTasks,
    sessions: SessionFactory,
    mailer: Mailer,
) -> JSONResponse:
    profile, tokens, emails = await service.register(db, payload)
    outbox.deliver_soon(tasks, sessions, mailer, emails)
    result = ProfessionalRegistered(professional=_read(profile), tokens=tokens)
    return success_response(
        result,
        "Registration successful. Enter the code we've emailed you to verify your address, then "
        "upload your practising licence to complete your application.",
        status.HTTP_201_CREATED,
    )


@router.get(
    "/professionals/me",
    response_model=ApiResponse[ProfessionalRead],
    summary="My professional profile and application status",
)
async def my_profile(user: ProfessionalUser, db: DbSession) -> JSONResponse:
    return success_response(_read(await service.get_my_profile(db, user)), "Profile retrieved")


@router.patch(
    "/professionals/me",
    response_model=ApiResponse[ProfessionalRead],
    summary="Update my professional profile",
)
async def update_my_profile(
    payload: ProfessionalUpdate, user: ProfessionalUser, db: DbSession
) -> JSONResponse:
    profile = await service.get_my_profile(db, user)
    profile = await service.update_my_profile(db, profile, payload)
    return success_response(_read(profile), "Profile updated")


@router.post(
    "/professionals/me/documents",
    response_model=ApiResponse[ProfessionalRead],
    status_code=status.HTTP_201_CREATED,
    summary="Upload a licence, certificate or ID (PDF, JPEG, PNG or WebP)",
)
async def upload_document(
    kind: Annotated[DocumentKind, Form()],
    file: Annotated[UploadFile, File()],
    user: ProfessionalUser,
    db: DbSession,
    storage: Private,
) -> JSONResponse:
    profile = await service.get_my_profile(db, user)
    data = await file.read(service.MAX_DOCUMENT_BYTES + 1)  # one byte over is enough to reject
    profile = await service.upload_document(db, storage, profile, kind, data, file.filename)
    return success_response(_read(profile), "Document uploaded", status.HTTP_201_CREATED)


@router.delete(
    "/professionals/me/documents/{document_id}",
    response_model=ApiResponse[ProfessionalRead],
    summary="Remove a document (before verification only)",
)
async def delete_document(
    document_id: uuid.UUID, user: ProfessionalUser, db: DbSession, storage: Private
) -> JSONResponse:
    profile = await service.get_my_profile(db, user)
    profile = await service.delete_document(db, storage, profile, document_id)
    return success_response(_read(profile), "Document removed")


@router.post(
    "/professionals/me/resubmit",
    response_model=ApiResponse[ProfessionalRead],
    summary="Send a rejected application back for review",
)
async def resubmit(user: ProfessionalUser, db: DbSession) -> JSONResponse:
    profile = await service.resubmit(db, await service.get_my_profile(db, user))
    return success_response(_read(profile), "Application resubmitted")


# --------------------------------------------------------------------------- staff


@router.get(
    "/manage/professionals",
    response_model=ApiResponse[Page[ProfessionalSummary]],
    summary="List professionals in the states you can access (director/admin)",
)
async def list_professionals(
    params: Annotated[ProfessionalQuery, Query()], staff: StaffUser, db: DbSession
) -> JSONResponse:
    items, total = await service.list_for_staff(db, staff, params)
    page = Page.build([ProfessionalSummary.model_validate(p) for p in items], total, params)
    return success_response(page, "Professionals retrieved")


@router.get(
    "/manage/professionals/{professional_id}",
    response_model=ApiResponse[ProfessionalRead],
    summary="A professional's full application (director/admin)",
)
async def get_professional(
    professional_id: uuid.UUID, staff: StaffUser, db: DbSession
) -> JSONResponse:
    profile = await service.get_for_staff(db, staff, professional_id)
    return success_response(_read(profile), "Professional retrieved")


@router.post(
    "/manage/professionals/{professional_id}/documents/{document_id}/link",
    response_model=ApiResponse[DocumentLink],
    summary="Get a short-lived link to view a document (director/admin; audited)",
)
async def document_link(
    professional_id: uuid.UUID,
    document_id: uuid.UUID,
    staff: StaffUser,
    db: DbSession,
    storage: Private,
) -> JSONResponse:
    profile = await service.get_for_staff(db, staff, professional_id)
    url, expires_in = await service.document_link(db, storage, staff, profile, document_id)
    return success_response(DocumentLink(url=url, expires_in=expires_in), "Link created")


async def _decide(db: DbSession, staff: User, professional_id: uuid.UUID) -> ProfessionalProfile:
    return await service.get_for_staff(db, staff, professional_id)


@router.post(
    "/manage/professionals/{professional_id}/verify",
    response_model=ApiResponse[ProfessionalRead],
    summary="Mark documents as checked (director/admin)",
)
async def verify(professional_id: uuid.UUID, staff: StaffUser, db: DbSession) -> JSONResponse:
    profile = await service.verify(db, staff, await _decide(db, staff, professional_id))
    return success_response(_read(profile), "Professional verified")


@router.post(
    "/manage/professionals/{professional_id}/approve",
    response_model=ApiResponse[ProfessionalRead],
    summary="Approve a verified professional to receive referrals (director/admin)",
)
async def approve(professional_id: uuid.UUID, staff: StaffUser, db: DbSession) -> JSONResponse:
    profile = await service.approve(db, staff, await _decide(db, staff, professional_id))
    return success_response(_read(profile), "Professional approved")


@router.post(
    "/manage/professionals/{professional_id}/reject",
    response_model=ApiResponse[ProfessionalRead],
    summary="Reject an application with a reason (director/admin)",
)
async def reject(
    professional_id: uuid.UUID, payload: StatusReason, staff: StaffUser, db: DbSession
) -> JSONResponse:
    profile = await _decide(db, staff, professional_id)
    profile = await service.reject(db, staff, profile, payload.reason)
    return success_response(_read(profile), "Application rejected")


@router.post(
    "/manage/professionals/{professional_id}/suspend",
    response_model=ApiResponse[ProfessionalRead],
    summary="Suspend an approved professional with a reason (director/admin)",
)
async def suspend(
    professional_id: uuid.UUID, payload: StatusReason, staff: StaffUser, db: DbSession
) -> JSONResponse:
    profile = await _decide(db, staff, professional_id)
    profile = await service.suspend(db, staff, profile, payload.reason)
    return success_response(_read(profile), "Professional suspended")


@router.post(
    "/manage/professionals/{professional_id}/reinstate",
    response_model=ApiResponse[ProfessionalRead],
    summary="Lift a suspension (director/admin)",
)
async def reinstate(professional_id: uuid.UUID, staff: StaffUser, db: DbSession) -> JSONResponse:
    profile = await service.reinstate(db, staff, await _decide(db, staff, professional_id))
    return success_response(_read(profile), "Professional reinstated")
