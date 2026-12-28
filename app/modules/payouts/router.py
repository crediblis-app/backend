import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Query, status
from fastapi.responses import JSONResponse

from app.core.deps import DbSession, StaffUser, require_roles
from app.core.pagination import Page
from app.core.responses import ApiResponse, success_response
from app.modules.bookings.schemas import ProfessionalRef
from app.modules.payouts import service
from app.modules.payouts.schemas import (
    BalanceQuery,
    BalanceRead,
    EarningAdjust,
    EarningQuery,
    EarningRead,
    EarningsSummary,
    PayoutAccountRead,
    PayoutAccountWrite,
    PayoutCreate,
    PayoutQuery,
    PayoutRead,
    StaffEarningQuery,
    StaffEarningRead,
    StaffPayoutQuery,
    StaffPayoutRead,
    VoidRequest,
)
from app.modules.professionals import service as professionals_service
from app.modules.users.models import User, UserRole

router = APIRouter(tags=["Payouts"])

ProfessionalUser = Annotated[User, Depends(require_roles(UserRole.PROFESSIONAL))]


# --------------------------------------------------------------------------- professionals


@router.get(
    "/professionals/me/payout-account",
    response_model=ApiResponse[PayoutAccountRead],
    summary="The bank account I'm paid into (professional)",
)
async def my_account(user: ProfessionalUser, db: DbSession) -> JSONResponse:
    profile = await professionals_service.get_my_profile(db, user)
    account = await service.get_account(db, profile.id)
    return success_response(PayoutAccountRead.model_validate(account), "Payout account retrieved")


@router.put(
    "/professionals/me/payout-account",
    response_model=ApiResponse[PayoutAccountRead],
    summary="Add or change the bank account I'm paid into (professional)",
)
async def set_my_account(
    payload: PayoutAccountWrite, user: ProfessionalUser, db: DbSession
) -> JSONResponse:
    profile = await professionals_service.get_my_profile(db, user)
    account = await service.set_account(db, profile, payload)
    return success_response(PayoutAccountRead.model_validate(account), "Payout account saved")


@router.get(
    "/professionals/me/earnings/summary",
    response_model=ApiResponse[EarningsSummary],
    summary="What I'm owed and what I've been paid (professional)",
)
async def my_summary(user: ProfessionalUser, db: DbSession) -> JSONResponse:
    profile = await professionals_service.get_my_profile(db, user)
    return success_response(await service.summary(db, profile), "Earnings summary retrieved")


@router.get(
    "/professionals/me/earnings",
    response_model=ApiResponse[Page[EarningRead]],
    summary="My earnings, one per completed booking (professional)",
)
async def my_earnings(
    params: Annotated[EarningQuery, Query()], user: ProfessionalUser, db: DbSession
) -> JSONResponse:
    profile = await professionals_service.get_my_profile(db, user)
    items, total = await service.list_my_earnings(db, profile, params)
    page = Page.build([EarningRead.model_validate(e) for e in items], total, params)
    return success_response(page, "Earnings retrieved")


@router.get(
    "/professionals/me/payouts",
    response_model=ApiResponse[Page[PayoutRead]],
    summary="Payouts recorded for me (professional)",
)
async def my_payouts(
    params: Annotated[PayoutQuery, Query()], user: ProfessionalUser, db: DbSession
) -> JSONResponse:
    profile = await professionals_service.get_my_profile(db, user)
    items, total = await service.list_my_payouts(db, profile, params)
    page = Page.build([PayoutRead.model_validate(p) for p in items], total, params)
    return success_response(page, "Payouts retrieved")


# --------------------------------------------------------------------------- staff


