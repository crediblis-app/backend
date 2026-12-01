from fastapi import APIRouter, Depends, status
from fastapi.responses import JSONResponse

from app.core.deps import CurrentUser, DbSession, require_roles
from app.core.responses import ApiResponse, success_response
from app.modules.users import service
from app.modules.users.models import UserRole
from app.modules.users.schemas import UserCreate, UserRead, UserUpdate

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
    response_model=ApiResponse[UserRead],
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(require_roles(UserRole.DIRECTOR))],
)
async def create_admin(payload: UserCreate, db: DbSession) -> JSONResponse:
    admin = await service.create_user(db, payload, UserRole.ADMIN)
    return success_response(
        UserRead.model_validate(admin), "Admin created", status.HTTP_201_CREATED
    )


@router.get(
    "/admins",
    response_model=ApiResponse[list[UserRead]],
    dependencies=[Depends(require_roles(UserRole.DIRECTOR))],
)
async def list_admins(db: DbSession) -> JSONResponse:
    admins = await service.list_by_role(db, UserRole.ADMIN)
    return success_response([UserRead.model_validate(a) for a in admins], "Admins retrieved")
