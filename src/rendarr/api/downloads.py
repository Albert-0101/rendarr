"""API routes for Download Clients (qBittorrent / Transmission) and Queue."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from rendarr.api.deps import get_db, get_scheduler
from rendarr.models import DownloadClient, DownloadQueueItem
from rendarr.schemas import DownloadClientIn, DownloadClientOut, DownloadQueueOut
from rendarr.services.download_client import get_download_client
from rendarr.services.scheduler import AutomationScheduler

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


@router.put("/download-clients/{client_id}", response_model=DownloadClientOut)
async def update_download_client(
    client_id: int, payload: DownloadClientIn, session: AsyncSession = Depends(get_db)
) -> DownloadClient:
    cfg = await session.get(DownloadClient, client_id)
    if not cfg:
        raise HTTPException(status_code=404, detail="Download client not found")
    dup = (
        await session.execute(
            select(DownloadClient).where(
                DownloadClient.name == payload.name,
                DownloadClient.id != client_id,
            )
        )
    ).scalar_one_or_none()
    if dup:
        raise HTTPException(status_code=409, detail="Download client with this name already exists")
    for field, value in payload.model_dump().items():
        if field == "password" and not value:
            continue
        setattr(cfg, field, value)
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


@router.get("/queue/{item_id}")
async def get_queue_item_detail(
    item_id: int, session: AsyncSession = Depends(get_db)
) -> dict[str, Any]:
    item = await session.get(DownloadQueueItem, item_id)
    if not item:
        raise HTTPException(status_code=404, detail="Queue item not found")

    detail: dict[str, Any] = DownloadQueueOut.model_validate(item).model_dump(mode="json")
    detail.update(
        {
            "client_name": None,
            "category": None,
            "seeders": None,
            "leechers": None,
            "availability": 100.0 if item.status in {"completed", "imported"} else None,
            "downloaded_bytes": (
                int(item.size_bytes * (item.progress / 100.0))
                if item.size_bytes and item.progress is not None
                else None
            ),
            "pieces_completed": None,
            "pieces_total": None,
        }
    )

    if item.download_client_id:
        cfg = await session.get(DownloadClient, item.download_client_id)
        if cfg:
            detail["client_name"] = cfg.name
            try:
                torrents = await get_download_client(cfg).list_torrents()
                match = next(
                    (
                        t
                        for t in torrents
                        if (item.external_id and t.external_id.lower() == item.external_id.lower())
                        or t.title.lower() == item.title.lower()
                    ),
                    None,
                )
                if match is not None:
                    detail["status"] = match.status
                    detail["progress"] = match.progress
                    detail["size_bytes"] = match.size_bytes or item.size_bytes
                    detail["eta_seconds"] = match.eta_seconds
                    detail["download_speed"] = match.download_speed
                    detail["save_path"] = match.save_path or item.save_path
                    detail["category"] = match.category or None
                    detail["seeders"] = match.seeders
                    detail["leechers"] = match.leechers
                    detail["availability"] = match.availability
                    if match.downloaded_bytes is not None:
                        detail["downloaded_bytes"] = match.downloaded_bytes
                    detail["pieces_completed"] = match.pieces_completed
                    detail["pieces_total"] = match.pieces_total
                    if match.error_message is not None:
                        detail["error_message"] = match.error_message
            except Exception:
                pass
    return detail


@router.post("/queue/sync")
async def sync_queue(scheduler: AutomationScheduler = Depends(get_scheduler)) -> dict[str, Any]:
    return await scheduler.run_download_sync()


async def _remove_item_from_client(
    session: AsyncSession,
    item: DownloadQueueItem,
    *,
    remove_from_client: bool,
    delete_files: bool,
) -> None:
    if item.download_client_id and item.external_id:
        cfg = await session.get(DownloadClient, item.download_client_id)
        if cfg and (remove_from_client or cfg.client_type == "builtin"):
            try:
                await get_download_client(cfg).remove_torrent(item.external_id, delete_files=delete_files)
            except Exception:
                pass


@router.delete("/queue")
async def clear_queue(
    remove_from_client: bool = Query(default=True),
    delete_files: bool = Query(default=False),
    session: AsyncSession = Depends(get_db),
) -> dict[str, int]:
    """Cancel and remove all items from the download queue."""
    items = list((await session.execute(select(DownloadQueueItem))).scalars().all())
    for item in items:
        await _remove_item_from_client(
            session,
            item,
            remove_from_client=remove_from_client,
            delete_files=delete_files,
        )
        await session.delete(item)
    await session.commit()
    return {"deleted": len(items)}


async def _set_queue_item_paused(
    item_id: int, paused: bool, session: AsyncSession
) -> DownloadQueueItem:
    item = await session.get(DownloadQueueItem, item_id)
    if not item:
        raise HTTPException(status_code=404, detail="Queue item not found")
    if item.download_client_id and item.external_id:
        cfg = await session.get(DownloadClient, item.download_client_id)
        if cfg:
            client = get_download_client(cfg)
            try:
                if paused:
                    await client.pause_torrent(item.external_id)
                else:
                    await client.resume_torrent(item.external_id)
            except Exception as exc:
                action = "pause" if paused else "resume"
                raise HTTPException(status_code=502, detail=f"Failed to {action} torrent: {exc}") from exc
    if paused:
        item.status = "paused"
        item.download_speed = 0
        item.eta_seconds = None
    else:
        item.status = "queued"
        item.error_message = None
    await session.commit()
    await session.refresh(item)
    return item


@router.post("/queue/{item_id}/pause", response_model=DownloadQueueOut)
async def pause_queue_item(
    item_id: int, session: AsyncSession = Depends(get_db)
) -> DownloadQueueItem:
    """Pause an active or queued download."""
    return await _set_queue_item_paused(item_id, True, session)


@router.post("/queue/{item_id}/resume", response_model=DownloadQueueOut)
async def resume_queue_item(
    item_id: int, session: AsyncSession = Depends(get_db)
) -> DownloadQueueItem:
    """Resume a paused download."""
    return await _set_queue_item_paused(item_id, False, session)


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
    await _remove_item_from_client(
        session,
        item,
        remove_from_client=remove_from_client,
        delete_files=delete_files,
    )
    await session.delete(item)
    await session.commit()