@router.get(
    "/manage/payouts/balances",
    response_model=ApiResponse[Page[BalanceRead]],
    summary="Professionals who are owed money, largest balance first (director/admin)",
)
async def balances(
    params: Annotated[BalanceQuery, Query()], staff: StaffUser, db: DbSession
) -> JSONResponse:
    rows, total = await service.balances(db, staff, params)
    items = [
        BalanceRead(
            professional=ProfessionalRef.model_validate(profile),
            unpaid_count=count,
            unpaid_kobo=amount,
            has_payout_account=has_account,
        )
        for profile, count, amount, has_account in rows
    ]
    return success_response(Page.build(items, total, params), "Balances retrieved")


@router.get(
    "/manage/professionals/{professional_id}/payout-account",
    response_model=ApiResponse[PayoutAccountRead],
    summary="A professional's bank account for payouts (director/admin)",
)
async def professional_account(
    professional_id: uuid.UUID, staff: StaffUser, db: DbSession
) -> JSONResponse:
    account = await service.get_account_for_staff(db, staff, professional_id)
    return success_response(PayoutAccountRead.model_validate(account), "Payout account retrieved")


@router.get(
    "/manage/earnings",
    response_model=ApiResponse[Page[StaffEarningRead]],
    summary="Professionals' earnings in the states you can access (director/admin)",
)
async def list_earnings(
    params: Annotated[StaffEarningQuery, Query()], staff: StaffUser, db: DbSession
) -> JSONResponse:
    items, total = await service.list_earnings(db, staff, params)
    page = Page.build([StaffEarningRead.model_validate(e) for e in items], total, params)
    return success_response(page, "Earnings retrieved")


@router.patch(
    "/manage/earnings/{earning_id}",
    response_model=ApiResponse[StaffEarningRead],
    summary="Change the amount of an unpaid earning, with a reason (director/admin)",
)
async def adjust_earning(
    earning_id: uuid.UUID, payload: EarningAdjust, staff: StaffUser, db: DbSession
) -> JSONResponse:
    earning = await service.get_earning(db, staff, earning_id)
    earning = await service.adjust_earning(db, staff, earning, payload)
    return success_response(StaffEarningRead.model_validate(earning), "Earning adjusted")


@router.post(
    "/manage/payouts",
    response_model=ApiResponse[StaffPayoutRead],
    status_code=status.HTTP_201_CREATED,
    summary="Record a payment made to a professional outside the platform (director/admin)",
)
async def record_payout(payload: PayoutCreate, staff: StaffUser, db: DbSession) -> JSONResponse:
    payout = await service.record_payout(db, staff, payload)
    return success_response(
        StaffPayoutRead.model_validate(payout), "Payout recorded", status.HTTP_201_CREATED
    )


@router.get(
    "/manage/payouts",
    response_model=ApiResponse[Page[StaffPayoutRead]],
    summary="Recorded payouts in the states you can access (director/admin)",
)
async def list_payouts(
    params: Annotated[StaffPayoutQuery, Query()], staff: StaffUser, db: DbSession
) -> JSONResponse:
    items, total = await service.list_payouts(db, staff, params)
    page = Page.build([StaffPayoutRead.model_validate(p) for p in items], total, params)
    return success_response(page, "Payouts retrieved")


@router.get(
    "/manage/payouts/{payout_id}",
    response_model=ApiResponse[StaffPayoutRead],
    summary="One payout (director/admin)",
)
async def get_payout(payout_id: uuid.UUID, staff: StaffUser, db: DbSession) -> JSONResponse:
    payout = await service.get_payout(db, staff, payout_id)
    return success_response(StaffPayoutRead.model_validate(payout), "Payout retrieved")


@router.post(
    "/manage/payouts/{payout_id}/void",
    response_model=ApiResponse[StaffPayoutRead],
    summary="Void a payout recorded by mistake; its earnings become unpaid (director/admin)",
)
async def void_payout(
    payout_id: uuid.UUID, payload: VoidRequest, staff: StaffUser, db: DbSession
) -> JSONResponse:
    payout = await service.get_payout(db, staff, payout_id)
    payout = await service.void_payout(db, staff, payout, payload.reason)
    return success_response(StaffPayoutRead.model_validate(payout), "Payout voided")
