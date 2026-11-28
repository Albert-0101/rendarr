"""Media request orchestration (Overseerr/Jellyseerr-style) and release grabbing."""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from rentarr.models import (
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
)
from rentarr.services.download_client import get_download_client
from rentarr.services.indexer import IndexerService
from rentarr.services.metadata import MetadataService
from rentarr.services.settings_store import get_effective_settings


async def _default_profile_ids(
    session: AsyncSession, media_type: str
) -> tuple[int | None, int | None, int | None]:
    qp = (await session.execute(select(QualityProfile.id).limit(1))).scalar_one_or_none()
    sp = (await session.execute(select(SubtitleProfile.id).limit(1))).scalar_one_or_none()
    rf = (
        await session.execute(
            select(RootFolder.id)
            .where(RootFolder.media_type == media_type)
            .order_by(RootFolder.is_default.desc(), RootFolder.id.asc())
            .limit(1)
        )
    ).scalar_one_or_none()
    return qp, sp, rf


async def grab_release_to_client(
    session: AsyncSession,
    *,
    title: str,
    download_url: str,
    media_type: str,
    movie_id: int | None = None,
    episode_id: int | None = None,
    indexer_id: int | None = None,
    info_hash: str | None = None,
    size_bytes: int = 0,
) -> DownloadQueueItem:
    """Send a release to the highest-priority enabled download client and enqueue it."""
    client_cfg = (
        await session.execute(
            select(DownloadClient)
            .where(DownloadClient.enabled.is_(True))
            .order_by(DownloadClient.priority.asc(), DownloadClient.id.asc())
            .limit(1)
        )
    ).scalar_one_or_none()

    external_id = info_hash or title[:64]
    status = "queued"
    error_message = None

    if client_cfg:
        category = client_cfg.category_movies if media_type == "movie" else client_cfg.category_tv
        try:
            client = get_download_client(client_cfg)
            remote_id = await client.add_torrent(download_url, category=category)
            if remote_id:
                external_id = remote_id
        except Exception as exc:
            status = "failed"
            error_message = str(exc)
    else:
        error_message = "No enabled download client configured; recorded in queue only"

    q_item = DownloadQueueItem(
        download_client_id=client_cfg.id if client_cfg else None,
        external_id=external_id,
        title=title,
        media_type=media_type,
        movie_id=movie_id,
        episode_id=episode_id,
        indexer_id=indexer_id,
        info_hash=info_hash,
        status=status,
        size_bytes=size_bytes,
        error_message=error_message,
    )
    session.add(q_item)
    session.add(
        HistoryEvent(
            event_type="grabbed" if status != "failed" else "failed",
            media_type=media_type,
            title=title,
            source_title=title,
            details={"download_url": download_url, "error": error_message},
        )
    )
    await session.commit()
    await session.refresh(q_item)
    return q_item


async def auto_search_and_grab_movie(session: AsyncSession, movie: Movie) -> bool:
    """Search indexers for a movie and grab the highest-scored accepted release."""
    indexers = list((await session.execute(select(Indexer))).scalars().all())
    if not indexers:
        return False
    qp = await session.get(QualityProfile, movie.quality_profile_id) if movie.quality_profile_id else None
    query = f"{movie.title} {movie.year}" if movie.year else movie.title
    releases = await IndexerService().search_all(
        indexers,
        query=query,
        search_type="movie",
        imdb_id=movie.imdb_id,
        tmdb_id=movie.tmdb_id,
        quality_profile=qp,
    )
    best = next((r for r in releases if r.accepted and r.download_url), None)
    if not best:
        return False
    await grab_release_to_client(
        session,
        title=best.title,
        download_url=best.download_url,
        media_type="movie",
        movie_id=movie.id,
        indexer_id=best.indexer_id,
        info_hash=best.info_hash,
        size_bytes=best.size_bytes,
    )
    return True


