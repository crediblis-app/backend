from fastapi import APIRouter
from fastapi.responses import JSONResponse

from app.core.deps import DbSession
from app.core.responses import ApiResponse, success_response
from app.modules.locations import service
from app.modules.locations.schemas import LGARead, StateRead

router = APIRouter(prefix="/locations", tags=["Locations"])


@router.get("/states", response_model=ApiResponse[list[StateRead]])
async def list_states(db: DbSession) -> JSONResponse:
    states = await service.list_states(db)
    return success_response([StateRead.model_validate(s) for s in states], "States retrieved")


@router.get("/states/{state_id}/lgas", response_model=ApiResponse[list[LGARead]])
async def list_lgas(state_id: int, db: DbSession) -> JSONResponse:
    lgas = await service.list_lgas(db, state_id)
    return success_response([LGARead.model_validate(lga) for lga in lgas], "LGAs retrieved")
