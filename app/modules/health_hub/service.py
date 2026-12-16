import uuid
from datetime import UTC, datetime

from sqlalchemy import exists, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import BadRequestError, ConflictError, ForbiddenError, NotFoundError
from app.core.pagination import paginate
from app.core.text import plain_text, slugify, unique_slug
from app.modules.audit import service as audit
from app.modules.audit.models import AuditAction
from app.modules.health_hub.models import Article, ArticleCategory, ArticleStatus
from app.modules.health_hub.schemas import (
    ArticleCreate,
    ArticleUpdate,
    CategoryCreate,
    CategoryUpdate,
    ManageArticleQuery,
    PublicArticleQuery,
)
from app.modules.media import service as media_service
from app.modules.users.models import User, UserRole

ENTITY = "article"


# --------------------------------------------------------------------------- categories


async def list_categories(db: AsyncSession) -> list[ArticleCategory]:
    result = await db.scalars(select(ArticleCategory).order_by(ArticleCategory.name))
    return list(result)


async def get_category(db: AsyncSession, category_id: int) -> ArticleCategory:
    category = await db.get(ArticleCategory, category_id)
    if category is None:
        raise NotFoundError("Category not found")
    return category


async def _ensure_category_name_free(
    db: AsyncSession, name: str, exclude: int | None = None
) -> None:
    query = exists().where(func.lower(ArticleCategory.name) == name.lower())
    if exclude is not None:
        query = query.where(ArticleCategory.id != exclude)
    if await db.scalar(select(query)):
        raise ConflictError("A category with this name already exists")


async def _category_slug_taken(db: AsyncSession, slug: str) -> bool:
    return bool(await db.scalar(select(exists().where(ArticleCategory.slug == slug))))


async def create_category(db: AsyncSession, data: CategoryCreate) -> ArticleCategory:
    await _ensure_category_name_free(db, data.name)
    slug = await unique_slug(
        slugify(data.name, 120), lambda s: _category_slug_taken(db, s), max_length=120
    )
    category = ArticleCategory(name=data.name, slug=slug, description=data.description)
    db.add(category)
    await _commit(db, "A category with this name already exists")
    return category


async def update_category(
    db: AsyncSession, category: ArticleCategory, data: CategoryUpdate
) -> ArticleCategory:
    """Renaming keeps the slug, so category links keep working."""
    changes = data.model_dump(exclude_unset=True)
    if changes.get("name") is not None:
        await _ensure_category_name_free(db, changes["name"], exclude=category.id)
        category.name = changes["name"]
    if "description" in changes:
        category.description = changes["description"]
    await _commit(db, "A category with this name already exists")
    return category


# --------------------------------------------------------------------------- public reads


async def list_published(db: AsyncSession, params: PublicArticleQuery) -> tuple[list[Article], int]:
    query = (
        select(Article)
        .where(Article.status == ArticleStatus.PUBLISHED)
        .order_by(Article.published_at.desc(), Article.id)
    )
    if params.category:
        query = query.where(
            Article.category_id.in_(
                select(ArticleCategory.id).where(ArticleCategory.slug == params.category)
            )
        )
    if params.q:
        query = query.where(Article.title.icontains(params.q, autoescape=True))
    return await paginate(db, query, params)


async def get_published_by_slug(db: AsyncSession, slug: str) -> Article:
    article = await db.scalar(
        select(Article).where(Article.slug == slug, Article.status == ArticleStatus.PUBLISHED)
    )
    if article is None:
        raise NotFoundError("Article not found")
    return article


# --------------------------------------------------------------------------- staff reads


async def get_article(db: AsyncSession, article_id: uuid.UUID) -> Article:
    article = await db.get(Article, article_id, populate_existing=True)
    if article is None:
        raise NotFoundError("Article not found")
    return article


async def list_articles(db: AsyncSession, params: ManageArticleQuery) -> tuple[list[Article], int]:
    query = select(Article).order_by(Article.updated_at.desc(), Article.id)
    if params.status is not None:
        query = query.where(Article.status == params.status)
    if params.author_id is not None:
        query = query.where(Article.author_id == params.author_id)
    if params.category_id is not None:
        query = query.where(Article.category_id == params.category_id)
    if params.q:
        query = query.where(Article.title.icontains(params.q, autoescape=True))
    return await paginate(db, query, params)


