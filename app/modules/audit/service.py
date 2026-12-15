import uuid
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.pagination import paginate
from app.modules.audit.models import AuditAction, AuditLog
from app.modules.audit.schemas import AuditLogQuery


def record(
    db: AsyncSession,
    *,
    actor_id: uuid.UUID | None,
    action: AuditAction,
    entity_type: str,
    entity_id: uuid.UUID | int | str,
    details: dict[str, Any] | None = None,
) -> None:
    """Add an audit entry to the current transaction.

    Does not commit: the entry is saved together with the change it describes, so a
    failed change never leaves a misleading log entry behind.
    """
    db.add(
        AuditLog(
            actor_id=actor_id,
            action=action.value,
            entity_type=entity_type,
            entity_id=str(entity_id),
            details=details,
        )
    )


async def list_logs(db: AsyncSession, params: AuditLogQuery) -> tuple[list[AuditLog], int]:
    query = select(AuditLog).order_by(AuditLog.created_at.desc(), AuditLog.id)
    if params.actor_id is not None:
        query = query.where(AuditLog.actor_id == params.actor_id)
    if params.action is not None:
        query = query.where(AuditLog.action == params.action.value)
    if params.entity_type is not None:
        query = query.where(AuditLog.entity_type == params.entity_type)
    if params.entity_id is not None:
        query = query.where(AuditLog.entity_id == params.entity_id)
    return await paginate(db, query, params)
