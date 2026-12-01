"""Aggregates every module router under the versioned API prefix."""

from fastapi import APIRouter
from fastapi.responses import JSONResponse

from app.core.responses import ApiResponse, success_response
from app.modules.auth.router import router as auth_router
from app.modules.users.router import router as users_router

api_router = APIRouter()


@api_router.get("/health", response_model=ApiResponse[None], tags=["System"])
async def health() -> JSONResponse:
    return success_response(message="Service is healthy")


api_router.include_router(auth_router)
api_router.include_router(users_router)
