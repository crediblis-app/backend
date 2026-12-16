import uuid

from sqlalchemy import exists, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import ConflictError, NotFoundError
from app.core.pagination import paginate
from app.core.text import slugify, unique_slug
from app.modules.audit import service as audit
from app.modules.audit.models import AuditAction
from app.modules.catalog.models import Service
from app.modules.catalog.schemas import ServiceCreate, ServiceQuery, ServiceUpdate
from app.modules.media import service as media_service
from app.modules.users.models import User

ENTITY = "service"
ORDERING = (Service.display_order, Service.name)


async def list_active(db: AsyncSession) -> list[Service]:
    result = await db.scalars(select(Service).where(Service.is_active).order_by(*ORDERING))
    return list(result.unique())


async def get_active_by_slug(db: AsyncSession, slug: str) -> Service:
    service = await db.scalar(select(Service).where(Service.slug == slug, Service.is_active))
    if service is None:
        raise NotFoundError("Service not found")
    return service


async def get_service(db: AsyncSession, service_id: uuid.UUID) -> Service:
    service = await db.get(Service, service_id, populate_existing=True)
    if service is None:
        raise NotFoundError("Service not found")
    return service


async def list_services(db: AsyncSession, params: ServiceQuery) -> tuple[list[Service], int]:
    query = select(Service).order_by(*ORDERING)
    if params.is_active is not None:
        query = query.where(Service.is_active == params.is_active)
    if params.q:
        query = query.where(Service.name.icontains(params.q, autoescape=True))
    return await paginate(db, query, params)


async def _slug_taken(db: AsyncSession, slug: str, exclude: uuid.UUID | None = None) -> bool:
    query = exists().where(Service.slug == slug)
    if exclude is not None:
        query = query.where(Service.id != exclude)
    return bool(await db.scalar(select(query)))


async def _ensure_name_free(db: AsyncSession, name: str, exclude: uuid.UUID | None = None) -> None:
    query = exists().where(func.lower(Service.name) == name.lower())
    if exclude is not None:
        query = query.where(Service.id != exclude)
    if await db.scalar(select(query)):
        raise ConflictError("A service with this name already exists")


async def _commit(db: AsyncSession) -> None:
    try:
        await db.commit()
    except IntegrityError as exc:
        await db.rollback()
        raise ConflictError("A service with this name or slug already exists") from exc


async def create_service(db: AsyncSession, director: User, data: ServiceCreate) -> Service:
    await _ensure_name_free(db, data.name)
    if data.image_id is not None:
        await media_service.get_media(db, data.image_id)
    service = Service(
        **data.model_dump(),
        slug=await unique_slug(slugify(data.name), lambda s: _slug_taken(db, s)),
    )
    db.add(service)
    await db.flush()
    audit.record(
        db, actor_id=director.id, action=AuditAction.SERVICE_CREATED,
        entity_type=ENTITY, entity_id=service.id, details={"name": service.name},
    )  # fmt: skip
    await _commit(db)
    return await get_service(db, service.id)


async def update_service(
    db: AsyncSession, director: User, service: Service, data: ServiceUpdate
) -> Service:
    changes = data.model_dump(exclude_unset=True)
    if changes.get("name") is not None:
        await _ensure_name_free(db, changes["name"], exclude=service.id)
    if changes.get("slug") is not None and await _slug_taken(db, changes["slug"], service.id):
        raise ConflictError("This slug is already used by another service")
    if changes.get("image_id") is not None:
        await media_service.get_media(db, changes["image_id"])
    for field in ("name", "slug", "summary", "is_active", "display_order"):
        if field in changes and changes[field] is None:
            del changes[field]  # these can't be cleared, only changed

    for field, value in changes.items():
        setattr(service, field, value)
    audit.record(
        db, actor_id=director.id, action=AuditAction.SERVICE_UPDATED,
        entity_type=ENTITY, entity_id=service.id, details={"fields": sorted(changes)},
    )  # fmt: skip
    await _commit(db)
    return await get_service(db, service.id)