async def approve_request(session: AsyncSession, req: MediaRequest, notes: str | None = None) -> MediaRequest:
    """Approve a request, provision Movie/Series in library, and trigger search."""
    if notes is not None:
        req.notes = notes

    effective = await get_effective_settings(session)
    meta = MetadataService(tmdb_api_key=str(effective["tmdb_api_key"]))

    if req.media_type == "movie":
        existing = None
        if req.tmdb_id:
            existing = (
                await session.execute(select(Movie).where(Movie.tmdb_id == req.tmdb_id))
            ).scalar_one_or_none()
        elif req.imdb_id:
            existing = (
                await session.execute(select(Movie).where(Movie.imdb_id == req.imdb_id))
            ).scalar_one_or_none()
        if existing is None:
            details = (
                await meta.get_movie_details(tmdb_id=req.tmdb_id, imdb_id=req.imdb_id, title=req.title)
                if (req.tmdb_id or req.imdb_id)
                else None
            )
            qp_id, sp_id, rf_id = await _default_profile_ids(session, "movie")
            existing = Movie(
                tmdb_id=req.tmdb_id,
                imdb_id=details.imdb_id if details else req.imdb_id,
                title=details.title if details else req.title,
                year=details.year if details else req.year,
                overview=details.overview if details else req.overview,
                poster_url=details.poster_url if details else req.poster_url,
                backdrop_url=details.backdrop_url if details else None,
                genres=details.genres if details else [],
                runtime_minutes=details.runtime_minutes if details else None,
                released_date=details.released_date if details else None,
                quality_profile_id=qp_id,
                subtitle_profile_id=sp_id,
                root_folder_id=rf_id,
                monitored=True,
            )
            session.add(existing)
            await session.flush()

        req.movie_id = existing.id
        req.status = "available" if existing.has_file else "processing"
        session.add(
            HistoryEvent(
                event_type="request_approved",
                media_type="movie",
                title=existing.title,
                details={"request_id": req.id, "requested_by": req.requested_by},
            )
        )
        await session.commit()
        if not existing.has_file:
            await auto_search_and_grab_movie(session, existing)
    else:
        existing_series = None
        if req.tmdb_id:
            existing_series = (
                await session.execute(select(Series).where(Series.tmdb_id == req.tmdb_id))
            ).scalar_one_or_none()
        elif req.imdb_id:
            existing_series = (
                await session.execute(select(Series).where(Series.imdb_id == req.imdb_id))
            ).scalar_one_or_none()
        if existing_series is None:
            details = (
                await meta.get_series_details(tmdb_id=req.tmdb_id, imdb_id=req.imdb_id, title=req.title)
                if (req.tmdb_id or req.imdb_id)
                else None
            )
            qp_id, sp_id, rf_id = await _default_profile_ids(session, "series")
            existing_series = Series(
                tmdb_id=req.tmdb_id,
                tvdb_id=details.tvdb_id if details else None,
                imdb_id=details.imdb_id if details else req.imdb_id,
                title=details.title if details else req.title,
                year=details.year if details else req.year,
                overview=details.overview if details else req.overview,
                status=details.status if details else "continuing",
                network=details.network if details else None,
                genres=details.genres if details else [],
                poster_url=details.poster_url if details else req.poster_url,
                backdrop_url=details.backdrop_url if details else None,
                quality_profile_id=qp_id,
                subtitle_profile_id=sp_id,
                root_folder_id=rf_id,
                monitored=True,
            )
            session.add(existing_series)
            await session.flush()
            if details and details.episodes:
                wanted_seasons = set(req.seasons) if req.seasons else None
                for ep in details.episodes:
                    monitored = True if wanted_seasons is None else (ep["season_number"] in wanted_seasons)
                    session.add(
                        Episode(
                            series_id=existing_series.id,
                            season_number=ep["season_number"],
                            episode_number=ep["episode_number"],
                            title=ep["title"],
                            overview=ep["overview"],
                            air_date=ep["air_date"],
                            monitored=monitored,
                        )
                    )
        req.series_id = existing_series.id
        req.status = "processing"
        session.add(
            HistoryEvent(
                event_type="request_approved",
                media_type="series",
                title=existing_series.title,
                details={"request_id": req.id, "requested_by": req.requested_by},
            )
        )
        await session.commit()

    await session.refresh(req)
    return req