# --------------------------------------------------------------------------- staff commands


async def _commit(db: AsyncSession, conflict_message: str) -> None:
    try:
        await db.commit()
    except IntegrityError as exc:
        await db.rollback()
        raise ConflictError(conflict_message) from exc


def _ensure_can_edit(user: User, article: Article) -> None:
    if user.role is not UserRole.DIRECTOR and article.author_id != user.id:
        raise ForbiddenError("Only the author or the Director can change this article")


async def _article_slug_taken(
    db: AsyncSession, slug: str, exclude: uuid.UUID | None = None
) -> bool:
    query = exists().where(Article.slug == slug)
    if exclude is not None:
        query = query.where(Article.id != exclude)
    return bool(await db.scalar(select(query)))


async def _check_references(
    db: AsyncSession, cover_image_id: uuid.UUID | None, category_id: int | None
) -> None:
    if cover_image_id is not None:
        await media_service.get_media(db, cover_image_id)
    if category_id is not None:
        await get_category(db, category_id)


async def create_article(db: AsyncSession, author: User, data: ArticleCreate) -> Article:
    await _check_references(db, data.cover_image_id, data.category_id)
    slug = await unique_slug(slugify(data.title, 220), lambda s: _article_slug_taken(db, s), 220)
    article = Article(**data.model_dump(), slug=slug, author_id=author.id)
    db.add(article)
    await _commit(db, "An article with this slug already exists")
    return await get_article(db, article.id)


async def update_article(
    db: AsyncSession, user: User, article: Article, data: ArticleUpdate
) -> Article:
    _ensure_can_edit(user, article)
    changes = data.model_dump(exclude_unset=True)
    for field in ("title", "slug", "body"):
        if field in changes and changes[field] is None:
            del changes[field]  # required fields can't be cleared

    if "slug" in changes and changes["slug"] != article.slug:
        if article.published_at is not None:
            raise BadRequestError("The link of a published article can't be changed")
        if await _article_slug_taken(db, changes["slug"], exclude=article.id):
            raise ConflictError("This slug is already used by another article")
    if article.status is ArticleStatus.PUBLISHED and "body" in changes:
        _ensure_has_content(changes["body"])
    await _check_references(db, changes.get("cover_image_id"), changes.get("category_id"))

    for field, value in changes.items():
        setattr(article, field, value)
    await _commit(db, "An article with this slug already exists")
    return await get_article(db, article.id)


def _ensure_has_content(body: str) -> None:
    if not plain_text(body):
        raise BadRequestError("Add some content before publishing")


async def publish(db: AsyncSession, user: User, article: Article) -> Article:
    _ensure_can_edit(user, article)
    if article.status is ArticleStatus.PUBLISHED:
        raise BadRequestError("Article is already published")
    _ensure_has_content(article.body)
    article.status = ArticleStatus.PUBLISHED
    article.published_at = article.published_at or datetime.now(UTC)
    audit.record(
        db, actor_id=user.id, action=AuditAction.ARTICLE_PUBLISHED,
        entity_type=ENTITY, entity_id=article.id, details={"slug": article.slug},
    )  # fmt: skip
    await _commit(db, "Could not publish the article")
    return await get_article(db, article.id)


async def unpublish(db: AsyncSession, user: User, article: Article) -> Article:
    _ensure_can_edit(user, article)
    if article.status is not ArticleStatus.PUBLISHED:
        raise BadRequestError("Only published articles can be unpublished")
    article.status = ArticleStatus.DRAFT
    audit.record(
        db, actor_id=user.id, action=AuditAction.ARTICLE_UNPUBLISHED,
        entity_type=ENTITY, entity_id=article.id, details={"slug": article.slug},
    )  # fmt: skip
    await _commit(db, "Could not unpublish the article")
    return await get_article(db, article.id)


async def delete_article(db: AsyncSession, user: User, article: Article) -> None:
    _ensure_can_edit(user, article)
    if article.status is ArticleStatus.PUBLISHED:
        raise BadRequestError("Unpublish the article before deleting it")
    audit.record(
        db, actor_id=user.id, action=AuditAction.ARTICLE_DELETED,
        entity_type=ENTITY, entity_id=article.id,
        details={"title": article.title, "slug": article.slug},
    )  # fmt: skip
    await db.delete(article)
    await db.commit()
