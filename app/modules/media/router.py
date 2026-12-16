from typing import Annotated

from fastapi import APIRouter, Depends, File, Query, UploadFile, status
from fastapi.responses import JSONResponse

from app.core.deps import DbSession, StaffUser
from app.core.pagination import Page
from app.core.responses import ApiResponse, success_response
from app.core.storage import Storage, get_storage
from app.modules.media import service
from app.modules.media.schemas import MediaQuery, MediaRead

router = APIRouter(prefix="/media", tags=["Media"])


@router.post(
    "/images",
    response_model=ApiResponse[MediaRead],
    status_code=status.HTTP_201_CREATED,
    summary="Upload an image (director/admin)",
)
async def upload_image(
    file: Annotated[UploadFile, File(description="JPEG, PNG or WebP image")],
    user: StaffUser,
    db: DbSession,
    storage: Annotated[Storage, Depends(get_storage)],
) -> JSONResponse:
    data = await file.read(service.MAX_IMAGE_BYTES + 1)  # one byte over is enough to reject
    media = await service.upload_image(db, storage, user, data, file.filename)
    return success_response(
        MediaRead.model_validate(media), "Image uploaded", status.HTTP_201_CREATED
    )


@router.get(
    "/images",
    response_model=ApiResponse[Page[MediaRead]],
    summary="List uploaded images (director/admin)",
)
async def list_images(
    params: Annotated[MediaQuery, Query()], _: StaffUser, db: DbSession
) -> JSONResponse:
    items, total = await service.list_media(db, params)
    page = Page.build([MediaRead.model_validate(m) for m in items], total, params)
    return success_response(page, "Images retrieved")
