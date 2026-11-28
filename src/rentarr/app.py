"""FastAPI application factory and lifespan management."""

from __future__ import annotations

from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles

from rentarr import __version__
from rentarr.api.router import api_router
from rentarr.config import settings
from rentarr.database import DatabaseManager
from rentarr.services.scheduler import AutomationScheduler
from rentarr.services.torrent_engine import get_builtin_manager
from rentarr.web.routes import router as web_router

WEB_DIR = Path(__file__).resolve().parent / "web"


def create_app(database_url: str | None = None, *, enable_scheduler: bool | None = None) -> FastAPI:
    """Create and configure the Rentarr FastAPI application."""
    db_url = database_url or settings.resolved_database_url()
    db = DatabaseManager(db_url)
    scheduler = AutomationScheduler(db)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        await db.init_db(settings.data_dir)
        get_builtin_manager(settings.data_dir).ensure_all_started()
        should_schedule = settings.enable_scheduler if enable_scheduler is None else enable_scheduler
        if should_schedule:
            scheduler.start()
        try:
            yield
        finally:
            scheduler.shutdown()
            await get_builtin_manager(settings.data_dir).shutdown_all()
            await db.dispose()

    app = FastAPI(
        title="Rentarr",
        description="Unified *arr media automation stack (Sonarr + Radarr + Prowlarr + Bazarr + Overseerr)",
        version=__version__,
        lifespan=lifespan,
    )
    app.state.db = db
    app.state.scheduler = scheduler

    app.mount("/static", StaticFiles(directory=str(WEB_DIR / "static")), name="static")
    app.include_router(api_router)
    app.include_router(web_router)

    @app.get("/health", tags=["system"])
    async def health() -> dict[str, str]:
        return {"status": "ok", "version": __version__}

    return app
