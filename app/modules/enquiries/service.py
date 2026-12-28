import uuid
from datetime import UTC, datetime

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import NotFoundError
from app.core.pagination import paginate
from app.modules.enquiries.models import Enquiry, EnquiryKind
from app.modules.enquiries.schemas import (
    ContactMessageCreate,
    CorporateEnquiryCreate,
    EnquiryQuery,
    EnquiryUpdate,
)
from app.modules.locations import service as locations_service
from app.modules.users.models import User


def is_spam(data: ContactMessageCreate | CorporateEnquiryCreate) -> bool:
    """A filled-in hidden field means a bot. The caller pretends it worked."""
    return bool(data.website)


async def submit_contact(db: AsyncSession, data: ContactMessageCreate) -> Enquiry | None:
    if is_spam(data):
        return None
    enquiry = Enquiry(kind=EnquiryKind.CONTACT, **data.model_dump(exclude={"website"}))
    db.add(enquiry)
    await db.commit()
    return enquiry


async def submit_corporate(db: AsyncSession, data: CorporateEnquiryCreate) -> Enquiry | None:
    if is_spam(data):
        return None
    if data.state_id is not None:
        await locations_service.get_state(db, data.state_id)
    enquiry = Enquiry(
        kind=EnquiryKind.CORPORATE, subject=f"Corporate enquiry: {data.company_name}",
        **data.model_dump(exclude={"website"}),
    )  # fmt: skip
    db.add(enquiry)
    await db.commit()
    return enquiry


async def get_enquiry(db: AsyncSession, enquiry_id: uuid.UUID) -> Enquiry:
    enquiry = await db.get(Enquiry, enquiry_id, populate_existing=True)
    if enquiry is None:
        raise NotFoundError("Enquiry not found")
    return enquiry


async def list_enquiries(db: AsyncSession, params: EnquiryQuery) -> tuple[list[Enquiry], int]:
    query = select(Enquiry).order_by(Enquiry.created_at.desc(), Enquiry.id)
    if params.kind is not None:
        query = query.where(Enquiry.kind == params.kind)
    if params.status is not None:
        query = query.where(Enquiry.status == params.status)
    if params.q:
        query = query.where(
            or_(
                Enquiry.full_name.icontains(params.q, autoescape=True),
                Enquiry.email.icontains(params.q, autoescape=True),
                Enquiry.company_name.icontains(params.q, autoescape=True),
            )
        )
    return await paginate(db, query, params)


async def update_enquiry(
    db: AsyncSession, user: User, enquiry: Enquiry, data: EnquiryUpdate
) -> Enquiry:
    """Record who last handled the enquiry and when."""
    changes = data.model_dump(exclude_unset=True)
    if changes.get("status") is not None:
        enquiry.status = changes["status"]
    if "staff_note" in changes:
        enquiry.staff_note = changes["staff_note"] or None
    enquiry.handled_by_id = user.id
    enquiry.handled_at = datetime.now(UTC)
    await db.commit()
    return await get_enquiry(db, enquiry.id)
