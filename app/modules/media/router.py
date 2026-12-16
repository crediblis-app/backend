import asyncio
from typing import Annotated

from fastapi import APIRouter, Depends, File, Query, UploadFile, status
from fastapi.responses import FileResponse, JSONResponse

from app.core.deps import DbSession, StaffUser
from app.core.exceptions import NotFoundError
from app.core.pagination import Page
from app.core.responses import ApiResponse, success_response
from app.core.storage import (
    LocalPrivateStorage,
    PrivateStorage,
    Storage,
    get_private_storage,
    get_storage,
)
from app.modules.media import service
from app.modules.media.schemas import MediaQuery, MediaRead

router = APIRouter(prefix="/media", tags=["Media"])
files_router = APIRouter(tags=["Media"])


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


@files_router.get(
    "/files/{token}",
    response_class=FileResponse,
    summary="Open a private file through a signed link (local storage only)",
    responses={404: {"description": "Link invalid or expired"}},
)
async def download_private_file(
    token: str, storage: Annotated[PrivateStorage, Depends(get_private_storage)]
) -> FileResponse:
    """The link itself is the permission: it is signed and expires within minutes. With S3
    storage, signed links point at the bucket directly and this endpoint is unused."""
    resolved = storage.resolve_token(token) if isinstance(storage, LocalPrivateStorage) else None
    if resolved is None or not await asyncio.to_thread(resolved[0].is_file):
        raise NotFoundError("This link is invalid or has expired")
    path, filename = resolved
    return FileResponse(
        path,
        filename=filename,
        content_disposition_type="inline",
        headers={"Cache-Control": "private, no-store"},
    )
