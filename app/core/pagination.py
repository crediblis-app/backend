"""Standard pagination for list endpoints.

Usage in a router::

    async def list_things(params: Annotated[ThingQuery, Query()], db: DbSession):
        items, total = await paginate(db, select(Thing), params)
        return success_response(Page.build([ThingRead.model_validate(i) for i in items],
                                           total, params))

where `ThingQuery` subclasses `PageParams` and adds the endpoint's filters.
"""

import math
from typing import Any

from pydantic import BaseModel, Field
from sqlalchemy import Select, func, select
from sqlalchemy.ext.asyncio import AsyncSession


class PageParams(BaseModel):
    page: int = Field(default=1, ge=1)
    page_size: int = Field(default=20, ge=1, le=100)

    @property
    def offset(self) -> int:
        return (self.page - 1) * self.page_size


class Page[T](BaseModel):
    items: list[T]
    total: int
    page: int
    page_size: int
    pages: int

    @classmethod
    def build(cls, items: list[T], total: int, params: PageParams) -> "Page[T]":
        return cls(
            items=items,
            total=total,
            page=params.page,
            page_size=params.page_size,
            pages=math.ceil(total / params.page_size) if total else 0,
        )


async def paginate(
    db: AsyncSession, statement: Select[Any], params: PageParams
) -> tuple[list[Any], int]:
    """Run `statement` for one page and return (rows, total matching rows)."""
    count_query = select(func.count()).select_from(statement.order_by(None).subquery())
    total = await db.scalar(count_query) or 0
    result = await db.scalars(statement.offset(params.offset).limit(params.page_size))
    return list(result.unique()), total
