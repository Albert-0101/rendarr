"""API routes for Movies, Series/Episodes, Calendar, and Discovery."""

from __future__ import annotations

import mimetypes
from datetime import date, timedelta
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from fastapi.responses import Response, StreamingResponse
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from rendarr.api.deps import get_db
from rendarr.models import (
    DownloadQueueItem,
    Episode,
    HistoryEvent,
    Movie,
    QualityProfile,
    RootFolder,
    Series,
    SubtitleProfile,
)
from rendarr.schemas import (
    EpisodeOut,
    MovieCreate,
    MovieOut,
    MovieUpdate,
    SeriesCreate,
    SeriesDetailOut,
    SeriesOut,
    SeriesUpdate,
    SubtitleAutoIn,
    SubtitleSyncIn,
    SubtitleTrackOut,
)
from rendarr.services.importer import (
    _lookup_media_metadata,
    find_largest_video,
    find_sidecar_subtitle_files,
    match_existing_movie_file_on_disk,
    match_existing_series_files_on_disk,
    shift_subtitle_file,
    subtitle_file_to_vtt,
)
from rendarr.services.metadata import MetadataService
from rendarr.services.requests_service import (
    auto_search_and_grab_movie,
    auto_search_and_grab_series,
    auto_search_episode_with_guard,
    auto_search_movie_with_guard,
    search_all_missing,
)
from rendarr.services.settings_store import get_effective_settings
from rendarr.services.subtitles import ensure_subtitles_for_media

router = APIRouter(tags=["library"])


async def _ensure_defaults(
    session: AsyncSession,
    media_type: str,
    qp_id: int | None,
    sp_id: int | None,
    rf_id: int | None,
) -> tuple[int | None, int | None, int | None]:
    if qp_id is None:
        qp_id = (
            await session.execute(
                select(QualityProfile.id)
                .order_by(QualityProfile.sort_order.asc(), QualityProfile.id.asc())
                .limit(1)
            )
        ).scalar_one_or_none()
    if sp_id is None:
        sp_id = (await session.execute(select(SubtitleProfile.id).limit(1))).scalar_one_or_none()
    if rf_id is None:
        rf_id = (
            await session.execute(
                select(RootFolder.id)
                .where(RootFolder.media_type == media_type)
                .order_by(RootFolder.is_default.desc(), RootFolder.id.asc())
                .limit(1)
            )
        ).scalar_one_or_none()
    return qp_id, sp_id, rf_id


def _resolve_video_from_path(raw_path: str | None) -> Path | None:
    if not raw_path:
        return None
    p = Path(raw_path)
    if not p.exists():
        return None
    return find_largest_video(p)


def _movie_playability(
    movie: Movie, queue_rows: list[DownloadQueueItem]
) -> tuple[Path | None, bool, Path | None]:
    if movie.has_file and movie.file_path:
        p = _resolve_video_from_path(movie.file_path)
        if p:
            return p, False, p.parent
    for q in queue_rows:
        p = _resolve_video_from_path(q.save_path)
        if p and q.save_path:
            sp = Path(q.save_path)
            return p, True, (sp if sp.is_dir() else p.parent)
    return None, False, None


def _episode_playability(
    ep: Episode, queue_rows: list[DownloadQueueItem]
) -> tuple[Path | None, bool, Path | None]:
    if ep.has_file and ep.file_path:
        p = _resolve_video_from_path(ep.file_path)
        if p:
            return p, False, p.parent
    for q in queue_rows:
        p = _resolve_video_from_path(q.save_path)
        if p and q.save_path:
            sp = Path(q.save_path)
            return p, True, (sp if sp.is_dir() else p.parent)
    return None, False, None


def _build_subtitle_tracks(
    video_path: Path | None, url_prefix: str, *, search_root: Path | None = None
) -> list[SubtitleTrackOut]:
    if not video_path:
        return []
    return [
        SubtitleTrackOut(
            id=t["id"],
            language=t["language"],
            label=t["label"],
            format=t["format"],
            url=f"{url_prefix}/{t['id']}",
        )
        for t in find_sidecar_subtitle_files(video_path, search_root=search_root)
    ]


def _movie_to_out(movie: Movie, queue_rows: list[DownloadQueueItem]) -> MovieOut:
    dto = MovieOut.model_validate(movie)
    video, is_live, search_root = _movie_playability(movie, queue_rows)
    if video:
        dto.playable = True
        dto.is_live_download = is_live
        dto.stream_url = f"/api/movies/{movie.id}/stream"
        dto.subtitle_tracks = _build_subtitle_tracks(
            video, f"/api/movies/{movie.id}/subtitles", search_root=search_root
        )
    return dto


