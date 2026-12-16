"""API routes for Tdarr-style media transcoding."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from rendarr.api.deps import get_db
from rendarr.models import TranscodeJob
from rendarr.schemas import (
    TranscodeConfigIn,
    TranscodeConfigOut,
    TranscodeJobCreateIn,
    TranscodeJobOut,
    TranscodeScanIn,
)
from rendarr.services.transcoder import (
    audit_transcode_library,
    clear_finished_jobs,
    detect_ffmpeg,
    get_ffmpeg_installer,
    get_transcode_config,
    get_transcode_manager,
    get_transcode_status_summary,
    queue_transcode_item,
    save_transcode_config,
    scan_and_queue_transcodes,
)

router = APIRouter(prefix="/transcode", tags=["transcode"])


@router.get("/status")
async def transcode_status(session: AsyncSession = Depends(get_db)) -> dict[str, Any]:
    return await get_transcode_status_summary(session)


@router.post("/ffmpeg/install")
async def install_ffmpeg_binary(
    request: Request,
    force: bool = False,
) -> dict[str, Any]:
    snap = get_ffmpeg_installer().start(request.app.state.db, force=force)
    return {"ok": True, **snap}


@router.get("/ffmpeg/install")
async def ffmpeg_install_status(session: AsyncSession = Depends(get_db)) -> dict[str, Any]:
    config = await get_transcode_config(session)
    binaries = detect_ffmpeg(str(config.get("ffmpeg_path") or ""))
    snap = get_ffmpeg_installer().snapshot()
    return {
        **snap,
        "ffmpeg_available": binaries.ffmpeg_path is not None,
        "detected_ffmpeg_path": binaries.ffmpeg_path,
        "detected_ffprobe_path": binaries.ffprobe_path,
    }


@router.get("/config", response_model=TranscodeConfigOut)
async def transcode_config_get(session: AsyncSession = Depends(get_db)) -> dict[str, Any]:
    return await get_transcode_config(session)


@router.put("/config", response_model=TranscodeConfigOut)
async def transcode_config_put(
    payload: TranscodeConfigIn, session: AsyncSession = Depends(get_db)
) -> dict[str, Any]:
    return await save_transcode_config(session, payload.model_dump(exclude_unset=True))


@router.get("/library")
async def transcode_library(session: AsyncSession = Depends(get_db)) -> list[dict[str, Any]]:
    return await audit_transcode_library(session)


@router.get("/jobs", response_model=list[TranscodeJobOut])
async def list_transcode_jobs(session: AsyncSession = Depends(get_db)) -> list[TranscodeJob]:
    stmt = select(TranscodeJob).order_by(TranscodeJob.created_at.desc(), TranscodeJob.id.desc())
    return list((await session.execute(stmt)).scalars().all())


@router.post("/scan")
async def scan_transcode_library(
    payload: TranscodeScanIn | None = None,
    session: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    body = payload or TranscodeScanIn()
    return await scan_and_queue_transcodes(
        session,
        queue_missing=body.queue_missing,
        preset_id=body.preset,
    )


@router.post("/jobs", response_model=TranscodeJobOut, status_code=status.HTTP_201_CREATED)
async def create_transcode_job(
    payload: TranscodeJobCreateIn, session: AsyncSession = Depends(get_db)
) -> TranscodeJob:
    try:
        return await queue_transcode_item(
            session,
            media_type=payload.media_type,
            media_id=payload.media_id,
            preset_id=payload.preset,
        )
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post("/worker/start")
async def start_transcode_worker(request: Request) -> dict[str, Any]:
    mgr = get_transcode_manager()
    mgr.start(request.app.state.db)
    return {"ok": True, "running": mgr.is_running}


@router.post("/worker/pause")
async def pause_transcode_worker() -> dict[str, Any]:
    mgr = get_transcode_manager()
    mgr.pause()
    return {"ok": True, "paused": mgr.is_paused}


@router.post("/jobs/{job_id}/cancel", response_model=TranscodeJobOut)
async def cancel_transcode_job(job_id: int, session: AsyncSession = Depends(get_db)) -> TranscodeJob:
    job = await session.get(TranscodeJob, job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Transcode job not found")
    if job.status == "running":
        await get_transcode_manager().cancel_job(job_id)
    elif job.status == "queued":
        job.status = "cancelled"
        job.message = "Cancelled by user"
        await session.commit()
    await session.refresh(job)
    return job


@router.post("/jobs/{job_id}/retry", response_model=TranscodeJobOut)
async def retry_transcode_job(job_id: int, session: AsyncSession = Depends(get_db)) -> TranscodeJob:
    job = await session.get(TranscodeJob, job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Transcode job not found")
    if job.status in {"failed", "cancelled", "skipped"}:
        job.status = "queued"
        job.progress = 0.0
        job.fps = 0.0
        job.eta_seconds = None
        job.started_at = None
        job.completed_at = None
        job.message = "Re-queued for transcode"
        await session.commit()
        await session.refresh(job)
    return job


@router.post("/jobs/clear")
async def clear_transcode_jobs(session: AsyncSession = Depends(get_db)) -> dict[str, int]:
    deleted = await clear_finished_jobs(session)
    return {"deleted": deleted}


@router.delete("/jobs/{job_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_transcode_job(job_id: int, session: AsyncSession = Depends(get_db)) -> None:
    job = await session.get(TranscodeJob, job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Transcode job not found")
    if job.status == "running":
        await get_transcode_manager().cancel_job(job_id)
    await session.delete(job)
    await session.commit()
