"""API routes for Subtitles Automation."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import httpx
from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.ext.asyncio import AsyncSession

from rendarr.api.deps import get_db
from rendarr.models import Episode, Movie, Series
from rendarr.schemas import SubtitleDownloadIn, SubtitleSearchResult
from rendarr.services.importer import find_largest_video
from rendarr.services.settings_store import get_effective_settings
from rendarr.services.subtitles import SubtitleService, list_missing_subtitles, record_downloaded_subtitle

router = APIRouter(prefix="/subtitles", tags=["subtitles"])


@router.get("/missing")
async def get_missing_subtitles(session: AsyncSession = Depends(get_db)) -> list[dict[str, Any]]:
    return await list_missing_subtitles(session)


@router.get("/search", response_model=list[SubtitleSearchResult])
async def search_subtitles(
    media_type: str = Query(...),
    media_id: int = Query(...),
    language: str = Query(default="en"),
    session: AsyncSession = Depends(get_db),
) -> list[SubtitleSearchResult]:
    effective = await get_effective_settings(session)
    api_key = str(effective["opensubtitles_api_key"])
    svc = SubtitleService(
        api_key=api_key,
        subdl_api_key=str(effective["subdl_api_key"]),
    )
    if media_type == "movie":
        movie = await session.get(Movie, media_id)
        if not movie:
            raise HTTPException(status_code=404, detail="Movie not found")
        video_name = Path(movie.file_path).name if movie.file_path else None
        return await svc.search(
            query=movie.title,
            languages=[language],
            imdb_id=movie.imdb_id,
            tmdb_id=movie.tmdb_id,
            video_name=video_name,
            video_path=Path(movie.file_path) if movie.file_path else None,
        )

    ep = await session.get(Episode, media_id)
    if not ep:
        raise HTTPException(status_code=404, detail="Episode not found")
    series = await session.get(Series, ep.series_id)
    if not series:
        raise HTTPException(status_code=404, detail="Series not found")
    video_name = Path(ep.file_path).name if ep.file_path else None
    return await svc.search(
        query=series.title,
        languages=[language],
        imdb_id=series.imdb_id,
        tmdb_id=series.tmdb_id,
        season_number=ep.season_number,
        episode_number=ep.episode_number,
        video_name=video_name,
        video_path=Path(ep.file_path) if ep.file_path else None,
    )


@router.post("/download")
async def download_subtitle(
    payload: SubtitleDownloadIn, session: AsyncSession = Depends(get_db)
) -> dict[str, Any]:
    effective = await get_effective_settings(session)
    api_key = str(effective["opensubtitles_api_key"])
    subdl_api_key = str(effective["subdl_api_key"])

    if payload.media_type == "movie":
        entity = await session.get(Movie, payload.media_id)
        query = entity.title if entity else ""
        imdb_id = entity.imdb_id if entity else None
        tmdb_id = entity.tmdb_id if entity else None
        season_num = None
        ep_num = None
    else:
        entity = await session.get(Episode, payload.media_id)
        series = await session.get(Series, entity.series_id) if entity else None
        query = series.title if series else ""
        imdb_id = series.imdb_id if series else None
        tmdb_id = series.tmdb_id if series else None
        season_num = entity.season_number if entity else None
        ep_num = entity.episode_number if entity else None

    if not entity or not entity.file_path:
        raise HTTPException(status_code=400, detail="Media item has no imported video file on disk")

    raw_path = Path(entity.file_path)
    video_path = find_largest_video(raw_path) or raw_path
    svc = SubtitleService(api_key=api_key, subdl_api_key=subdl_api_key)
    saved: Path | None = None
    last_err: Exception | None = None
    if not payload.file_id:
        matches = await svc.search(
            query=query,
            languages=[payload.language],
            imdb_id=imdb_id,
            tmdb_id=tmdb_id,
            season_number=season_num,
            episode_number=ep_num,
            video_name=video_path.name,
            video_path=video_path,
        )
        if not matches:
            raise HTTPException(status_code=404, detail="No matching subtitles found")
        for match in matches[:5]:
            try:
                saved = await svc.download_to_sidecar(
                    file_id=match.file_id,
                    video_path=video_path,
                    language=payload.language,
                    referer=match.referer,
                )
                break
            except (httpx.HTTPError, ValueError, OSError) as exc:
                last_err = exc
    else:
        try:
            saved = await svc.download_to_sidecar(
                file_id=payload.file_id,
                video_path=video_path,
                language=payload.language,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except (httpx.HTTPError, OSError) as exc:
            raise HTTPException(status_code=502, detail=f"Subtitle download failed: {exc}") from exc

    if saved is None:
        raise HTTPException(
            status_code=502,
            detail=f"Subtitle download failed across providers: {last_err}",
        )
    await record_downloaded_subtitle(
        session,
        media_type=payload.media_type,
        media_id=payload.media_id,
        language=payload.language,
        subtitle_path=saved,
        video_path=video_path,
    )
    return {"ok": True, "path": str(saved), "language": payload.language}
