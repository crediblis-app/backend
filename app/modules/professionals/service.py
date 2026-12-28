"""Professional registration, documents and review.

Review flow: pending -> verified -> approved, with rejected (resubmittable) and suspended.
Staff act only on professionals in states they can access (`access.ensure_state_access`); the
Director can act everywhere. Later modules should call `is_operational` / `get_operational`
before referring a patient to a professional.
"""

import uuid
from datetime import UTC, datetime

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.exceptions import (
    BadRequestError,
    ContentTooLargeError,
    NotFoundError,
    UnsupportedMediaTypeError,
)
from app.core.pagination import paginate
from app.core.storage import PrivateStorage
from app.modules.access import service as access_service
from app.modules.audit import service as audit
from app.modules.audit.models import AuditAction
from app.modules.auth import account
from app.modules.auth.schemas import TokenPair
from app.modules.auth.service import issue_tokens
from app.modules.locations import service as locations_service
from app.modules.locations.models import LGA
from app.modules.media.service import detect_document_type
from app.modules.notifications import service as notifications
from app.modules.notifications.types import NotificationType as N
from app.modules.outbox.models import OutboundEmail
from app.modules.professionals.models import (
    DocumentKind,
    ProfessionalDocument,
    ProfessionalProfile,
    ProfessionalStatus,
)
from app.modules.professionals.schemas import (
    ProfessionalQuery,
    ProfessionalRegister,
    ProfessionalUpdate,
)
from app.modules.users import service as users_service
from app.modules.users.models import User, UserRole
from app.modules.users.schemas import UserCreate

ENTITY = "professional"

# What the professional is told after each review decision: (type, title, body).
_DECISION_NOTICES: dict[AuditAction, tuple[N, str, str | None]] = {
    AuditAction.PROFESSIONAL_VERIFIED: (
        N.APPLICATION_VERIFIED,
        "Your application has been verified",
        "We're completing the final checks.",
    ),
    AuditAction.PROFESSIONAL_APPROVED: (
        N.APPLICATION_APPROVED,
        "Your application has been approved",
        "You can now receive referrals on Crediblis.",
    ),
    AuditAction.PROFESSIONAL_REJECTED: (
        N.APPLICATION_REJECTED,
        "Your application was not approved",
        None,  # the reason is added below
    ),
    AuditAction.PROFESSIONAL_SUSPENDED: (
        N.PROFESSIONAL_SUSPENDED,
        "Your account has been suspended",
        None,
    ),
    AuditAction.PROFESSIONAL_REINSTATED: (
        N.PROFESSIONAL_REINSTATED,
        "Your account has been reinstated",
        "You can receive referrals again.",
    ),
}
MAX_DOCUMENT_BYTES = settings.max_document_size_mb * 1024 * 1024
MAX_DOCUMENTS = 10
# Once an admin has checked these, only staff-assisted changes make sense.
LOCKED_FIELDS = ("profession", "license_number", "state_id", "lga_id")
CHECKED_STATUSES = (
    ProfessionalStatus.VERIFIED,
    ProfessionalStatus.APPROVED,
    ProfessionalStatus.SUSPENDED,
)


# --------------------------------------------------------------------------- helpers


async def _check_location(db: AsyncSession, state_id: int, lga_id: int | None) -> None:
    await locations_service.get_state(db, state_id)
    if lga_id is not None:
        lga = await db.get(LGA, lga_id)
        if lga is None or lga.state_id != state_id:
            raise BadRequestError("The LGA does not belong to the selected state")


async def _reload(db: AsyncSession, profile_id: uuid.UUID) -> ProfessionalProfile:
    profile = await db.get(ProfessionalProfile, profile_id, populate_existing=True)
    if profile is None:
        raise NotFoundError("Professional not found")
    return profile


def _has_licence(profile: ProfessionalProfile) -> bool:
    return any(doc.kind is DocumentKind.LICENCE for doc in profile.documents)


