"""Aggregates every module router under the versioned API prefix.

`app.modules.payments` (Paystack) is implemented but deliberately not mounted: payment is
currently handled outside the platform and staff confirm it on the booking. To switch online
payment on, include `app.modules.payments.router` here (see the README).
"""

from fastapi import APIRouter
from fastapi.responses import JSONResponse

from app.core.responses import ApiResponse, success_response
from app.modules.access.router import router as access_router
from app.modules.audit.router import router as audit_router
from app.modules.auth.router import router as auth_router
from app.modules.bookings.router import router as bookings_router
from app.modules.case_notes.router import router as case_notes_router
from app.modules.catalog.router import router as catalog_router
from app.modules.dashboards.router import router as dashboards_router
from app.modules.enquiries.router import router as enquiries_router
from app.modules.follow_ups.router import router as follow_ups_router
from app.modules.health_hub.router import router as health_hub_router
from app.modules.locations.router import router as locations_router
from app.modules.media.router import files_router
from app.modules.media.router import router as media_router
from app.modules.notifications.router import router as notifications_router
from app.modules.payouts.router import router as payouts_router
from app.modules.professionals.router import router as professionals_router
from app.modules.users.router import router as users_router

api_router = APIRouter()


@api_router.get("/health", response_model=ApiResponse[None], tags=["System"])
async def health() -> JSONResponse:
    return success_response(message="Service is healthy")


api_router.include_router(auth_router)
api_router.include_router(users_router)
api_router.include_router(locations_router)
api_router.include_router(access_router)
api_router.include_router(audit_router)
api_router.include_router(media_router)
api_router.include_router(files_router)
api_router.include_router(catalog_router)
api_router.include_router(health_hub_router)
api_router.include_router(enquiries_router)
api_router.include_router(professionals_router)
api_router.include_router(bookings_router)
api_router.include_router(case_notes_router)
api_router.include_router(follow_ups_router)
api_router.include_router(payouts_router)
api_router.include_router(notifications_router)
api_router.include_router(dashboards_router)
