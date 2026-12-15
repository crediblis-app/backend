"""Admin state permissions and clinical-records access.

Other modules use `ensure_state_access`, `accessible_state_ids` and `ensure_clinical_access`
to enforce these permissions; they should never re-implement the checks.
"""

import uuid
from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import BadRequestError, ConflictError, ForbiddenError, NotFoundError
from app.core.pagination import paginate
from app.modules.access.models import ACTIVE_STATUSES, AdminStateAccess, StateAccessStatus
from app.modules.access.schemas import (
    StateAccessGrant,
    StateAccessQuery,
    StateAccessRequestCreate,
)
from app.modules.audit import service as audit
from app.modules.audit.models import AuditAction
from app.modules.locations import service as locations_service
from app.modules.locations.models import State
from app.modules.users.models import User, UserRole

ENTITY = "admin_state_access"


# --------------------------------------------------------------------------- enforcement


async def accessible_state_ids(db: AsyncSession, user: User) -> set[int] | None:
    """State ids the user may act in. `None` means every state (the Director)."""
    if user.role is UserRole.DIRECTOR:
        return None
    if user.role is not UserRole.ADMIN:
        return set()
    result = await db.scalars(
        select(AdminStateAccess.state_id).where(
            AdminStateAccess.admin_id == user.id,
            AdminStateAccess.status == StateAccessStatus.APPROVED,
        )
    )
    return set(result)


async def ensure_state_access(db: AsyncSession, user: User, state_id: int) -> None:
    allowed = await accessible_state_ids(db, user)
    if allowed is not None and state_id not in allowed:
        raise ForbiddenError("You do not have access to this state")


def has_clinical_access(user: User) -> bool:
    if user.role is UserRole.DIRECTOR:
        return True
    return user.role is UserRole.ADMIN and user.can_view_clinical_records


def ensure_clinical_access(user: User) -> None:
    if not has_clinical_access(user):
        raise ForbiddenError("You do not have permission to view clinical records")


# --------------------------------------------------------------------------- queries


async def get_access(db: AsyncSession, access_id: uuid.UUID) -> AdminStateAccess:
    result = await db.scalars(
        select(AdminStateAccess)
        .where(AdminStateAccess.id == access_id)
        .execution_options(populate_existing=True)
    )
    access = result.unique().one_or_none()
    if access is None:
        raise NotFoundError("State access request not found")
    return access


async def _find_active(
    db: AsyncSession, admin_id: uuid.UUID, state_id: int
) -> AdminStateAccess | None:
    result = await db.scalars(
        select(AdminStateAccess).where(
            AdminStateAccess.admin_id == admin_id,
            AdminStateAccess.state_id == state_id,
            AdminStateAccess.status.in_(ACTIVE_STATUSES),
        )
    )
    return result.unique().one_or_none()


async def list_access(
    db: AsyncSession, params: StateAccessQuery
) -> tuple[list[AdminStateAccess], int]:
    query = select(AdminStateAccess).order_by(AdminStateAccess.created_at.desc())
    if params.status is not None:
        query = query.where(AdminStateAccess.status == params.status)
    if params.admin_id is not None:
        query = query.where(AdminStateAccess.admin_id == params.admin_id)
    if params.state_id is not None:
        query = query.where(AdminStateAccess.state_id == params.state_id)
    return await paginate(db, query, params)


async def approved_states(db: AsyncSession, admin_id: uuid.UUID) -> list[State]:
    result = await db.scalars(
        select(State)
        .join(AdminStateAccess, AdminStateAccess.state_id == State.id)
        .where(
            AdminStateAccess.admin_id == admin_id,
            AdminStateAccess.status == StateAccessStatus.APPROVED,
        )
        .order_by(State.name)
    )
    return list(result)


async def pending_requests(db: AsyncSession, admin_id: uuid.UUID) -> list[AdminStateAccess]:
    result = await db.scalars(
        select(AdminStateAccess)
        .where(
            AdminStateAccess.admin_id == admin_id,
            AdminStateAccess.status == StateAccessStatus.PENDING,
        )
        .order_by(AdminStateAccess.created_at)
    )
    return list(result.unique())


# --------------------------------------------------------------------------- commands


async def _commit(db: AsyncSession) -> None:
    try:
        await db.commit()
    except IntegrityError as exc:  # lost a race against a concurrent identical request
        await db.rollback()
        raise ConflictError("An active request or grant for this state already exists") from exc


def _decide(
    access: AdminStateAccess, status: StateAccessStatus, director: User, note: str | None
) -> None:
    access.status = status
    access.decided_by_id = director.id
    access.decided_at = datetime.now(UTC)
    access.decision_note = note


