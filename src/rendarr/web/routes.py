"""Server-rendered Jinja2 page routes for the unified Rendarr Web UI."""

from __future__ import annotations

from pathlib import Path

from urllib.parse import urlencode

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, RedirectResponse
from fastapi.templating import Jinja2Templates
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from rendarr.api.deps import get_db
from rendarr.models import DownloadClient, DownloadQueueItem, Series
from rendarr.schemas import DownloadClientOut, DownloadQueueOut

STATIC_DIR = Path(__file__).resolve().parent / "static"
TEMPLATES_DIR = Path(__file__).resolve().parent / "templates"
templates = Jinja2Templates(directory=str(TEMPLATES_DIR))

router = APIRouter(include_in_schema=False)


def _ctx(active_nav: str, page_title: str, **extra) -> dict:
    return {
        "active_nav": active_nav,
        "page_title": page_title,
        **extra,
    }


@router.get("/", response_class=HTMLResponse)
async def page_dashboard(request: Request) -> HTMLResponse:
    return templates.TemplateResponse(request, "dashboard.html", _ctx("dashboard", "Overview"))


@router.get("/library", response_class=HTMLResponse)
async def page_library(request: Request) -> HTMLResponse:
    return templates.TemplateResponse(request, "library.html", _ctx("library", "Library"))


def _library_redirect(default_tab: str, request: Request) -> RedirectResponse:
    params = dict(request.query_params)
    if params.get("tab") not in {"all", "movies", "series", "watch"}:
        params["tab"] = default_tab
    return RedirectResponse(url=f"/library?{urlencode(params)}", status_code=302)


@router.get("/movies")
async def page_movies(request: Request) -> RedirectResponse:
    return _library_redirect("movies", request)


@router.get("/series")
async def page_series(request: Request) -> RedirectResponse:
    return _library_redirect("series", request)


@router.get("/series/{series_id}", response_class=HTMLResponse)
async def page_series_detail(
    series_id: int, request: Request, session: AsyncSession = Depends(get_db)
) -> HTMLResponse:
    series = (await session.execute(select(Series).where(Series.id == series_id))).scalar_one_or_none()
    if not series:
        raise HTTPException(status_code=404, detail="Series not found")
    return templates.TemplateResponse(
        request,
        "series_detail.html",
        _ctx("library", series.title, series_id=series_id),
    )


@router.get("/watch")
async def page_watch(request: Request) -> RedirectResponse:
    return _library_redirect("watch", request)


@router.get("/discover", response_class=HTMLResponse)
async def page_discover(request: Request) -> HTMLResponse:
    return templates.TemplateResponse(request, "discover.html", _ctx("discover", "Discover"))


@router.get("/requests", response_class=HTMLResponse)
async def page_requests(request: Request) -> HTMLResponse:
    return templates.TemplateResponse(request, "requests.html", _ctx("requests", "Requests"))


@router.get("/indexers", response_class=HTMLResponse)
async def page_indexers(request: Request) -> HTMLResponse:
    return templates.TemplateResponse(request, "indexers.html", _ctx("indexers", "Indexers"))


@router.get("/downloads", response_class=HTMLResponse)
async def page_downloads(request: Request, session: AsyncSession = Depends(get_db)) -> HTMLResponse:
    queue_rows = (
        await session.execute(select(DownloadQueueItem).order_by(DownloadQueueItem.created_at.desc()))
    ).scalars().all()
    client_rows = (
        await session.execute(
            select(DownloadClient).order_by(DownloadClient.priority.asc(), DownloadClient.name.asc())
        )
    ).scalars().all()
    initial_queue = [
        DownloadQueueOut.model_validate(item).model_dump(mode="json") for item in queue_rows
    ]
    initial_clients = [
        DownloadClientOut.model_validate(cfg).model_dump(mode="json") for cfg in client_rows
    ]
    return templates.TemplateResponse(
        request,
        "downloads.html",
        _ctx(
            "downloads",
            "Downloads",
            initial_queue=initial_queue,
            initial_clients=initial_clients,
        ),
    )


@router.get("/subtitles", response_class=HTMLResponse)
async def page_subtitles(request: Request) -> HTMLResponse:
    return templates.TemplateResponse(request, "subtitles.html", _ctx("subtitles", "Subtitles"))


@router.get("/transcode", response_class=HTMLResponse)
async def page_transcode(request: Request) -> HTMLResponse:
    return templates.TemplateResponse(request, "transcode.html", _ctx("transcode", "Transcode"))


@router.get("/calendar", response_class=HTMLResponse)
async def page_calendar(request: Request) -> HTMLResponse:
    return templates.TemplateResponse(request, "calendar.html", _ctx("calendar", "Calendar"))


@router.get("/settings", response_class=HTMLResponse)
async def page_settings(request: Request) -> HTMLResponse:
    return templates.TemplateResponse(request, "settings.html", _ctx("settings", "Settings"))


@router.get("/manifest.webmanifest")
async def pwa_manifest() -> FileResponse:
    return FileResponse(
        STATIC_DIR / "manifest.webmanifest",
        media_type="application/manifest+json",
    )


@router.get("/favicon.ico")
async def favicon() -> FileResponse:
    return FileResponse(
        STATIC_DIR / "icons" / "favicon.ico",
        media_type="image/x-icon",
    )


@router.get("/sw.js")
async def pwa_service_worker() -> FileResponse:
    return FileResponse(
        STATIC_DIR / "sw.js",
        media_type="application/javascript",
        headers={"Service-Worker-Allowed": "/"},
    )
