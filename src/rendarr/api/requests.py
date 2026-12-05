"""API routes for Media Requests."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from rendarr.api.deps import get_db
from rendarr.models import HistoryEvent, MediaRequest
from rendarr.schemas import MediaRequestAction, MediaRequestCreate, MediaRequestOut
from rendarr.services.requests_service import approve_request
from rendarr.services.settings_store import get_effective_settings

router = APIRouter(prefix="/requests", tags=["requests"])


@router.get("", response_model=list[MediaRequestOut])
async def list_requests(session: AsyncSession = Depends(get_db)) -> list[MediaRequest]:
    stmt = select(MediaRequest).order_by(MediaRequest.created_at.desc())
    return list((await session.execute(stmt)).scalars().all())


@router.post("", response_model=MediaRequestOut, status_code=status.HTTP_201_CREATED)
async def create_request(
    payload: MediaRequestCreate, session: AsyncSession = Depends(get_db)
) -> MediaRequest:
    req = MediaRequest(
        media_type=payload.media_type,
        tmdb_id=payload.tmdb_id,
        imdb_id=payload.imdb_id,
        title=payload.title,
        year=payload.year,
        overview=payload.overview,
        poster_url=payload.poster_url,
        requested_by=payload.requested_by,
        seasons=payload.seasons,
        episodes=[ep.model_dump() for ep in payload.episodes] if payload.episodes else None,
        notes=payload.notes,
        status="pending",
    )
    session.add(req)
    await session.flush()
    session.add(
        HistoryEvent(
            event_type="request_created",
            media_type=payload.media_type,
            title=payload.title,
            details={"request_id": req.id, "requested_by": payload.requested_by},
        )
    )
    await session.commit()
    await session.refresh(req)

    effective = await get_effective_settings(session)
    if effective.get("auto_approve_requests"):
        req = await approve_request(session, req)
    return req


@router.post("/{request_id}/action", response_model=MediaRequestOut)
async def act_on_request(
    request_id: int,
    payload: MediaRequestAction,
    session: AsyncSession = Depends(get_db),
) -> MediaRequest:
    req = await session.get(MediaRequest, request_id)
    if not req:
        raise HTTPException(status_code=404, detail="Request not found")

    if payload.action == "approve":
        return await approve_request(session, req, notes=payload.notes)

    req.status = "declined"
    if payload.notes is not None:
        req.notes = payload.notes
    await session.commit()
    await session.refresh(req)
    return req


@router.delete("/{request_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_request(request_id: int, session: AsyncSession = Depends(get_db)) -> None:
    req = await session.get(MediaRequest, request_id)
    if not req:
        raise HTTPException(status_code=404, detail="Request not found")
    await session.delete(req)
    await session.commit()
