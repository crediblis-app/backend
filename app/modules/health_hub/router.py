import uuid
from typing import Annotated

from fastapi import APIRouter, Query, status
from fastapi.responses import JSONResponse

from app.core.deps import DbSession, StaffUser
from app.core.pagination import Page
from app.core.responses import ApiResponse, success_response
from app.modules.health_hub import service
from app.modules.health_hub.schemas import (
    ArticleCreate,
    ArticleManageRead,
    ArticleManageSummary,
    ArticlePublic,
    ArticleSummary,
    ArticleUpdate,
    CategoryCreate,
    CategoryRead,
    CategoryUpdate,
    ManageArticleQuery,
    PublicArticleQuery,
)

router = APIRouter(tags=["Health Hub"])


def _manage(article: object) -> ArticleManageRead:
    return ArticleManageRead.model_validate(article)


# --------------------------------------------------------------------------- public


@router.get(
    "/health-hub/categories",
    response_model=ApiResponse[list[CategoryRead]],
    summary="List article categories (public)",
)
async def list_categories(db: DbSession) -> JSONResponse:
    categories = await service.list_categories(db)
    return success_response(
        [CategoryRead.model_validate(c) for c in categories], "Categories retrieved"
    )


@router.get(
    "/health-hub/articles",
    response_model=ApiResponse[Page[ArticleSummary]],
    summary="List published articles, newest first (public)",
)
async def list_published_articles(
    params: Annotated[PublicArticleQuery, Query()], db: DbSession
) -> JSONResponse:
    items, total = await service.list_published(db, params)
    page = Page.build([ArticleSummary.model_validate(a) for a in items], total, params)
    return success_response(page, "Articles retrieved")


@router.get(
    "/health-hub/articles/{slug}",
    response_model=ApiResponse[ArticlePublic],
    summary="A published article (public)",
)
async def get_published_article(slug: str, db: DbSession) -> JSONResponse:
    article = await service.get_published_by_slug(db, slug)
    return success_response(ArticlePublic.model_validate(article), "Article retrieved")


# --------------------------------------------------------------------------- staff: categories


@router.post(
    "/manage/health-hub/categories",
    response_model=ApiResponse[CategoryRead],
    status_code=status.HTTP_201_CREATED,
    summary="Add a category (director/admin)",
)
async def create_category(payload: CategoryCreate, _: StaffUser, db: DbSession) -> JSONResponse:
    category = await service.create_category(db, payload)
    return success_response(
        CategoryRead.model_validate(category), "Category created", status.HTTP_201_CREATED
    )


@router.patch(
    "/manage/health-hub/categories/{category_id}",
    response_model=ApiResponse[CategoryRead],
    summary="Rename or describe a category (director/admin)",
)
async def update_category(
    category_id: int, payload: CategoryUpdate, _: StaffUser, db: DbSession
) -> JSONResponse:
    category = await service.get_category(db, category_id)
    category = await service.update_category(db, category, payload)
    return success_response(CategoryRead.model_validate(category), "Category updated")


# --------------------------------------------------------------------------- staff: articles


@router.get(
    "/manage/health-hub/articles",
    response_model=ApiResponse[Page[ArticleManageSummary]],
    summary="List all articles, drafts included (director/admin)",
)
async def list_articles(
    params: Annotated[ManageArticleQuery, Query()], _: StaffUser, db: DbSession
) -> JSONResponse:
    items, total = await service.list_articles(db, params)
    page = Page.build([ArticleManageSummary.model_validate(a) for a in items], total, params)
    return success_response(page, "Articles retrieved")


@router.post(
    "/manage/health-hub/articles",
    response_model=ApiResponse[ArticleManageRead],
    status_code=status.HTTP_201_CREATED,
    summary="Write a new article; it starts as a draft (director/admin)",
)
async def create_article(payload: ArticleCreate, user: StaffUser, db: DbSession) -> JSONResponse:
    article = await service.create_article(db, user, payload)
    return success_response(_manage(article), "Draft created", status.HTTP_201_CREATED)


@router.get(
    "/manage/health-hub/articles/{article_id}",
    response_model=ApiResponse[ArticleManageRead],
    summary="An article by id, drafts included (director/admin)",
)
async def get_article(article_id: uuid.UUID, _: StaffUser, db: DbSession) -> JSONResponse:
    return success_response(_manage(await service.get_article(db, article_id)), "Article retrieved")


@router.patch(
    "/manage/health-hub/articles/{article_id}",
    response_model=ApiResponse[ArticleManageRead],
    summary="Edit an article (author or director)",
)
async def update_article(
    article_id: uuid.UUID, payload: ArticleUpdate, user: StaffUser, db: DbSession
) -> JSONResponse:
    article = await service.get_article(db, article_id)
    article = await service.update_article(db, user, article, payload)
    return success_response(_manage(article), "Article updated")


@router.post(
    "/manage/health-hub/articles/{article_id}/publish",
    response_model=ApiResponse[ArticleManageRead],
    summary="Publish an article (author or director)",
)
async def publish_article(article_id: uuid.UUID, user: StaffUser, db: DbSession) -> JSONResponse:
    article = await service.publish(db, user, await service.get_article(db, article_id))
    return success_response(_manage(article), "Article published")


@router.post(
    "/manage/health-hub/articles/{article_id}/unpublish",
    response_model=ApiResponse[ArticleManageRead],
    summary="Take an article off the site; it goes back to draft (author or director)",
)
async def unpublish_article(article_id: uuid.UUID, user: StaffUser, db: DbSession) -> JSONResponse:
    article = await service.unpublish(db, user, await service.get_article(db, article_id))
    return success_response(_manage(article), "Article unpublished")


@router.delete(
    "/manage/health-hub/articles/{article_id}",
    response_model=ApiResponse[None],
    summary="Delete a draft (author or director)",
)
async def delete_article(article_id: uuid.UUID, user: StaffUser, db: DbSession) -> JSONResponse:
    await service.delete_article(db, user, await service.get_article(db, article_id))
    return success_response(message="Article deleted")