def _episode_to_out(ep: Episode, queue_rows: list[DownloadQueueItem]) -> EpisodeOut:
    dto = EpisodeOut.model_validate(ep)
    video, is_live, search_root = _episode_playability(ep, queue_rows)
    if video:
        dto.playable = True
        dto.is_live_download = is_live
        dto.stream_url = f"/api/episodes/{ep.id}/stream"
        dto.subtitle_tracks = _build_subtitle_tracks(
            video, f"/api/episodes/{ep.id}/subtitles", search_root=search_root
        )
    return dto


# --- Movies ---


@router.get("/movies", response_model=list[MovieOut])
async def list_movies(session: AsyncSession = Depends(get_db)) -> list[MovieOut]:
    movies = list((await session.execute(select(Movie).order_by(Movie.title.asc()))).scalars().all())
    q_rows = (
        await session.execute(
            select(DownloadQueueItem)
            .where(DownloadQueueItem.movie_id.is_not(None))
            .order_by(DownloadQueueItem.created_at.desc())
        )
    ).scalars().all()
    by_movie: dict[int, list[DownloadQueueItem]] = {}
    for q in q_rows:
        if q.movie_id is not None:
            by_movie.setdefault(q.movie_id, []).append(q)
    return [_movie_to_out(m, by_movie.get(m.id, [])) for m in movies]


@router.post("/movies", response_model=MovieOut, status_code=status.HTTP_201_CREATED)
async def create_movie(payload: MovieCreate, session: AsyncSession = Depends(get_db)) -> MovieOut:
    if payload.tmdb_id is not None:
        dup = (
            await session.execute(select(Movie).where(Movie.tmdb_id == payload.tmdb_id))
        ).scalar_one_or_none()
        if dup:
            raise HTTPException(status_code=409, detail="Movie already exists in library")

    qp_id, sp_id, rf_id = await _ensure_defaults(
        session,
        "movie",
        payload.quality_profile_id,
        payload.subtitle_profile_id,
        payload.root_folder_id,
    )
    effective = await get_effective_settings(session)
    details = None
    if not payload.poster_url or not payload.overview:
        meta = MetadataService.from_settings(effective)
        meta.timeout = min(meta.timeout, 4.0)
        if payload.imdb_id or payload.tmdb_id:
            details = await meta.get_movie_details(
                tmdb_id=payload.tmdb_id,
                imdb_id=payload.imdb_id,
                title=payload.title,
            )
        elif payload.title:
            details = await _lookup_media_metadata(meta, "movie", payload.title, payload.year)
    movie = Movie(
        tmdb_id=payload.tmdb_id,
        imdb_id=payload.imdb_id or (details.imdb_id if details else None),
        title=payload.title or (details.title if details else "Untitled"),
        original_title=payload.original_title,
        year=payload.year or (details.year if details else None),
        overview=payload.overview or (details.overview if details else ""),
        status=payload.status,
        runtime_minutes=payload.runtime_minutes or (details.runtime_minutes if details else None),
        genres=payload.genres or (details.genres if details else []),
        poster_url=payload.poster_url or (details.poster_url if details else None),
        backdrop_url=payload.backdrop_url or (details.backdrop_url if details else None),
        released_date=payload.released_date or (details.released_date if details else None),
        monitored=payload.monitored,
        quality_profile_id=qp_id,
        subtitle_profile_id=sp_id,
        root_folder_id=rf_id,
    )
    session.add(movie)
    await session.flush()
    session.add(
        HistoryEvent(
            event_type="library_added",
            media_type="movie",
            title=movie.title,
            details={"movie_id": movie.id, "year": movie.year},
        )
    )
    await session.commit()
    await session.refresh(movie)
    await match_existing_movie_file_on_disk(session, movie)

    should_search = (
        payload.search_on_add
        if payload.search_on_add is not None
        else bool(effective.get("auto_search_on_add", False))
    )
    if should_search and not movie.has_file:
        await auto_search_and_grab_movie(session, movie)
    return _movie_to_out(movie, [])


@router.get("/movies/{movie_id}", response_model=MovieOut)
async def get_movie(movie_id: int, session: AsyncSession = Depends(get_db)) -> MovieOut:
    movie = await session.get(Movie, movie_id)
    if not movie:
        raise HTTPException(status_code=404, detail="Movie not found")
    q_rows = (
        await session.execute(
            select(DownloadQueueItem)
            .where(DownloadQueueItem.movie_id == movie.id)
            .order_by(DownloadQueueItem.created_at.desc())
        )
    ).scalars().all()
    return _movie_to_out(movie, list(q_rows))


