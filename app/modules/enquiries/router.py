import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Query, status
from fastapi.responses import JSONResponse

from app.core.deps import DbSession, StaffUser
from app.core.pagination import Page
from app.core.responses import ApiResponse, success_response
from app.modules.enquiries import service
from app.modules.enquiries.schemas import (
    ContactMessageCreate,
    CorporateEnquiryCreate,
    EnquiryQuery,
    EnquiryRead,
    EnquiryUpdate,
)
from app.modules.security import rate_limit

router = APIRouter(tags=["Enquiries"])


@router.post(
    "/enquiries/contact",
    response_model=ApiResponse[None],
    status_code=status.HTTP_201_CREATED,
    summary="Send a message from the Contact page (public)",
    dependencies=[Depends(rate_limit.per_ip(rate_limit.ENQUIRY))],
)
async def submit_contact(payload: ContactMessageCreate, db: DbSession) -> JSONResponse:
    await service.submit_contact(db, payload)
    return success_response(
        message="Thank you. Your message has been received and we will get back to you soon.",
        status_code=status.HTTP_201_CREATED,
    )


@router.post(
    "/enquiries/corporate",
    response_model=ApiResponse[None],
    status_code=status.HTTP_201_CREATED,
    summary="Send a corporate enquiry (public)",
    dependencies=[Depends(rate_limit.per_ip(rate_limit.ENQUIRY))],
)
async def submit_corporate(payload: CorporateEnquiryCreate, db: DbSession) -> JSONResponse:
    await service.submit_corporate(db, payload)
    return success_response(
        message="Thank you. Our team will contact you shortly to discuss your needs.",
        status_code=status.HTTP_201_CREATED,
    )


@router.get(
    "/manage/enquiries",
    response_model=ApiResponse[Page[EnquiryRead]],
    summary="List enquiries, newest first (director/admin)",
)
async def list_enquiries(
    params: Annotated[EnquiryQuery, Query()], _: StaffUser, db: DbSession
) -> JSONResponse:
    items, total = await service.list_enquiries(db, params)
    page = Page.build([EnquiryRead.model_validate(e) for e in items], total, params)
    return success_response(page, "Enquiries retrieved")


@router.get(
    "/manage/enquiries/{enquiry_id}",
    response_model=ApiResponse[EnquiryRead],
    summary="An enquiry (director/admin)",
)
async def get_enquiry(enquiry_id: uuid.UUID, _: StaffUser, db: DbSession) -> JSONResponse:
    enquiry = await service.get_enquiry(db, enquiry_id)
    return success_response(EnquiryRead.model_validate(enquiry), "Enquiry retrieved")


@router.patch(
    "/manage/enquiries/{enquiry_id}",
    response_model=ApiResponse[EnquiryRead],
    summary="Update an enquiry's status or internal note (director/admin)",
)
async def update_enquiry(
    enquiry_id: uuid.UUID, payload: EnquiryUpdate, user: StaffUser, db: DbSession
) -> JSONResponse:
    enquiry = await service.get_enquiry(db, enquiry_id)
    enquiry = await service.update_enquiry(db, user, enquiry, payload)
    return success_response(EnquiryRead.model_validate(enquiry), "Enquiry updated")
