"""API routes for system status, profiles, root folders, settings, history, and tasks."""

from __future__ import annotations

import logging
import shutil
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from rendarr import __version__
from rendarr.api.deps import get_db, get_scheduler
from rendarr.config import settings
from rendarr.models import (
    DownloadClient,
    DownloadQueueItem,
    Episode,
    HistoryEvent,
    Indexer,
    MediaRequest,
    Movie,
    QualityProfile,
    RootFolder,
    Series,
    SubtitleProfile,
    TranscodeJob,
)
from rendarr.schemas import (
    DeleteMediaFilesIn,
    HistoryEventOut,
    OnboardingCompleteIn,
    QualityProfileIn,
    QualityProfileOut,
    QualityProfileReorderIn,
    ResetApplicationIn,
    RootFolderIn,
    RootFolderOut,
    SettingsUpdate,
    SubtitleProfileIn,
    SubtitleProfileOut,
)
from rendarr.services.onboarding import complete_onboarding, get_onboarding_status, skip_onboarding
from rendarr.services.qr import get_mobile_access_info
from rendarr.services.requests_service import evaluate_download_size_guard
from rendarr.services.reset import delete_all_media_files_from_disk, reset_application
from rendarr.services.scheduler import AutomationScheduler
from rendarr.services.settings_store import get_effective_settings, redact_default_keys, upsert_settings
from rendarr.services.subtitles import list_missing_subtitles
from rendarr.services.transcoder import get_ffmpeg_installer

router = APIRouter(prefix="/system", tags=["system"])
logger = logging.getLogger(__name__)


@router.get("/status")
async def system_status(
    session: AsyncSession = Depends(get_db),
    scheduler: AutomationScheduler = Depends(get_scheduler),
) -> dict[str, Any]:
    movie_total = (await session.execute(select(func.count(Movie.id)))).scalar_one()
    movie_files = (
        await session.execute(select(func.count(Movie.id)).where(Movie.has_file.is_(True)))
    ).scalar_one()
    series_total = (await session.execute(select(func.count(Series.id)))).scalar_one()
    ep_total = (await session.execute(select(func.count(Episode.id)))).scalar_one()
    ep_files = (
        await session.execute(select(func.count(Episode.id)).where(Episode.has_file.is_(True)))
    ).scalar_one()
    indexers_enabled = (
        await session.execute(select(func.count(Indexer.id)).where(Indexer.enabled.is_(True)))
    ).scalar_one()
    clients_enabled = (
        await session.execute(select(func.count(DownloadClient.id)).where(DownloadClient.enabled.is_(True)))
    ).scalar_one()
    queue_active = (
        await session.execute(
            select(func.count(DownloadQueueItem.id)).where(
                DownloadQueueItem.status.in_(["queued", "downloading", "paused"])
            )
        )
    ).scalar_one()
    requests_pending = (
        await session.execute(select(func.count(MediaRequest.id)).where(MediaRequest.status == "pending"))
    ).scalar_one()
    transcode_active = (
        await session.execute(
            select(func.count(TranscodeJob.id)).where(TranscodeJob.status.in_(["queued", "running"]))
        )
    ).scalar_one()

    missing_subs = await list_missing_subtitles(session)
    effective = await get_effective_settings(session)

    folders = []
    for rf in (await session.execute(select(RootFolder))).scalars().all():
        free_bytes = None
        p = Path(rf.path)
        if p.exists():
            free_bytes = shutil.disk_usage(p).free
        folders.append(
            {
                "id": rf.id,
                "path": rf.path,
                "media_type": rf.media_type,
                "is_default": rf.is_default,
                "free_space_bytes": free_bytes,
            }
        )

    return {
        "version": __version__,
        "counts": {
            "movies_total": movie_total,
            "movies_with_files": movie_files,
            "series_total": series_total,
            "episodes_total": ep_total,
            "episodes_with_files": ep_files,
            "indexers_enabled": indexers_enabled,
            "clients_enabled": clients_enabled,
            "queue_active": queue_active,
            "requests_pending": requests_pending,
            "missing_subtitles": len(missing_subs),
            "transcode_active": transcode_active,
        },
        "integrations": {
            "tmdb_configured": bool(effective["tmdb_api_key"]),
            "opensubtitles_configured": bool(effective["opensubtitles_api_key"]),
            "subdl_configured": bool(effective["subdl_api_key"]),
            "auto_approve_requests": bool(effective["auto_approve_requests"]),
        },
        "root_folders": folders,
        "tasks": scheduler.get_jobs_status(),
    }