def is_operational(profile: ProfessionalProfile) -> bool:
    return profile.is_operational


async def get_operational(db: AsyncSession, profile_id: uuid.UUID) -> ProfessionalProfile:
    """The professional, if they can currently be referred patients."""
    profile = await _reload(db, profile_id)
    if not profile.is_operational:
        raise BadRequestError("This professional is not approved to receive referrals")
    return profile


# --------------------------------------------------------------------------- self-service


async def register(
    db: AsyncSession, data: ProfessionalRegister
) -> tuple[ProfessionalProfile, TokenPair, list[OutboundEmail]]:
    """Sign-up: the account, the profile and the verification email, in one transaction."""
    await _check_location(db, data.state_id, data.lga_id)
    details = UserCreate.model_validate(data.model_dump(include=set(UserCreate.model_fields)))
    user = await users_service.create_user(db, details, UserRole.PROFESSIONAL, commit=False)
    profile_fields = data.model_dump(exclude=set(UserCreate.model_fields))
    profile = ProfessionalProfile(user_id=user.id, **profile_fields)
    db.add(profile)
    await db.flush()
    await _notify_new_application(db, profile, "New professional application")
    verification = await account.queue_verification(db, user)
    await db.commit()
    profile = await _reload(db, profile.id)
    return profile, issue_tokens(profile.user), [verification]


async def _notify_new_application(
    db: AsyncSession, profile: ProfessionalProfile, title: str
) -> None:
    notifications.notify(
        db,
        await notifications.staff_for_state(db, profile.state_id),
        N.APPLICATION_RECEIVED,
        title,
        "Review it once the practising licence is uploaded.",
        entity=(ENTITY, profile.id),
    )


async def get_my_profile(db: AsyncSession, user: User) -> ProfessionalProfile:
    profile_id = await db.scalar(
        select(ProfessionalProfile.id).where(ProfessionalProfile.user_id == user.id)
    )
    if profile_id is None:
        raise NotFoundError("Professional profile not found")
    return await _reload(db, profile_id)


async def update_my_profile(
    db: AsyncSession, profile: ProfessionalProfile, data: ProfessionalUpdate
) -> ProfessionalProfile:
    changes = data.model_dump(exclude_unset=True)
    for field in ("profession", "license_number", "years_of_experience", "state_id", "address"):
        if field in changes and changes[field] is None:
            del changes[field]  # required fields can't be cleared

    changed_locked = [
        f for f in LOCKED_FIELDS if f in changes and changes[f] != getattr(profile, f)
    ]
    if changed_locked and profile.status in CHECKED_STATUSES:
        raise BadRequestError(
            "These details have been verified. Contact an admin to change them.",
            data=[{"field": f, "message": "Locked after verification"} for f in changed_locked],
        )
    if "state_id" in changes or "lga_id" in changes:
        state_id = changes.get("state_id", profile.state_id)
        lga_id = changes.get("lga_id", profile.lga_id if "state_id" not in changes else None)
        changes["lga_id"] = lga_id
        await _check_location(db, state_id, lga_id)

    for field, value in changes.items():
        setattr(profile, field, value)
    await db.commit()
    return await _reload(db, profile.id)


async def upload_document(
    db: AsyncSession,
    storage: PrivateStorage,
    profile: ProfessionalProfile,
    kind: DocumentKind,
    data: bytes,
    filename: str | None,
) -> ProfessionalProfile:
    if len(profile.documents) >= MAX_DOCUMENTS:
        raise BadRequestError(f"You can upload at most {MAX_DOCUMENTS} documents")
    if len(data) > MAX_DOCUMENT_BYTES:
        raise ContentTooLargeError(
            f"Documents must be {settings.max_document_size_mb} MB or smaller"
        )
    detected = detect_document_type(data)
    if detected is None:
        raise UnsupportedMediaTypeError("Only PDF, JPEG, PNG and WebP files are allowed")
    content_type, extension = detected

    key = f"professionals/{profile.id}/{uuid.uuid4().hex}.{extension}"
    await storage.save(key, data, content_type)
    db.add(
        ProfessionalDocument(
            profile_id=profile.id,
            kind=kind,
            key=key,
            content_type=content_type,
            size_bytes=len(data),
            original_filename=(filename or "")[:255] or None,
        )
    )
    try:
        await db.commit()
    except Exception:
        await storage.delete(key)  # don't leave an orphaned file behind
        raise
    return await _reload(db, profile.id)


