"""API routes for Unified Indexer Manager."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from rendarr.api.deps import get_db
from rendarr.models import DownloadQueueItem, Indexer, QualityProfile
from rendarr.schemas import DownloadQueueOut, GrabReleaseIn, IndexerIn, IndexerOut, ReleaseResult
from rendarr.services.indexer import IndexerService, rescore_releases
from rendarr.services.requests_service import grab_release_to_client

router = APIRouter(prefix="/indexers", tags=["indexers"])


@router.get("", response_model=list[IndexerOut])
async def list_indexers(session: AsyncSession = Depends(get_db)) -> list[Indexer]:
    stmt = select(Indexer).order_by(Indexer.priority.asc(), Indexer.name.asc())
    return list((await session.execute(stmt)).scalars().all())


@router.post("", response_model=IndexerOut, status_code=status.HTTP_201_CREATED)
async def create_indexer(payload: IndexerIn, session: AsyncSession = Depends(get_db)) -> Indexer:
    dup = (await session.execute(select(Indexer).where(Indexer.name == payload.name))).scalar_one_or_none()
    if dup:
        raise HTTPException(status_code=409, detail="Indexer with this name already exists")
    idx = Indexer(**payload.model_dump())
    session.add(idx)
    await session.commit()
    await session.refresh(idx)
    return idx


@router.put("/{indexer_id}", response_model=IndexerOut)
async def update_indexer(
    indexer_id: int, payload: IndexerIn, session: AsyncSession = Depends(get_db)
) -> Indexer:
    idx = await session.get(Indexer, indexer_id)
    if not idx:
        raise HTTPException(status_code=404, detail="Indexer not found")
    for field, value in payload.model_dump().items():
        setattr(idx, field, value)
    await session.commit()
    await session.refresh(idx)
    return idx


@router.delete("/{indexer_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_indexer(indexer_id: int, session: AsyncSession = Depends(get_db)) -> None:
    idx = await session.get(Indexer, indexer_id)
    if not idx:
        raise HTTPException(status_code=404, detail="Indexer not found")
    await session.delete(idx)
    await session.commit()


@router.post("/{indexer_id}/test")
async def test_indexer(indexer_id: int, session: AsyncSession = Depends(get_db)) -> dict[str, Any]:
    idx = await session.get(Indexer, indexer_id)
    if not idx:
        raise HTTPException(status_code=404, detail="Indexer not found")
    try:
        res = await IndexerService().test_indexer(idx)
        idx.last_error = None
        await session.commit()
        return res
    except Exception as exc:
        msg = str(exc) or type(exc).__name__
        idx.last_error = msg
        await session.commit()
        raise HTTPException(status_code=400, detail=f"Indexer test failed: {msg}") from exc


@router.get("/search", response_model=list[ReleaseResult])
async def unified_search(
    q: str = Query(..., min_length=1),
    media_type: str = Query(default="search"),
    season: int | None = Query(default=None),
    episode: int | None = Query(default=None),
    quality_profile_id: int | None = Query(default=None),
    session: AsyncSession = Depends(get_db),
) -> list[ReleaseResult]:
    indexers = list((await session.execute(select(Indexer))).scalars().all())
    profiles = list(
        (
            await session.execute(
                select(QualityProfile).order_by(QualityProfile.sort_order.asc(), QualityProfile.id.asc())
            )
        )
        .scalars()
        .all()
    )
    qp = (
        await session.get(QualityProfile, quality_profile_id)
        if quality_profile_id
        else (profiles[0] if profiles else None)
    )
    search_type = (
        "movie"
        if media_type == "movie"
        else ("tvsearch" if media_type in {"tv", "series"} else "search")
    )
    results = await IndexerService().search_all(
        indexers,
        query=q,
        search_type=search_type,
        season=season,
        episode=episode,
        quality_profile=qp,
    )
    if quality_profile_id is None and results and not any(r.accepted for r in results):
        min_seeders_map = {idx.id: idx.min_seeders for idx in indexers}
        for fallback_qp in profiles[1:]:
            rescored = rescore_releases(results, fallback_qp, min_seeders_by_indexer=min_seeders_map)
            if any(r.accepted for r in rescored):
                results = rescored
                break
    await session.commit()
    return results


@router.post("/grab", response_model=DownloadQueueOut, status_code=status.HTTP_201_CREATED)
async def grab_release(payload: GrabReleaseIn, session: AsyncSession = Depends(get_db)) -> DownloadQueueItem:
    return await grab_release_to_client(
        session,
        title=payload.title,
        download_url=payload.download_url,
        media_type=payload.media_type,
        movie_id=payload.movie_id,
        episode_id=payload.episode_id,
        indexer_id=payload.indexer_id,
        info_hash=payload.info_hash,
        size_bytes=payload.size_bytes,
    )
