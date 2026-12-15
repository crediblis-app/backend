import uuid

from fastapi import APIRouter, status
from fastapi.responses import JSONResponse

from app.core.deps import CurrentUser, DbSession, DirectorUser
from app.core.responses import ApiResponse, success_response
from app.modules.users import service
from app.modules.users.models import UserRole
from app.modules.users.schemas import AdminRead, AdminStatusUpdate, UserCreate, UserRead, UserUpdate

router = APIRouter(prefix="/users", tags=["Users"])


@router.get("/me", response_model=ApiResponse[UserRead])
async def get_me(user: CurrentUser) -> JSONResponse:
    return success_response(UserRead.model_validate(user), "Profile retrieved")


@router.patch("/me", response_model=ApiResponse[UserRead])
async def update_me(payload: UserUpdate, user: CurrentUser, db: DbSession) -> JSONResponse:
    updated = await service.update_user(db, user, payload)
    return success_response(UserRead.model_validate(updated), "Profile updated")


@router.post(
    "/admins",
    response_model=ApiResponse[AdminRead],
    status_code=status.HTTP_201_CREATED,
)
async def create_admin(payload: UserCreate, director: DirectorUser, db: DbSession) -> JSONResponse:
    admin = await service.create_user(db, payload, UserRole.ADMIN, actor_id=director.id)
    return success_response(
        AdminRead.model_validate(admin), "Admin created", status.HTTP_201_CREATED
    )


@router.get("/admins", response_model=ApiResponse[list[AdminRead]])
async def list_admins(_: DirectorUser, db: DbSession) -> JSONResponse:
    admins = await service.list_by_role(db, UserRole.ADMIN)
    return success_response([AdminRead.model_validate(a) for a in admins], "Admins retrieved")


@router.get("/admins/{admin_id}", response_model=ApiResponse[AdminRead])
async def get_admin(admin_id: uuid.UUID, _: DirectorUser, db: DbSession) -> JSONResponse:
    admin = await service.get_admin(db, admin_id)
    return success_response(AdminRead.model_validate(admin), "Admin retrieved")


@router.patch("/admins/{admin_id}/status", response_model=ApiResponse[AdminRead])
async def update_admin_status(
    admin_id: uuid.UUID, payload: AdminStatusUpdate, director: DirectorUser, db: DbSession
) -> JSONResponse:
    admin = await service.get_admin(db, admin_id)
    admin = await service.set_active(db, admin, is_active=payload.is_active, actor_id=director.id)
    message = "Admin activated" if admin.is_active else "Admin deactivated"
    return success_response(AdminRead.model_validate(admin), message)
