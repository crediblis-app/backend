import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles

from app.api import api_router
from app.core.config import settings
from app.core.exceptions import register_exception_handlers


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    """Start the job scheduler inside the API when SCHEDULER_ENABLED=true."""
    if not settings.scheduler_enabled:
        yield
        return
    from app.jobs.scheduler import Scheduler, default_jobs

    stop = asyncio.Event()
    task = asyncio.create_task(Scheduler(default_jobs()).run(stop))
    try:
        yield
    finally:
        stop.set()
        await task


def create_app() -> FastAPI:
    app = FastAPI(
        lifespan=lifespan,
        title=settings.app_name,
        version="0.1.0",
        openapi_url=f"{settings.api_v1_prefix}/openapi.json",
        docs_url="/docs",
        redoc_url="/redoc",
    )
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )
    register_exception_handlers(app)
    app.include_router(api_router, prefix=settings.api_v1_prefix)
    if settings.storage_backend == "local":
        # Local development only. In production, files are served by the web server or a CDN.
        app.mount(
            settings.media_url_path,
            StaticFiles(directory=settings.media_root, check_dir=False),
            name="media",
        )
    return app


app = create_app()
