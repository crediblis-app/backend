from typing import Annotated

from fastapi import APIRouter, Depends, Query
from fastapi.responses import JSONResponse

from app.core.deps import DbSession, DirectorUser, StaffUser, require_roles
from app.core.responses import ApiResponse, success_response
from app.modules.dashboards import service
from app.modules.dashboards.schemas import (
    AdminDashboard,
    DirectorDashboard,
    PatientDashboard,
    PeriodQuery,
    ProfessionalDashboard,
)
from app.modules.professionals import service as professionals_service
from app.modules.users.models import User, UserRole

router = APIRouter(prefix="/dashboards", tags=["Dashboards"])

ProfessionalUser = Annotated[User, Depends(require_roles(UserRole.PROFESSIONAL))]
PatientUser = Annotated[User, Depends(require_roles(UserRole.PATIENT))]


@router.get(
    "/director",
    response_model=ApiResponse[DirectorDashboard],
    summary="Platform statistics for a period, by state (director)",
)
async def director_dashboard(
    params: Annotated[PeriodQuery, Query()], _: DirectorUser, db: DbSession
) -> JSONResponse:
    return success_response(await service.director(db, params), "Dashboard retrieved")


@router.get(
    "/admin",
    response_model=ApiResponse[AdminDashboard],
    summary="Work waiting in the states you can access (director/admin)",
)
async def admin_dashboard(staff: StaffUser, db: DbSession) -> JSONResponse:
    return success_response(await service.admin(db, staff), "Dashboard retrieved")


@router.get(
    "/professional",
    response_model=ApiResponse[ProfessionalDashboard],
    summary="My referrals, cases and earnings at a glance (professional)",
)
async def professional_dashboard(user: ProfessionalUser, db: DbSession) -> JSONResponse:
    profile = await professionals_service.get_my_profile(db, user)
    return success_response(await service.professional(db, user, profile), "Dashboard retrieved")


@router.get(
    "/patient",
    response_model=ApiResponse[PatientDashboard],
    summary="My bookings at a glance (patient)",
)
async def patient_dashboard(user: PatientUser, db: DbSession) -> JSONResponse:
    return success_response(await service.patient(db, user), "Dashboard retrieved")