@router.patch("/movies/{movie_id}", response_model=MovieOut)
async def update_movie(
    movie_id: int, payload: MovieUpdate, session: AsyncSession = Depends(get_db)
) -> Movie:
    movie = await session.get(Movie, movie_id)
    if not movie:
        raise HTTPException(status_code=404, detail="Movie not found")
    for field, value in payload.model_dump(exclude_unset=True).items():
        setattr(movie, field, value)
    await session.commit()
    await session.refresh(movie)
    return movie


@router.delete("/movies/{movie_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_movie(movie_id: int, session: AsyncSession = Depends(get_db)) -> None:
    movie = await session.get(Movie, movie_id)
    if not movie:
        raise HTTPException(status_code=404, detail="Movie not found")
    title = movie.title
    await session.delete(movie)
    session.add(HistoryEvent(event_type="deleted", media_type="movie", title=title))
    await session.commit()


@router.post("/movies/{movie_id}/search")
async def search_movie_releases(
    movie_id: int,
    check_size: bool = Query(default=False),
    session: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    movie = await session.get(Movie, movie_id)
    if not movie:
        raise HTTPException(status_code=404, detail="Movie not found")
    res = await auto_search_movie_with_guard(session, movie, check_size=check_size)
    return {"movie_id": movie.id, **res}


@router.post("/library/search-missing")
async def search_all_missing_media(session: AsyncSession = Depends(get_db)) -> dict[str, int]:
    return await search_all_missing(session)


# --- TV Series & Episodes ---


@router.get("/series", response_model=list[SeriesOut])
async def list_series(session: AsyncSession = Depends(get_db)) -> list[SeriesOut]:
    rows = (
        await session.execute(
            select(Series).options(selectinload(Series.episodes)).order_by(Series.title.asc())
        )
    ).scalars().all()
    q_rows = (
        await session.execute(
            select(DownloadQueueItem)
            .where(DownloadQueueItem.episode_id.is_not(None))
            .order_by(DownloadQueueItem.created_at.desc())
        )
    ).scalars().all()
    by_ep: dict[int, list[DownloadQueueItem]] = {}
    for q in q_rows:
        if q.episode_id is not None:
            by_ep.setdefault(q.episode_id, []).append(q)

    out: list[SeriesOut] = []
    for s in rows:
        dto = SeriesOut.model_validate(s)
        dto.episode_count = len(s.episodes)
        dto.episode_file_count = sum(1 for e in s.episodes if e.has_file)
        playable_count = 0
        live_count = 0
        for ep in s.episodes:
            video, is_live, _ = _episode_playability(ep, by_ep.get(ep.id, []))
            if video:
                playable_count += 1
                if is_live:
                    live_count += 1
        dto.playable_count = playable_count
        dto.live_download_count = live_count
        out.append(dto)
    return out


@router.post("/series", response_model=SeriesDetailOut, status_code=status.HTTP_201_CREATED)
async def create_series(payload: SeriesCreate, session: AsyncSession = Depends(get_db)) -> SeriesDetailOut:
    if payload.tmdb_id is not None:
        dup = (
            await session.execute(select(Series).where(Series.tmdb_id == payload.tmdb_id))
        ).scalar_one_or_none()
        if dup:
            raise HTTPException(status_code=409, detail="Series already exists in library")

    qp_id, sp_id, rf_id = await _ensure_defaults(
        session,
        "series",
        payload.quality_profile_id,
        payload.subtitle_profile_id,
        payload.root_folder_id,
    )
    series = Series(
        tmdb_id=payload.tmdb_id,
        tvdb_id=payload.tvdb_id,
        imdb_id=payload.imdb_id,
        title=payload.title,
        year=payload.year,
        overview=payload.overview,
        status=payload.status,
        network=payload.network,
        genres=payload.genres,
        poster_url=payload.poster_url,
        backdrop_url=payload.backdrop_url,
        monitored=payload.monitored,
        season_folder=payload.season_folder,
        quality_profile_id=qp_id,
        subtitle_profile_id=sp_id,
        root_folder_id=rf_id,
    )
    session.add(series)
    await session.flush()

    effective = await get_effective_settings(session)
    episodes_seed = list(payload.episodes)
    needs_series_meta = payload.tmdb_id or payload.imdb_id or (payload.title and not payload.poster_url)
    if not episodes_seed and needs_series_meta:
        meta = MetadataService.from_settings(effective)
        meta.timeout = min(meta.timeout, 4.0)
        if payload.tmdb_id or payload.imdb_id:
            details = await meta.get_series_details(
                tmdb_id=payload.tmdb_id,
                imdb_id=payload.imdb_id,
                title=payload.title,
            )
        else:
            details = await _lookup_media_metadata(meta, "series", payload.title, payload.year)
        if details:
            if not series.imdb_id and details.imdb_id:
                series.imdb_id = details.imdb_id
            if not series.poster_url and details.poster_url:
                series.poster_url = details.poster_url
            if not series.backdrop_url and details.backdrop_url:
                series.backdrop_url = details.backdrop_url
            if not series.overview and details.overview:
                series.overview = details.overview
            if not series.genres and details.genres:
                series.genres = details.genres
            if not series.year and details.year:
                series.year = details.year
            for ep in details.episodes:
                session.add(
                    Episode(
                        series_id=series.id,
                        season_number=ep["season_number"],
                        episode_number=ep["episode_number"],
                        title=ep["title"],
                        overview=ep["overview"],
                        air_date=ep["air_date"],
                        monitored=ep["monitored"],
                    )
                )
    else:
        for ep in episodes_seed:
            session.add(
                Episode(
                    series_id=series.id,
                    season_number=ep.season_number,
                    episode_number=ep.episode_number,
                    title=ep.title,
                    overview=ep.overview,
                    air_date=ep.air_date,
                    monitored=ep.monitored,
                )
            )

    session.add(
        HistoryEvent(
            event_type="library_added",
            media_type="series",
            title=series.title,
            details={"series_id": series.id, "year": series.year},
        )
    )
    await session.commit()

    loaded = (
        await session.execute(
            select(Series).where(Series.id == series.id).options(selectinload(Series.episodes))
        )
    ).scalar_one()
    await match_existing_series_files_on_disk(session, loaded)
    loaded = (
        await session.execute(
            select(Series).where(Series.id == series.id).options(selectinload(Series.episodes))
        )
    ).scalar_one()
    should_search = (
        payload.search_on_add
        if payload.search_on_add is not None
        else bool(effective.get("auto_search_on_add", False))
    )
    if should_search and not any(e.has_file for e in loaded.episodes):
        await auto_search_and_grab_series(session, loaded, list(loaded.episodes))
    dto = SeriesDetailOut.model_validate(loaded)
    dto.episode_count = len(loaded.episodes)
    dto.episode_file_count = sum(1 for e in loaded.episodes if e.has_file)
    return dto


@router.get("/series/{series_id}", response_model=SeriesDetailOut)
async def get_series(series_id: int, session: AsyncSession = Depends(get_db)) -> SeriesDetailOut:
    loaded = (
        await session.execute(
            select(Series).where(Series.id == series_id).options(selectinload(Series.episodes))
        )
    ).scalar_one_or_none()
    if not loaded:
        raise HTTPException(status_code=404, detail="Series not found")
    ep_ids = [e.id for e in loaded.episodes]
    by_ep: dict[int, list[DownloadQueueItem]] = {}
    if ep_ids:
        q_rows = (
            await session.execute(
                select(DownloadQueueItem)
                .where(DownloadQueueItem.episode_id.in_(ep_ids))
                .order_by(DownloadQueueItem.created_at.desc())
            )
        ).scalars().all()
        for q in q_rows:
            if q.episode_id is not None:
                by_ep.setdefault(q.episode_id, []).append(q)

    ep_dtos = [_episode_to_out(e, by_ep.get(e.id, [])) for e in loaded.episodes]
    dto = SeriesDetailOut.model_validate(loaded)
    dto.episodes = ep_dtos
    dto.episode_count = len(loaded.episodes)
    dto.episode_file_count = sum(1 for e in loaded.episodes if e.has_file)
    dto.playable_count = sum(1 for e in ep_dtos if e.playable)
    dto.live_download_count = sum(1 for e in ep_dtos if e.is_live_download)
    return dto


@router.patch("/series/{series_id}", response_model=SeriesOut)
async def update_series(
    series_id: int, payload: SeriesUpdate, session: AsyncSession = Depends(get_db)
) -> SeriesOut:
    series = await session.get(Series, series_id)
    if not series:
        raise HTTPException(status_code=404, detail="Series not found")
    for field, value in payload.model_dump(exclude_unset=True).items():
        setattr(series, field, value)
    await session.commit()
    await session.refresh(series)
    return SeriesOut.model_validate(series)


@router.delete("/series/{series_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_series(series_id: int, session: AsyncSession = Depends(get_db)) -> None:
    series = await session.get(Series, series_id)
    if not series:
        raise HTTPException(status_code=404, detail="Series not found")
    title = series.title
    await session.delete(series)
    session.add(HistoryEvent(event_type="deleted", media_type="series", title=title))
    await session.commit()


@router.post("/series/{series_id}/search")
async def search_series_releases(series_id: int, session: AsyncSession = Depends(get_db)) -> dict[str, Any]:
    series = (
        await session.execute(
            select(Series).options(selectinload(Series.episodes)).where(Series.id == series_id)
        )
    ).scalar_one_or_none()
    if not series:
        raise HTTPException(status_code=404, detail="Series not found")
    grabbed = await auto_search_and_grab_series(session, series, list(series.episodes))
    return {"series_id": series.id, "grabbed": grabbed}


@router.patch("/episodes/{episode_id}", response_model=EpisodeOut)
async def toggle_episode_monitored(
    episode_id: int,
    monitored: bool = Query(...),
    session: AsyncSession = Depends(get_db),
) -> Episode:
    ep = await session.get(Episode, episode_id)
    if not ep:
        raise HTTPException(status_code=404, detail="Episode not found")
    ep.monitored = monitored
    await session.commit()
    await session.refresh(ep)
    return ep


@router.post("/episodes/{episode_id}/search")
async def search_episode_releases(
    episode_id: int,
    check_size: bool = Query(default=False),
    session: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    ep = await session.get(Episode, episode_id)
    if not ep:
        raise HTTPException(status_code=404, detail="Episode not found")
    series = await session.get(Series, ep.series_id)
    if not series:
        raise HTTPException(status_code=404, detail="Series not found")
    res = await auto_search_episode_with_guard(session, series, ep, check_size=check_size)
    return {"episode_id": ep.id, **res}


# --- Calendar & Discovery ---


@router.get("/calendar")
async def get_calendar(
    days_back: int = Query(default=14, ge=0, le=90),
    days_ahead: int = Query(default=30, ge=1, le=180),
    session: AsyncSession = Depends(get_db),
) -> list[dict[str, Any]]:
    start = date.today() - timedelta(days=days_back)
    end = date.today() + timedelta(days=days_ahead)

    events: list[dict[str, Any]] = []
    movies = (
        await session.execute(
            select(Movie).where(
                Movie.released_date.is_not(None),
                Movie.released_date >= start,
                Movie.released_date <= end,
            )
        )
    ).scalars().all()
    for m in movies:
        events.append(
            {
                "date": m.released_date.isoformat() if m.released_date else "",
                "media_type": "movie",
                "id": m.id,
                "title": m.title,
                "subtitle": f"Movie ({m.year})" if m.year else "Movie",
                "has_file": m.has_file,
                "monitored": m.monitored,
            }
        )

    ep_stmt = (
        select(Episode, Series.title)
        .join(Series, Series.id == Episode.series_id)
        .where(Episode.air_date.is_not(None), Episode.air_date >= start, Episode.air_date <= end)
    )
    for ep, series_title in (await session.execute(ep_stmt)).all():
        events.append(
            {
                "date": ep.air_date.isoformat() if ep.air_date else "",
                "media_type": "episode",
                "id": ep.id,
                "series_id": ep.series_id,
                "title": series_title,
                "subtitle": f"S{ep.season_number:02d}E{ep.episode_number:02d} - {ep.title}",
                "has_file": ep.has_file,
                "monitored": ep.monitored,
            }
        )

    events.sort(key=lambda e: e["date"])
    return events


def _discover_source_label(_tmdb_key: str, _media_type: str) -> str:
    return "imdb"


@router.get("/discover")
async def discover_media(
    media_type: str = Query(default="all"),
    category: str = Query(default="trending"),
    genre: str = Query(default=""),
    page: int = Query(default=1, ge=1, le=50),
    session: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    effective = await get_effective_settings(session)
    tmdb_key = str(effective["tmdb_api_key"])
    items = await MetadataService.from_settings(effective).discover(
        media_type=media_type, category=category, page=page, genre=genre
    )
    return {
        "source": _discover_source_label(tmdb_key, media_type),
        "tmdb_configured": bool(tmdb_key),
        "page": page,
        "has_more": len(items) > 0,
        "results": items,
    }


@router.get("/discover/search")
async def search_metadata(
    q: str = Query(..., min_length=1),
    media_type: str = Query(default="multi"),
    genre: str = Query(default=""),
    page: int = Query(default=1, ge=1, le=50),
    session: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    effective = await get_effective_settings(session)
    tmdb_key = str(effective["tmdb_api_key"])
    items = await MetadataService.from_settings(effective).search(
        q, media_type=media_type, page=page, genre=genre
    )
    return {
        "source": _discover_source_label(tmdb_key, media_type),
        "tmdb_configured": bool(tmdb_key),
        "page": page,
        "has_more": bool(tmdb_key and len(items) > 0),
        "results": items,
    }


@router.get("/discover/details")
async def discover_details(
    media_type: str = Query(...),
    tmdb_id: int | None = Query(default=None),
    imdb_id: str | None = Query(default=None),
    title: str | None = Query(default=None),
    session: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    effective = await get_effective_settings(session)
    svc = MetadataService.from_settings(effective)
    if media_type == "movie":
        item = await svc.get_movie_details(tmdb_id=tmdb_id, imdb_id=imdb_id, title=title)
    else:
        item = await svc.get_series_details(tmdb_id=tmdb_id, imdb_id=imdb_id, title=title)
    return {"item": item.to_dict() if item else None}


# --- Live Watching & Video Streaming ---


async def _resolve_playable_movie(
    session: AsyncSession, movie: Movie
) -> tuple[Path | None, bool, Path | None]:
    q_rows = (
        await session.execute(
            select(DownloadQueueItem)
            .where(DownloadQueueItem.movie_id == movie.id)
            .order_by(DownloadQueueItem.created_at.desc())
        )
    ).scalars().all()
    return _movie_playability(movie, list(q_rows))


async def _resolve_playable_episode(
    session: AsyncSession, ep: Episode
) -> tuple[Path | None, bool, Path | None]:
    q_rows = (
        await session.execute(
            select(DownloadQueueItem)
            .where(DownloadQueueItem.episode_id == ep.id)
            .order_by(DownloadQueueItem.created_at.desc())
        )
    ).scalars().all()
    return _episode_playability(ep, list(q_rows))


def _stream_video_file(file_path: Path, request: Request) -> StreamingResponse:
    file_size = file_path.stat().st_size
    if file_size <= 0:
        raise HTTPException(status_code=404, detail="Video file is empty or still initializing")

    content_type = mimetypes.guess_type(file_path.name)[0] or "video/mp4"
    range_header = request.headers.get("range")
    start = 0
    end = file_size - 1
    status_code = 200

    if range_header and range_header.startswith("bytes="):
        spec = range_header[6:].split(",")[0].strip()
        parts = spec.split("-", 1)
        if parts[0]:
            start = max(0, min(int(parts[0]), file_size - 1))
            end = int(parts[1]) if parts[1] else file_size - 1
        elif parts[1]:
            suffix = int(parts[1])
            start = max(0, file_size - suffix)
            end = file_size - 1
        end = min(end, file_size - 1)
        if start > end:
            raise HTTPException(status_code=416, detail="Requested range not satisfiable")
        status_code = 206

    chunk_size = 64 * 1024
    content_length = end - start + 1

    def _iter_file():
        with open(file_path, "rb") as fh:
            fh.seek(start)
            remaining = content_length
            while remaining > 0:
                chunk = fh.read(min(chunk_size, remaining))
                if not chunk:
                    break
                remaining -= len(chunk)
                yield chunk

    headers = {
        "Accept-Ranges": "bytes",
        "Content-Length": str(content_length),
    }
    if status_code == 206:
        headers["Content-Range"] = f"bytes {start}-{end}/{file_size}"

    return StreamingResponse(_iter_file(), status_code=status_code, media_type=content_type, headers=headers)


@router.get("/watch")
async def list_watchable_media(session: AsyncSession = Depends(get_db)) -> dict[str, Any]:
    movies_rows = (await session.execute(select(Movie).order_by(Movie.title.asc()))).scalars().all()
    movies_out: list[dict[str, Any]] = []
    for m in movies_rows:
        video, is_live, search_root = await _resolve_playable_movie(session, m)
        if not video:
            continue
        dto = MovieOut.model_validate(m).model_dump(mode="json")
        dto["playable"] = True
        dto["is_live_download"] = is_live
        dto["stream_url"] = f"/api/movies/{m.id}/stream"
        dto["subtitle_tracks"] = [
            t.model_dump(mode="json")
            for t in _build_subtitle_tracks(video, f"/api/movies/{m.id}/subtitles", search_root=search_root)
        ]
        movies_out.append(dto)

    series_rows = (
        await session.execute(
            select(Series).options(selectinload(Series.episodes)).order_by(Series.title.asc())
        )
    ).scalars().all()
    series_out: list[dict[str, Any]] = []
    for s in series_rows:
        playable_eps: list[dict[str, Any]] = []
        for ep in s.episodes:
            video, is_live, search_root = await _resolve_playable_episode(session, ep)
            if not video:
                continue
            ep_dto = EpisodeOut.model_validate(ep).model_dump(mode="json")
            ep_dto["playable"] = True
            ep_dto["is_live_download"] = is_live
            ep_dto["stream_url"] = f"/api/episodes/{ep.id}/stream"
            ep_dto["subtitle_tracks"] = [
                t.model_dump(mode="json")
                for t in _build_subtitle_tracks(
                    video, f"/api/episodes/{ep.id}/subtitles", search_root=search_root
                )
            ]
            playable_eps.append(ep_dto)
        if playable_eps:
            s_dto = SeriesOut.model_validate(s).model_dump(mode="json")
            s_dto["episode_count"] = len(s.episodes)
            s_dto["episode_file_count"] = sum(1 for e in s.episodes if e.has_file)
            s_dto["playable_episodes"] = playable_eps
            series_out.append(s_dto)

    return {"movies": movies_out, "series": series_out}


@router.get("/movies/{movie_id}/stream")
async def stream_movie(
    movie_id: int, request: Request, session: AsyncSession = Depends(get_db)
) -> StreamingResponse:
    movie = await session.get(Movie, movie_id)
    if not movie:
        raise HTTPException(status_code=404, detail="Movie not found")
    video_path, _, _ = await _resolve_playable_movie(session, movie)
    if not video_path:
        raise HTTPException(status_code=404, detail="No playable video file available for this movie")
    return _stream_video_file(video_path, request)


@router.get("/episodes/{episode_id}/stream")
async def stream_episode(
    episode_id: int, request: Request, session: AsyncSession = Depends(get_db)
) -> StreamingResponse:
    ep = await session.get(Episode, episode_id)
    if not ep:
        raise HTTPException(status_code=404, detail="Episode not found")
    video_path, _, _ = await _resolve_playable_episode(session, ep)
    if not video_path:
        raise HTTPException(status_code=404, detail="No playable video file available for this episode")
    return _stream_video_file(video_path, request)


async def _preferred_languages_for_profile(
    session: AsyncSession, subtitle_profile_id: int | None
) -> list[str]:
    if subtitle_profile_id is not None:
        prof = await session.get(SubtitleProfile, subtitle_profile_id)
        if prof and prof.languages:
            return list(prof.languages)
    default_prof = (
        await session.execute(select(SubtitleProfile).order_by(SubtitleProfile.id.asc()).limit(1))
    ).scalar_one_or_none()
    if default_prof and default_prof.languages:
        return list(default_prof.languages)
    return ["en"]


async def _get_subtitle_context(
    session: AsyncSession, media_type: str, media_id: int
) -> tuple[Path | None, Path | None, list[str], str]:
    if media_type == "movie":
        movie = await session.get(Movie, media_id)
        if not movie:
            raise HTTPException(status_code=404, detail="Movie not found")
        video_path, _, search_root = await _resolve_playable_movie(session, movie)
        prefs = await _preferred_languages_for_profile(session, movie.subtitle_profile_id)
        return video_path, search_root, prefs, f"/api/movies/{media_id}/subtitles"

    ep = await session.get(Episode, media_id)
    if not ep:
        raise HTTPException(status_code=404, detail="Episode not found")
    series = await session.get(Series, ep.series_id)
    video_path, _, search_root = await _resolve_playable_episode(session, ep)
    prefs = await _preferred_languages_for_profile(session, series.subtitle_profile_id if series else None)
    return video_path, search_root, prefs, f"/api/episodes/{media_id}/subtitles"


def _serialize_tracks(
    video_path: Path | None, prefix: str, search_root: Path | None
) -> list[dict[str, Any]]:
    tracks = _build_subtitle_tracks(video_path, prefix, search_root=search_root)
    return [t.model_dump(mode="json") for t in tracks]


async def _list_subtitles_for(session: AsyncSession, media_type: str, media_id: int) -> dict[str, Any]:
    video_path, search_root, prefs, prefix = await _get_subtitle_context(session, media_type, media_id)
    return {
        "preferred_languages": prefs,
        "tracks": _serialize_tracks(video_path, prefix, search_root),
    }


async def _auto_subtitles_for(
    session: AsyncSession, media_type: str, media_id: int, language: str | None
) -> dict[str, Any]:
    video_path, search_root, prefs, prefix = await _get_subtitle_context(session, media_type, media_id)
    res = await ensure_subtitles_for_media(
        session, media_type=media_type, media_id=media_id, language=language
    )
    return {
        "source": res["source"],
        "provider": res["provider"],
        "sync_matched": res["sync_matched"],
        "preferred_languages": res["preferred_languages"] or prefs,
        "tracks": _serialize_tracks(video_path, prefix, search_root),
    }


async def _stream_subtitle_for(
    session: AsyncSession, media_type: str, media_id: int, track_id: str, offset_ms: int
) -> Response:
    video_path, search_root, _, _ = await _get_subtitle_context(session, media_type, media_id)
    if not video_path:
        raise HTTPException(status_code=404, detail="No playable media file")
    match = next(
        (t for t in find_sidecar_subtitle_files(video_path, search_root=search_root) if t["id"] == track_id),
        None,
    )
    if not match:
        raise HTTPException(status_code=404, detail="Subtitle track not found")
    return Response(
        content=subtitle_file_to_vtt(match["path"], offset_ms=offset_ms),
        media_type="text/vtt; charset=utf-8",
    )


async def _sync_subtitle_for(
    session: AsyncSession, media_type: str, media_id: int, track_id: str, offset_ms: int
) -> dict[str, Any]:
    video_path, search_root, _, _ = await _get_subtitle_context(session, media_type, media_id)
    if not video_path:
        raise HTTPException(status_code=404, detail="No playable media file")
    match = next(
        (t for t in find_sidecar_subtitle_files(video_path, search_root=search_root) if t["id"] == track_id),
        None,
    )
    if not match:
        raise HTTPException(status_code=404, detail="Subtitle track not found")
    shift_subtitle_file(match["path"], offset_ms)
    return {"ok": True, "track_id": track_id, "offset_ms": offset_ms}


@router.get("/movies/{movie_id}/subtitles")
async def list_movie_subtitles(movie_id: int, session: AsyncSession = Depends(get_db)) -> dict[str, Any]:
    return await _list_subtitles_for(session, "movie", movie_id)


@router.post("/movies/{movie_id}/subtitles/auto")
async def auto_movie_subtitles(
    movie_id: int,
    payload: SubtitleAutoIn | None = None,
    session: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    return await _auto_subtitles_for(session, "movie", movie_id, payload.language if payload else None)


@router.get("/movies/{movie_id}/subtitles/{track_id}")
async def stream_movie_subtitle(
    movie_id: int,
    track_id: str,
    offset_ms: int = Query(default=0, ge=-600_000, le=600_000),
    session: AsyncSession = Depends(get_db),
) -> Response:
    return await _stream_subtitle_for(session, "movie", movie_id, track_id, offset_ms)


@router.post("/movies/{movie_id}/subtitles/{track_id}/sync")
async def sync_movie_subtitle(
    movie_id: int,
    track_id: str,
    payload: SubtitleSyncIn,
    session: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    return await _sync_subtitle_for(session, "movie", movie_id, track_id, payload.offset_ms)


@router.get("/episodes/{episode_id}/subtitles")
async def list_episode_subtitles(episode_id: int, session: AsyncSession = Depends(get_db)) -> dict[str, Any]:
    return await _list_subtitles_for(session, "episode", episode_id)


@router.post("/episodes/{episode_id}/subtitles/auto")
async def auto_episode_subtitles(
    episode_id: int,
    payload: SubtitleAutoIn | None = None,
    session: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    return await _auto_subtitles_for(session, "episode", episode_id, payload.language if payload else None)


@router.get("/episodes/{episode_id}/subtitles/{track_id}")
async def stream_episode_subtitle(
    episode_id: int,
    track_id: str,
    offset_ms: int = Query(default=0, ge=-600_000, le=600_000),
    session: AsyncSession = Depends(get_db),
) -> Response:
    return await _stream_subtitle_for(session, "episode", episode_id, track_id, offset_ms)


@router.post("/episodes/{episode_id}/subtitles/{track_id}/sync")
async def sync_episode_subtitle(
    episode_id: int,
    track_id: str,
    payload: SubtitleSyncIn,
    session: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    return await _sync_subtitle_for(session, "episode", episode_id, track_id, payload.offset_ms)