async def request_access(
    db: AsyncSession, admin: User, data: StateAccessRequestCreate
) -> AdminStateAccess:
    await locations_service.get_state(db, data.state_id)
    existing = await _find_active(db, admin.id, data.state_id)
    if existing is not None:
        if existing.status is StateAccessStatus.APPROVED:
            raise ConflictError("You already have access to this state")
        raise ConflictError("You already have a pending request for this state")

    access = AdminStateAccess(
        admin_id=admin.id,
        state_id=data.state_id,
        status=StateAccessStatus.PENDING,
        request_note=data.note,
    )
    db.add(access)
    await db.flush()
    audit.record(
        db,
        actor_id=admin.id,
        action=AuditAction.STATE_ACCESS_REQUESTED,
        entity_type=ENTITY,
        entity_id=access.id,
        details={"state_id": data.state_id},
    )
    await _commit(db)
    return await get_access(db, access.id)


async def approve(
    db: AsyncSession, director: User, access_id: uuid.UUID, note: str | None
) -> AdminStateAccess:
    access = await get_access(db, access_id)
    if access.status is not StateAccessStatus.PENDING:
        raise BadRequestError("Only pending requests can be approved")
    _decide(access, StateAccessStatus.APPROVED, director, note)
    audit.record(
        db,
        actor_id=director.id,
        action=AuditAction.STATE_ACCESS_APPROVED,
        entity_type=ENTITY,
        entity_id=access.id,
        details={"admin_id": str(access.admin_id), "state_id": access.state_id},
    )
    await _commit(db)
    return await get_access(db, access.id)


async def reject(
    db: AsyncSession, director: User, access_id: uuid.UUID, reason: str
) -> AdminStateAccess:
    access = await get_access(db, access_id)
    if access.status is not StateAccessStatus.PENDING:
        raise BadRequestError("Only pending requests can be rejected")
    _decide(access, StateAccessStatus.REJECTED, director, reason)
    audit.record(
        db,
        actor_id=director.id,
        action=AuditAction.STATE_ACCESS_REJECTED,
        entity_type=ENTITY,
        entity_id=access.id,
        details={"admin_id": str(access.admin_id), "state_id": access.state_id},
    )
    await _commit(db)
    return await get_access(db, access.id)


async def revoke(
    db: AsyncSession, director: User, access_id: uuid.UUID, reason: str
) -> AdminStateAccess:
    access = await get_access(db, access_id)
    if access.status is not StateAccessStatus.APPROVED:
        raise BadRequestError("Only approved access can be revoked")
    _decide(access, StateAccessStatus.REVOKED, director, reason)
    audit.record(
        db,
        actor_id=director.id,
        action=AuditAction.STATE_ACCESS_REVOKED,
        entity_type=ENTITY,
        entity_id=access.id,
        details={"admin_id": str(access.admin_id), "state_id": access.state_id},
    )
    await _commit(db)
    return await get_access(db, access.id)


async def grant(
    db: AsyncSession, director: User, admin: User, data: StateAccessGrant
) -> tuple[list[AdminStateAccess], list[State]]:
    """Director grants one or more states directly, all in one transaction.

    A pending request for a state is approved rather than duplicated, and states the admin
    already holds are skipped. Returns (newly granted access, states already held).
    """
    states = await locations_service.get_states(db, data.state_ids)
    result = await db.scalars(
        select(AdminStateAccess).where(
            AdminStateAccess.admin_id == admin.id,
            AdminStateAccess.state_id.in_(data.state_ids),
            AdminStateAccess.status.in_(ACTIVE_STATUSES),
        )
    )
    active = {access.state_id: access for access in result.unique()}

    granted_ids: list[uuid.UUID] = []
    already_granted: list[State] = []
    for state in states:
        access = active.get(state.id)
        if access is not None and access.status is StateAccessStatus.APPROVED:
            already_granted.append(state)
            continue
        if access is None:
            access = AdminStateAccess(admin_id=admin.id, state_id=state.id)
            db.add(access)
            action = AuditAction.STATE_ACCESS_GRANTED
        else:
            action = AuditAction.STATE_ACCESS_APPROVED
        _decide(access, StateAccessStatus.APPROVED, director, data.note)
        await db.flush()
        audit.record(
            db,
            actor_id=director.id,
            action=action,
            entity_type=ENTITY,
            entity_id=access.id,
            details={"admin_id": str(admin.id), "state_id": state.id},
        )
        granted_ids.append(access.id)

    if not granted_ids:
        return [], already_granted
    await _commit(db)
    refreshed = await db.scalars(
        select(AdminStateAccess)
        .join(State, State.id == AdminStateAccess.state_id)
        .where(AdminStateAccess.id.in_(granted_ids))
        .order_by(State.name)
        .execution_options(populate_existing=True)
    )
    return list(refreshed.unique()), already_granted


async def set_clinical_access(db: AsyncSession, director: User, admin: User, enabled: bool) -> User:
    if admin.can_view_clinical_records == enabled:
        return admin
    admin.can_view_clinical_records = enabled
    audit.record(
        db,
        actor_id=director.id,
        action=(
            AuditAction.CLINICAL_ACCESS_GRANTED if enabled else AuditAction.CLINICAL_ACCESS_REVOKED
        ),
        entity_type="user",
        entity_id=admin.id,
    )
    await db.commit()
    await db.refresh(admin)
    return admin