async def delete_document(
    db: AsyncSession, storage: PrivateStorage, profile: ProfessionalProfile, document_id: uuid.UUID
) -> ProfessionalProfile:
    if profile.status not in (ProfessionalStatus.PENDING, ProfessionalStatus.REJECTED):
        raise BadRequestError("Documents can't be removed after verification")
    document = next((d for d in profile.documents if d.id == document_id), None)
    if document is None:
        raise NotFoundError("Document not found")
    key = document.key
    profile.documents.remove(document)
    await db.commit()
    await storage.delete(key)
    return await _reload(db, profile.id)


async def resubmit(db: AsyncSession, profile: ProfessionalProfile) -> ProfessionalProfile:
    if profile.status is not ProfessionalStatus.REJECTED:
        raise BadRequestError("Only rejected applications can be resubmitted")
    if not _has_licence(profile):
        raise BadRequestError("Upload your practising licence before resubmitting")
    profile.status = ProfessionalStatus.PENDING
    profile.status_note = None
    await _notify_new_application(db, profile, "Professional application resubmitted")
    await db.commit()
    return await _reload(db, profile.id)


# --------------------------------------------------------------------------- staff reads


async def list_for_staff(
    db: AsyncSession, staff: User, params: ProfessionalQuery
) -> tuple[list[ProfessionalProfile], int]:
    query = (
        select(ProfessionalProfile)
        .join(User, User.id == ProfessionalProfile.user_id)
        .order_by(ProfessionalProfile.created_at.desc(), ProfessionalProfile.id)
    )
    allowed = await access_service.accessible_state_ids(db, staff)
    if allowed is not None:  # admins: only their approved states
        query = query.where(ProfessionalProfile.state_id.in_(allowed))
    if params.status is not None:
        query = query.where(ProfessionalProfile.status == params.status)
    if params.profession is not None:
        query = query.where(ProfessionalProfile.profession == params.profession)
    if params.state_id is not None:
        query = query.where(ProfessionalProfile.state_id == params.state_id)
    if params.q:
        query = query.where(
            or_(
                User.first_name.icontains(params.q, autoescape=True),
                User.last_name.icontains(params.q, autoescape=True),
                User.email.icontains(params.q, autoescape=True),
            )
        )
    return await paginate(db, query, params)


async def get_for_staff(
    db: AsyncSession, staff: User, profile_id: uuid.UUID
) -> ProfessionalProfile:
    profile = await _reload(db, profile_id)
    await access_service.ensure_state_access(db, staff, profile.state_id)
    return profile


async def document_link(
    db: AsyncSession,
    storage: PrivateStorage,
    staff: User,
    profile: ProfessionalProfile,
    document_id: uuid.UUID,
) -> tuple[str, int]:
    """A short-lived link to one document. Every link handed out is audited."""
    document = next((d for d in profile.documents if d.id == document_id), None)
    if document is None:
        raise NotFoundError("Document not found")
    expires_in = settings.signed_url_expire_seconds
    filename = document.original_filename or document.key.rsplit("/", 1)[-1]
    url = storage.signed_url(document.key, filename=filename, expires_in=expires_in)
    audit.record(
        db, actor_id=staff.id, action=AuditAction.PROFESSIONAL_DOCUMENT_VIEWED,
        entity_type=ENTITY, entity_id=profile.id,
        details={"document_id": str(document.id), "kind": document.kind.value},
    )  # fmt: skip
    await db.commit()
    return url, expires_in


