import uuid
from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.exceptions import ContentTooLargeError, NotFoundError, UnsupportedMediaTypeError
from app.core.pagination import paginate
from app.core.storage import Storage
from app.modules.media.models import MediaFile
from app.modules.media.schemas import MediaQuery
from app.modules.users.models import User

MAX_IMAGE_BYTES = settings.max_image_size_mb * 1024 * 1024


def detect_image_type(data: bytes) -> tuple[str, str] | None:
    """(content type, extension) from the file's first bytes; the client's claim is ignored."""
    if data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg", "jpg"
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png", "png"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp", "webp"
    return None


def detect_document_type(data: bytes) -> tuple[str, str] | None:
    """Like `detect_image_type`, but also accepts PDF (scanned licences, certificates)."""
    if data.startswith(b"%PDF-"):
        return "application/pdf", "pdf"
    return detect_image_type(data)


async def upload_image(
    db: AsyncSession, storage: Storage, user: User, data: bytes, filename: str | None
) -> MediaFile:
    if len(data) > MAX_IMAGE_BYTES:
        raise ContentTooLargeError(f"Images must be {settings.max_image_size_mb} MB or smaller")
    detected = detect_image_type(data)
    if detected is None:
        raise UnsupportedMediaTypeError("Only JPEG, PNG and WebP images are allowed")
    content_type, extension = detected

    now = datetime.now(UTC)
    key = f"images/{now:%Y/%m}/{uuid.uuid4().hex}.{extension}"
    await storage.save(key, data, content_type)
    media = MediaFile(
        key=key,
        content_type=content_type,
        size_bytes=len(data),
        original_filename=(filename or "")[:255] or None,
        uploaded_by_id=user.id,
    )
    db.add(media)
    try:
        await db.commit()
    except Exception:
        await storage.delete(key)  # don't leave an orphaned file behind
        raise
    await db.refresh(media)
    return media


async def get_media(db: AsyncSession, media_id: uuid.UUID) -> MediaFile:
    media = await db.get(MediaFile, media_id)
    if media is None:
        raise NotFoundError("Image not found")
    return media


async def list_media(db: AsyncSession, params: MediaQuery) -> tuple[list[MediaFile], int]:
    query = select(MediaFile).order_by(MediaFile.created_at.desc(), MediaFile.id)
    if params.uploaded_by_id is not None:
        query = query.where(MediaFile.uploaded_by_id == params.uploaded_by_id)
    return await paginate(db, query, params)
