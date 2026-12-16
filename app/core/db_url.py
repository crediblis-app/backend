"""Accept database URLs exactly as hosting providers (Neon, Supabase, Render, ...) give them.

Those URLs are written for libpq tools: `postgresql://...?sslmode=require&channel_binding=require`.
This app talks to Postgres through asyncpg, which needs `postgresql+asyncpg://` and `ssl=...`.
"""

import uuid
from typing import Any

from sqlalchemy.engine import make_url

_LIBPQ_DRIVERS = {"postgres", "postgresql", "postgresql+psycopg", "postgresql+psycopg2"}


def normalize_database_url(raw: str) -> str:
    url = make_url(raw)
    if url.drivername in _LIBPQ_DRIVERS:
        url = url.set(drivername="postgresql+asyncpg")
    if url.drivername == "postgresql+asyncpg":
        query = dict(url.query)
        sslmode = query.pop("sslmode", None)
        # asyncpg negotiates SCRAM authentication itself and has no channel_binding option.
        # TLS is still enforced through `ssl`.
        query.pop("channel_binding", None)
        if sslmode is not None and "ssl" not in query:
            query["ssl"] = sslmode
        url = url.set(query=query)
    return url.render_as_string(hide_password=False)


def engine_options(database_url: str) -> dict[str, Any]:
    """Extra `create_async_engine` arguments for the given database.

    Behind PgBouncer (e.g. Neon's `-pooler` host) consecutive queries may run on different
    server connections, so asyncpg's per-connection prepared-statement cache must be off and
    statement names must be unique. This is SQLAlchemy's documented setup for PgBouncer.
    """
    url = make_url(database_url)
    if url.drivername == "postgresql+asyncpg" and "-pooler" in (url.host or ""):
        return {
            "connect_args": {
                "statement_cache_size": 0,
                "prepared_statement_name_func": lambda: f"__asyncpg_{uuid.uuid4()}__",
            }
        }
    return {}
