from fastapi import APIRouter, status
from fastapi.responses import JSONResponse

from app.core.deps import CurrentUser, DbSession
from app.core.responses import ApiResponse, success_response
from app.modules.auth import service
from app.modules.auth.schemas import AuthResult, LoginRequest, RefreshRequest, TokenPair
from app.modules.users.schemas import UserCreate

router = APIRouter(prefix="/auth", tags=["Auth"])


@router.post(
    "/register",
    response_model=ApiResponse[AuthResult],
    status_code=status.HTTP_201_CREATED,
    summary="Register a patient account",
)
async def register(payload: UserCreate, db: DbSession) -> JSONResponse:
    result = await service.register_patient(db, payload)
    return success_response(result, "Registration successful", status.HTTP_201_CREATED)


@router.post("/login", response_model=ApiResponse[AuthResult])
async def login(payload: LoginRequest, db: DbSession) -> JSONResponse:
    result = await service.login(db, payload.email, payload.password)
    return success_response(result, "Login successful")


@router.post("/refresh", response_model=ApiResponse[TokenPair])
async def refresh(payload: RefreshRequest, db: DbSession) -> JSONResponse:
    tokens = await service.refresh(db, payload.refresh_token)
    return success_response(tokens, "Token refreshed")


@router.post("/logout", response_model=ApiResponse[None])
async def logout(user: CurrentUser, db: DbSession) -> JSONResponse:
    await service.logout(db, user)
    return success_response(message="Logged out from all devices")
