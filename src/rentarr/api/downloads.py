"""API routes for Download Clients (qBittorrent / Transmission) and Queue."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from rentarr.api.deps import get_db, get_scheduler
from rentarr.models import DownloadClient, DownloadQueueItem
from rentarr.schemas import DownloadClientIn, DownloadClientOut, DownloadQueueOut
from rentarr.services.download_client import get_download_client
from rentarr.services.scheduler import AutomationScheduler

router = APIRouter(tags=["downloads"])


@router.get("/download-clients", response_model=list[DownloadClientOut])
async def list_download_clients(session: AsyncSession = Depends(get_db)) -> list[DownloadClient]:
    stmt = select(DownloadClient).order_by(DownloadClient.priority.asc(), DownloadClient.name.asc())
    return list((await session.execute(stmt)).scalars().all())


@router.post("/download-clients", response_model=DownloadClientOut, status_code=status.HTTP_201_CREATED)
async def create_download_client(
    payload: DownloadClientIn, session: AsyncSession = Depends(get_db)
) -> DownloadClient:
    dup = (
        await session.execute(select(DownloadClient).where(DownloadClient.name == payload.name))
    ).scalar_one_or_none()
    if dup:
        raise HTTPException(status_code=409, detail="Download client with this name already exists")
    cfg = DownloadClient(**payload.model_dump())
    session.add(cfg)
    await session.commit()
    await session.refresh(cfg)
    return cfg


@router.delete("/download-clients/{client_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_download_client(client_id: int, session: AsyncSession = Depends(get_db)) -> None:
    cfg = await session.get(DownloadClient, client_id)
    if not cfg:
        raise HTTPException(status_code=404, detail="Download client not found")
    await session.delete(cfg)
    await session.commit()


@router.post("/download-clients/{client_id}/test")
async def test_download_client(client_id: int, session: AsyncSession = Depends(get_db)) -> dict[str, Any]:
    cfg = await session.get(DownloadClient, client_id)
    if not cfg:
        raise HTTPException(status_code=404, detail="Download client not found")
    try:
        return await get_download_client(cfg).test_connection()
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"Connection failed: {exc}") from exc


@router.get("/queue", response_model=list[DownloadQueueOut])
async def list_queue(session: AsyncSession = Depends(get_db)) -> list[DownloadQueueItem]:
    stmt = select(DownloadQueueItem).order_by(DownloadQueueItem.created_at.desc())
    return list((await session.execute(stmt)).scalars().all())


@router.post("/queue/sync")
async def sync_queue(scheduler: AutomationScheduler = Depends(get_scheduler)) -> dict[str, Any]:
    return await scheduler.run_download_sync()


@router.delete("/queue/{item_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_queue_item(
    item_id: int,
    remove_from_client: bool = Query(default=False),
    delete_files: bool = Query(default=False),
    session: AsyncSession = Depends(get_db),
) -> None:
    item = await session.get(DownloadQueueItem, item_id)
    if not item:
        raise HTTPException(status_code=404, detail="Queue item not found")
    if item.download_client_id and item.external_id:
        cfg = await session.get(DownloadClient, item.download_client_id)
        if cfg and (remove_from_client or cfg.client_type == "builtin"):
            try:
                await get_download_client(cfg).remove_torrent(item.external_id, delete_files=delete_files)
            except Exception:
                pass
    await session.delete(item)
    await session.commit()
