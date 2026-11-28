"""API routes for Movies (Radarr), Series/Episodes (Sonarr), Calendar, and Discovery."""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from rentarr.api.deps import get_db
from rentarr.models import Episode, HistoryEvent, Movie, QualityProfile, RootFolder, Series, SubtitleProfile
from rentarr.schemas import (
    EpisodeOut,
    MovieCreate,
    MovieOut,
    MovieUpdate,
    SeriesCreate,
    SeriesDetailOut,
    SeriesOut,
    SeriesUpdate,
)
from rentarr.services.metadata import MetadataService
from rentarr.services.requests_service import auto_search_and_grab_movie
from rentarr.services.settings_store import get_effective_settings

router = APIRouter(tags=["library"])


async def _ensure_defaults(
    session: AsyncSession,
    media_type: str,
    qp_id: int | None,
    sp_id: int | None,
    rf_id: int | None,
) -> tuple[int | None, int | None, int | None]:
    if qp_id is None:
        qp_id = (await session.execute(select(QualityProfile.id).limit(1))).scalar_one_or_none()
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


# --- Movies ---


@router.get("/movies", response_model=list[MovieOut])
async def list_movies(session: AsyncSession = Depends(get_db)) -> list[Movie]:
    stmt = select(Movie).order_by(Movie.title.asc())
    return list((await session.execute(stmt)).scalars().all())


@router.post("/movies", response_model=MovieOut, status_code=status.HTTP_201_CREATED)
async def create_movie(payload: MovieCreate, session: AsyncSession = Depends(get_db)) -> Movie:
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
    movie = Movie(
        tmdb_id=payload.tmdb_id,
        imdb_id=payload.imdb_id,
        title=payload.title,
        original_title=payload.original_title,
        year=payload.year,
        overview=payload.overview,
        status=payload.status,
        runtime_minutes=payload.runtime_minutes,
        genres=payload.genres,
        poster_url=payload.poster_url,
        backdrop_url=payload.backdrop_url,
        released_date=payload.released_date,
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

    if payload.search_on_add:
        await auto_search_and_grab_movie(session, movie)
    return movie


@router.get("/movies/{movie_id}", response_model=MovieOut)
async def get_movie(movie_id: int, session: AsyncSession = Depends(get_db)) -> Movie:
    movie = await session.get(Movie, movie_id)
    if not movie:
        raise HTTPException(status_code=404, detail="Movie not found")
    return movie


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
async def search_movie_releases(movie_id: int, session: AsyncSession = Depends(get_db)) -> dict[str, Any]:
    movie = await session.get(Movie, movie_id)
    if not movie:
        raise HTTPException(status_code=404, detail="Movie not found")
    grabbed = await auto_search_and_grab_movie(session, movie)
    return {"movie_id": movie.id, "grabbed": grabbed}


# --- TV Series & Episodes ---


@router.get("/series", response_model=list[SeriesOut])
async def list_series(session: AsyncSession = Depends(get_db)) -> list[SeriesOut]:
    rows = (await session.execute(select(Series).order_by(Series.title.asc()))).scalars().all()
    counts_stmt = select(
        Episode.series_id,
        func.count(Episode.id),
        func.sum(func.cast(Episode.has_file, Episode.id.type)),
    ).group_by(Episode.series_id)
    counts = {sid: (total, files or 0) for sid, total, files in (await session.execute(counts_stmt)).all()}

    out: list[SeriesOut] = []
    for s in rows:
        total, files = counts.get(s.id, (0, 0))
        dto = SeriesOut.model_validate(s)
        dto.episode_count = total
        dto.episode_file_count = int(files)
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

    episodes_seed = list(payload.episodes)
    if not episodes_seed and payload.tmdb_id:
        effective = await get_effective_settings(session)
        details = await MetadataService(str(effective["tmdb_api_key"])).get_series_details(payload.tmdb_id)
        if details and details.episodes:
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
    dto = SeriesDetailOut.model_validate(loaded)
    dto.episode_count = len(loaded.episodes)
    dto.episode_file_count = sum(1 for e in loaded.episodes if e.has_file)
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


@router.get("/discover")
async def discover_media(
    media_type: str = Query(default="all"),
    category: str = Query(default="trending"),
    session: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    effective = await get_effective_settings(session)
    tmdb_key = str(effective["tmdb_api_key"])
    items = await MetadataService(tmdb_key).discover(media_type=media_type, category=category)
    return {
        "source": "tmdb" if tmdb_key else "tvmaze",
        "tmdb_configured": bool(tmdb_key),
        "results": items,
    }


@router.get("/discover/search")
async def search_metadata(
    q: str = Query(..., min_length=1),
    media_type: str = Query(default="multi"),
    session: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    effective = await get_effective_settings(session)
    tmdb_key = str(effective["tmdb_api_key"])
    items = await MetadataService(tmdb_key).search(q, media_type=media_type)
    return {
        "source": "tmdb" if tmdb_key else "tvmaze",
        "tmdb_configured": bool(tmdb_key),
        "results": items,
    }