# --------------------------------------------------------------------------- staff decisions


async def _transition(
    db: AsyncSession,
    staff: User,
    profile: ProfessionalProfile,
    *,
    allowed_from: tuple[ProfessionalStatus, ...],
    to: ProfessionalStatus,
    action: AuditAction,
    error: str,
    note: str | None = None,
) -> ProfessionalProfile:
    if profile.status not in allowed_from:
        raise BadRequestError(error)
    previous = profile.status
    profile.status = to
    profile.status_note = note
    audit.record(
        db, actor_id=staff.id, action=action, entity_type=ENTITY, entity_id=profile.id,
        details={"from": previous.value, "to": to.value, "reason": note},
    )  # fmt: skip
    kind, title, body = _DECISION_NOTICES[action]
    notifications.notify(
        db, [profile.user_id], kind, title, f"Reason: {note}"[:500] if note else body,
        entity=(ENTITY, profile.id),
    )  # fmt: skip
    await db.commit()
    return await _reload(db, profile.id)


async def verify(
    db: AsyncSession, staff: User, profile: ProfessionalProfile
) -> ProfessionalProfile:
    if profile.status is not ProfessionalStatus.PENDING:
        raise BadRequestError("Only pending applications can be verified")
    if not _has_licence(profile):
        raise BadRequestError("The professional has not uploaded a practising licence yet")
    if not profile.user.email_verified:
        raise BadRequestError(
            "The professional hasn't verified their email address yet",
            data={"reason": "email_not_verified"},
        )
    profile.verified_by_id, profile.verified_at = staff.id, datetime.now(UTC)
    return await _transition(
        db, staff, profile,
        allowed_from=(ProfessionalStatus.PENDING,), to=ProfessionalStatus.VERIFIED,
        action=AuditAction.PROFESSIONAL_VERIFIED, error="Only pending applications can be verified",
    )  # fmt: skip


async def approve(
    db: AsyncSession, staff: User, profile: ProfessionalProfile
) -> ProfessionalProfile:
    if profile.status is not ProfessionalStatus.VERIFIED:
        raise BadRequestError("Only verified professionals can be approved")
    profile.approved_by_id, profile.approved_at = staff.id, datetime.now(UTC)
    return await _transition(
        db, staff, profile,
        allowed_from=(ProfessionalStatus.VERIFIED,), to=ProfessionalStatus.APPROVED,
        action=AuditAction.PROFESSIONAL_APPROVED,
        error="Only verified professionals can be approved",
    )  # fmt: skip


async def reject(
    db: AsyncSession, staff: User, profile: ProfessionalProfile, reason: str
) -> ProfessionalProfile:
    return await _transition(
        db, staff, profile,
        allowed_from=(ProfessionalStatus.PENDING, ProfessionalStatus.VERIFIED),
        to=ProfessionalStatus.REJECTED, action=AuditAction.PROFESSIONAL_REJECTED,
        error="Only pending or verified applications can be rejected", note=reason,
    )  # fmt: skip


async def suspend(
    db: AsyncSession, staff: User, profile: ProfessionalProfile, reason: str
) -> ProfessionalProfile:
    return await _transition(
        db, staff, profile,
        allowed_from=(ProfessionalStatus.APPROVED,), to=ProfessionalStatus.SUSPENDED,
        action=AuditAction.PROFESSIONAL_SUSPENDED,
        error="Only approved professionals can be suspended", note=reason,
    )  # fmt: skip


async def reinstate(
    db: AsyncSession, staff: User, profile: ProfessionalProfile
) -> ProfessionalProfile:
    return await _transition(
        db, staff, profile,
        allowed_from=(ProfessionalStatus.SUSPENDED,), to=ProfessionalStatus.APPROVED,
        action=AuditAction.PROFESSIONAL_REINSTATED,
        error="Only suspended professionals can be reinstated",
    )  # fmt: skip
