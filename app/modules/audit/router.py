from typing import Annotated

from fastapi import APIRouter, Depends, Query
from fastapi.responses import JSONResponse

from app.core.deps import DbSession, require_roles
from app.core.pagination import Page
from app.core.responses import ApiResponse, success_response
from app.modules.audit import service
from app.modules.audit.schemas import AuditLogQuery, AuditLogRead
from app.modules.users.models import UserRole

router = APIRouter(
    prefix="/audit-logs",
    tags=["Audit"],
    dependencies=[Depends(require_roles(UserRole.DIRECTOR))],
)


@router.get("", response_model=ApiResponse[Page[AuditLogRead]])
async def list_audit_logs(params: Annotated[AuditLogQuery, Query()], db: DbSession) -> JSONResponse:
    logs, total = await service.list_logs(db, params)
    page = Page.build([AuditLogRead.model_validate(log) for log in logs], total, params)
    return success_response(page, "Audit logs retrieved")