@router.get("/onboarding")
async def onboarding_status(session: AsyncSession = Depends(get_db)) -> dict[str, Any]:
    return await get_onboarding_status(session)


@router.post("/onboarding/skip")
async def onboarding_skip(session: AsyncSession = Depends(get_db)) -> dict[str, Any]:
    return await skip_onboarding(session)


@router.post("/onboarding/complete")
async def onboarding_complete(
    payload: OnboardingCompleteIn,
    request: Request,
    session: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    result = await complete_onboarding(session, payload)
    if payload.install_ffmpeg:
        snap = get_ffmpeg_installer().start(request.app.state.db)
        result["ffmpeg_install"] = snap
    return result


@router.get("/settings")
async def get_settings(session: AsyncSession = Depends(get_db)) -> dict[str, Any]:
    return redact_default_keys(await get_effective_settings(session))


@router.put("/settings")
async def update_settings(
    payload: SettingsUpdate,
    session: AsyncSession = Depends(get_db),
    scheduler: AutomationScheduler = Depends(get_scheduler),
) -> dict[str, Any]:
    updated = await upsert_settings(session, payload.model_dump(exclude_unset=True))
    await scheduler.apply_runtime_settings(updated)
    level_name = str(updated.get("log_level", "info")).upper()
    level = getattr(logging, level_name, logging.INFO)
    logging.getLogger("rendarr").setLevel(level)
    return redact_default_keys(updated)


@router.get("/download-guard")
async def check_download_guard(
    size_bytes: int = Query(default=0, ge=0),
    media_type: str = Query(default="movie"),
    session: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """Evaluate whether a release triggers size or storage confirmation."""
    return await evaluate_download_size_guard(session, size_bytes, media_type)


@router.post("/reset")
async def reset_system(
    payload: ResetApplicationIn, session: AsyncSession = Depends(get_db)
) -> dict[str, Any]:
    try:
        await reset_application(session, settings.data_dir)
    except Exception as exc:
        logger.error("Full application reset failed (%s)", type(exc).__name__)
        raise HTTPException(
            status_code=500,
            detail="Full reset failed; the database transaction was rolled back.",
        ) from exc
    return {
        "ok": True,
        "message": "Application settings and data were reset. Files on disk were preserved.",
    }


@router.delete("/history")
async def clear_history(session: AsyncSession = Depends(get_db)) -> dict[str, int]:
    """Delete all activity history events."""
    result = await session.execute(delete(HistoryEvent))
    await session.commit()
    return {"deleted": int(result.rowcount or 0)}


@router.delete("/library")
async def clear_library(session: AsyncSession = Depends(get_db)) -> dict[str, Any]:
    """Remove all tracked movies, series, episodes, and requests without deleting disk files."""
    for model in (MediaRequest, Episode, Movie, Series):
        await session.execute(delete(model))
    await session.commit()
    return {
        "ok": True,
        "message": "Library database cleared. Files on disk were preserved.",
    }


@router.post("/media-files/delete")
async def delete_all_media_files(
    payload: DeleteMediaFilesIn, session: AsyncSession = Depends(get_db)
) -> dict[str, Any]:
    """Permanently delete all movie, episode, and subtitle media files on disk."""
    result = await delete_all_media_files_from_disk(session, settings.data_dir)
    return {"ok": True, **result}


@router.get("/history", response_model=list[HistoryEventOut])
async def get_history(
    limit: int = Query(default=50, ge=1, le=200),
    session: AsyncSession = Depends(get_db),
) -> list[HistoryEvent]:
    stmt = select(HistoryEvent).order_by(HistoryEvent.created_at.desc()).limit(limit)
    return list((await session.execute(stmt)).scalars().all())


@router.post("/tasks/{job_id}/run")
async def run_task(
    job_id: str, scheduler: AutomationScheduler = Depends(get_scheduler)
) -> dict[str, Any]:
    try:
        result = await scheduler.trigger_job(job_id)
        return {"ok": True, "job_id": job_id, "result": result}
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post("/scan")
async def run_library_scan_alias(
    scheduler: AutomationScheduler = Depends(get_scheduler),
) -> dict[str, Any]:
    """Alias for running the library disk scan task."""
    result = await scheduler.trigger_job("library_scan")
    return {"ok": True, "job_id": "library_scan", "result": result}


# --- Quality Profiles ---


@router.get("/quality-profiles", response_model=list[QualityProfileOut])
async def list_quality_profiles(session: AsyncSession = Depends(get_db)) -> list[QualityProfile]:
    stmt = select(QualityProfile).order_by(QualityProfile.sort_order.asc(), QualityProfile.id.asc())
    return list((await session.execute(stmt)).scalars().all())


@router.post("/quality-profiles", response_model=QualityProfileOut, status_code=status.HTTP_201_CREATED)
async def create_quality_profile(
    payload: QualityProfileIn, session: AsyncSession = Depends(get_db)
) -> QualityProfile:
    data = payload.model_dump()
    if data.get("sort_order") is None:
        max_order = (await session.execute(select(func.max(QualityProfile.sort_order)))).scalar_one_or_none()
        data["sort_order"] = (max_order + 1) if max_order is not None else 0
    qp = QualityProfile(**data)
    session.add(qp)
    await session.commit()
    await session.refresh(qp)
    return qp


@router.post("/quality-profiles/reorder", response_model=list[QualityProfileOut])
async def reorder_quality_profiles(
    payload: QualityProfileReorderIn, session: AsyncSession = Depends(get_db)
) -> list[QualityProfile]:
    stmt = select(QualityProfile).order_by(QualityProfile.sort_order.asc(), QualityProfile.id.asc())
    profiles = list((await session.execute(stmt)).scalars().all())
    by_id = {p.id: p for p in profiles}

    ordered: list[QualityProfile] = []
    seen: set[int] = set()
    for pid in payload.profile_ids:
        if pid in by_id and pid not in seen:
            ordered.append(by_id[pid])
            seen.add(pid)
    for p in profiles:
        if p.id not in seen:
            ordered.append(p)

    for idx, p in enumerate(ordered):
        p.sort_order = idx
    await session.commit()
    return ordered


@router.put("/quality-profiles/{profile_id}", response_model=QualityProfileOut)
async def update_quality_profile(
    profile_id: int, payload: QualityProfileIn, session: AsyncSession = Depends(get_db)
) -> QualityProfile:
    qp = await session.get(QualityProfile, profile_id)
    if not qp:
        raise HTTPException(status_code=404, detail="Quality profile not found")
    data = payload.model_dump()
    if data.get("sort_order") is None:
        data.pop("sort_order", None)
    for field, value in data.items():
        setattr(qp, field, value)
    await session.commit()
    await session.refresh(qp)
    return qp


@router.delete("/quality-profiles/{profile_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_quality_profile(profile_id: int, session: AsyncSession = Depends(get_db)) -> None:
    qp = await session.get(QualityProfile, profile_id)
    if not qp:
        raise HTTPException(status_code=404, detail="Quality profile not found")
    await session.delete(qp)
    await session.commit()


# --- Subtitle Profiles ---


@router.get("/subtitle-profiles", response_model=list[SubtitleProfileOut])
async def list_subtitle_profiles(session: AsyncSession = Depends(get_db)) -> list[SubtitleProfile]:
    stmt = select(SubtitleProfile).order_by(SubtitleProfile.id.asc())
    return list((await session.execute(stmt)).scalars().all())


@router.post("/subtitle-profiles", response_model=SubtitleProfileOut, status_code=status.HTTP_201_CREATED)
async def create_subtitle_profile(
    payload: SubtitleProfileIn, session: AsyncSession = Depends(get_db)
) -> SubtitleProfile:
    sp = SubtitleProfile(**payload.model_dump())
    session.add(sp)
    await session.commit()
    await session.refresh(sp)
    return sp


@router.put("/subtitle-profiles/{profile_id}", response_model=SubtitleProfileOut)
async def update_subtitle_profile(
    profile_id: int, payload: SubtitleProfileIn, session: AsyncSession = Depends(get_db)
) -> SubtitleProfile:
    sp = await session.get(SubtitleProfile, profile_id)
    if not sp:
        raise HTTPException(status_code=404, detail="Subtitle profile not found")
    for field, value in payload.model_dump().items():
        setattr(sp, field, value)
    await session.commit()
    await session.refresh(sp)
    return sp


@router.delete("/subtitle-profiles/{profile_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_subtitle_profile(profile_id: int, session: AsyncSession = Depends(get_db)) -> None:
    sp = await session.get(SubtitleProfile, profile_id)
    if not sp:
        raise HTTPException(status_code=404, detail="Subtitle profile not found")
    await session.delete(sp)
    await session.commit()


# --- Root Folders ---


@router.get("/root-folders", response_model=list[RootFolderOut])
async def list_root_folders(session: AsyncSession = Depends(get_db)) -> list[RootFolderOut]:
    rows = (await session.execute(select(RootFolder).order_by(RootFolder.id.asc()))).scalars().all()
    out: list[RootFolderOut] = []
    for rf in rows:
        p = Path(rf.path)
        free = shutil.disk_usage(p).free if p.exists() else None
        dto = RootFolderOut.model_validate(rf)
        dto.free_space_bytes = free
        out.append(dto)
    return out


@router.post("/root-folders", response_model=RootFolderOut, status_code=status.HTTP_201_CREATED)
async def create_root_folder(
    payload: RootFolderIn, session: AsyncSession = Depends(get_db)
) -> RootFolderOut:
    p = Path(payload.path).expanduser().resolve()
    p.mkdir(parents=True, exist_ok=True)
    rf = RootFolder(path=str(p), media_type=payload.media_type, is_default=payload.is_default)
    session.add(rf)
    await session.commit()
    await session.refresh(rf)
    dto = RootFolderOut.model_validate(rf)
    dto.free_space_bytes = shutil.disk_usage(p).free
    return dto


@router.put("/root-folders/{folder_id}", response_model=RootFolderOut)
async def update_root_folder(
    folder_id: int, payload: RootFolderIn, session: AsyncSession = Depends(get_db)
) -> RootFolderOut:
    rf = await session.get(RootFolder, folder_id)
    if not rf:
        raise HTTPException(status_code=404, detail="Root folder not found")
    p = Path(payload.path).expanduser().resolve()
    p.mkdir(parents=True, exist_ok=True)
    rf.path = str(p)
    rf.media_type = payload.media_type
    rf.is_default = payload.is_default
    await session.commit()
    await session.refresh(rf)
    dto = RootFolderOut.model_validate(rf)
    dto.free_space_bytes = shutil.disk_usage(p).free
    return dto


@router.delete("/root-folders/{folder_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_root_folder(folder_id: int, session: AsyncSession = Depends(get_db)) -> None:
    rf = await session.get(RootFolder, folder_id)
    if not rf:
        raise HTTPException(status_code=404, detail="Root folder not found")
    await session.delete(rf)
    await session.commit()


@router.get("/mobile-access")
async def mobile_access(request: Request) -> dict[str, Any]:
    """Return LAN URLs and a QR code SVG for opening/installing Rendarr on Android."""
    scheme = request.headers.get("x-forwarded-proto") or request.url.scheme or "http"
    forwarded_host = request.headers.get("x-forwarded-host")
    raw_host = (forwarded_host or request.url.hostname or "").split(",")[0].strip()
    req_host = raw_host.split(":")[0] if ":" in raw_host and not raw_host.startswith("[") else raw_host
    port = request.url.port or settings.port
    return get_mobile_access_info(
        port=port,
        scheme=scheme,
        request_host=req_host or None,
        bind_host=settings.host,
    )
