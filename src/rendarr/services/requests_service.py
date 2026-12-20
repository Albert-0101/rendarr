"""Media request orchestration and release grabbing."""

from __future__ import annotations

import re
import shutil
from datetime import date
from pathlib import Path
from typing import Any

import httpx
from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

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
)
from rendarr.services.download_client import get_download_client
from rendarr.services.importer import match_existing_series_files_on_disk
from rendarr.services.indexer import DEFAULT_HTTP_HEADERS, IndexerService, rescore_releases
from rendarr.services.metadata import MetadataService
from rendarr.services.release_parser import (
    DANGEROUS_EXT_RE,
    NON_FEATURE_EXTRA_RE,
    VIDEO_EXTENSIONS,
    is_suspicious_release_title,
    parse_release_title,
)
from rendarr.services.settings_store import get_effective_settings
from rendarr.services.torrent_engine import bdecode


async def _default_profile_ids(
    session: AsyncSession, media_type: str
) -> tuple[int | None, int | None, int | None]:
    qp = (
        await session.execute(
            select(QualityProfile.id)
            .order_by(QualityProfile.sort_order.asc(), QualityProfile.id.asc())
            .limit(1)
        )
    ).scalar_one_or_none()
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


async def _failed_release_keys(
    session: AsyncSession,
    *,
    movie_id: int | None = None,
    episode_id: int | None = None,
) -> tuple[set[str], set[str]]:
    """Return lowercased info_hashes and titles of previously failed grabs for a media item."""
    stmt = select(DownloadQueueItem).where(DownloadQueueItem.status == "failed")
    if movie_id is not None:
        stmt = stmt.where(DownloadQueueItem.movie_id == movie_id)
    elif episode_id is not None:
        stmt = stmt.where(DownloadQueueItem.episode_id == episode_id)
    else:
        return set(), set()

    rows = list((await session.execute(stmt)).scalars().all())
    hashes = {r.info_hash.lower() for r in rows if r.info_hash}
    titles = {r.title.lower() for r in rows if r.title}
    return hashes, titles


_MATCH_STOPWORDS = {"the", "and", "of", "in", "on", "at", "to", "a", "an"}


def _clean_search_title(title: str) -> str:
    """Strip colons and punctuation that break strict indexer search queries."""
    cleaned = re.sub(r"[:;|/]+", " ", title or "")
    return re.sub(r"\s{2,}", " ", cleaned).strip()


def _title_tokens(text: str) -> list[str]:
    tokens = re.findall(r"[a-z0-9]+", (text or "").lower())
    significant = [t for t in tokens if len(t) >= 3 and t not in _MATCH_STOPWORDS]
    return significant or tokens


def _release_matches_target(
    release_title: str,
    target_title: str | None = None,
    target_year: int | None = None,
) -> bool:
    """Ensure a release actually matches the requested media and is not malware or an extra."""
    if is_suspicious_release_title(release_title):
        return False
    if NON_FEATURE_EXTRA_RE.search(release_title) and not (
        target_title and NON_FEATURE_EXTRA_RE.search(target_title)
    ):
        return False

    parsed = parse_release_title(release_title)
    if target_year and parsed.year and abs(parsed.year - target_year) > 1:
        return False

    if target_title:
        expected = _title_tokens(target_title)
        if expected:
            candidate_text = parsed.clean_title or re.sub(r"-[A-Za-z0-9]+$", "", release_title)
            candidate_tokens = set(re.findall(r"[a-z0-9]+", candidate_text.lower()))
            if not all(tok in candidate_tokens for tok in expected):
                return False
    return True


async def _is_torrent_payload_safe(info_hash: str | None) -> bool:
    """Check cached .torrent metadata when available to reject disguised .exe payloads."""
    ih = (info_hash or "").strip().upper()
    if len(ih) != 40 or not all(ch in "0123456789ABCDEF" for ch in ih):
        return True
    url = f"https://itorrents.org/torrent/{ih}.torrent"
    try:
        async with httpx.AsyncClient(
            timeout=2.0, headers=DEFAULT_HTTP_HEADERS, follow_redirects=True
        ) as client:
            resp = await client.get(url)
        if resp.status_code != 200 or not resp.content.startswith(b"d"):
            return True
        meta = bdecode(resp.content)
        info = meta.get(b"info") if isinstance(meta, dict) else None
        if not isinstance(info, dict):
            return True
        names: list[str] = []
        if b"files" in info and isinstance(info[b"files"], list):
            for entry in info[b"files"]:
                if isinstance(entry, dict) and isinstance(entry.get(b"path"), list):
                    names.append(
                        "/".join(
                            p.decode("utf-8", errors="replace")
                            for p in entry[b"path"]
                            if isinstance(p, bytes)
                        )
                    )
        elif isinstance(info.get(b"name"), bytes):
            names.append(info[b"name"].decode("utf-8", errors="replace"))
        if not names:
            return True
        if any(is_suspicious_release_title(name) or DANGEROUS_EXT_RE.search(name) for name in names):
            return False
        if not any(name.lower().endswith(VIDEO_EXTENSIONS) for name in names):
            return False
    except Exception:
        return True
    return True


async def _select_best_candidate(
    session: AsyncSession,
    releases: list[Any],
    *,
    movie_id: int | None = None,
    episode_id: int | None = None,
    min_seeders: int = 0,
    target_title: str | None = None,
    target_year: int | None = None,
) -> list[Any]:
    """Return ordered accepted releases skipping previously failed hashes/titles."""
    failed_hashes, failed_titles = await _failed_release_keys(
        session, movie_id=movie_id, episode_id=episode_id
    )
    candidates = [
        r
        for r in releases
        if r.accepted
        and r.download_url
        and (r.seeders or 0) >= min_seeders
        and (not r.info_hash or r.info_hash.lower() not in failed_hashes)
        and r.title.lower() not in failed_titles
        and _release_matches_target(r.title, target_title=target_title, target_year=target_year)
    ]
    if not candidates:
        return []

    with_peers = [r for r in candidates if (r.seeders or 0) > 0 or (r.peers or 0) > 0]
    return with_peers if with_peers else candidates


def _format_size_human(num_bytes: int) -> str:
    if num_bytes >= 1024**3:
        return f"{num_bytes / (1024**3):.2f} GB"
    if num_bytes >= 1024**2:
        return f"{num_bytes / (1024**2):.0f} MB"
    return f"{num_bytes} B"


async def evaluate_download_size_guard(
    session: AsyncSession, size_bytes: int, media_type: str = "movie"
) -> dict[str, Any]:
    """Check whether a release exceeds 50% of max storage or 2x preferred size."""
    effective = await get_effective_settings(session)
    confirm_enabled = bool(effective.get("confirm_large_downloads", True))
    preferred_size_mb = int(effective.get("preferred_size_mb", 2048) or 0)
    max_storage_gb = float(effective.get("max_storage_gb", 0.0) or 0.0)

    rf_type = "series" if media_type in {"tv", "series", "episode"} else "movie"
    rf = (
        await session.execute(
            select(RootFolder)
            .where(RootFolder.media_type == rf_type)
            .order_by(RootFolder.is_default.desc(), RootFolder.id.asc())
            .limit(1)
        )
    ).scalar_one_or_none()
    if rf is None:
        rf = (await session.execute(select(RootFolder).limit(1))).scalar_one_or_none()

    usage_path = Path(rf.path) if rf and Path(rf.path).exists() else settings.data_dir
    free_bytes: int | None = None
    if usage_path.exists():
        free_bytes = int(shutil.disk_usage(usage_path).free)

    if max_storage_gb > 0:
        configured_bytes = int(max_storage_gb * (1024**3))
        max_storage_bytes = min(configured_bytes, free_bytes) if free_bytes is not None else configured_bytes
    else:
        max_storage_bytes = free_bytes or 0

    preferred_bytes = preferred_size_mb * 1024 * 1024
    reasons: list[str] = []
    if confirm_enabled and size_bytes > 0:
        if max_storage_bytes > 0 and size_bytes >= (max_storage_bytes * 0.5):
            pct = (size_bytes / max_storage_bytes) * 100.0
            reasons.append(
                f"Uses {pct:.0f}% of max storage "
                f"({_format_size_human(size_bytes)} of {_format_size_human(max_storage_bytes)})"
            )
        if preferred_bytes > 0 and size_bytes >= (preferred_bytes * 2):
            ratio = size_bytes / preferred_bytes
            reasons.append(
                f"Is {ratio:.1f}x your preferred size "
                f"({_format_size_human(size_bytes)} vs {_format_size_human(preferred_bytes)})"
            )

    return {
        "needs_confirmation": bool(reasons),
        "reasons": reasons,
        "size_bytes": size_bytes,
        "preferred_size_mb": preferred_size_mb,
        "max_storage_bytes": max_storage_bytes,
        "free_space_bytes": free_bytes,
    }


async def _grab_best_candidate(
    session: AsyncSession,
    releases: list[Any],
    *,
    media_type: str,
    movie_id: int | None = None,
    episode_id: int | None = None,
    min_seeders: int = 0,
) -> bool:
    """Try grabbing accepted releases in ranked order, skipping 0-peer and failed ones."""
    ordered = await _select_best_candidate(
        session,
        releases,
        movie_id=movie_id,
        episode_id=episode_id,
        min_seeders=min_seeders,
    )
    for candidate in ordered:
        q_item = await grab_release_to_client(
            session,
            title=candidate.title,
            download_url=candidate.download_url,
            media_type=media_type,
            movie_id=movie_id,
            episode_id=episode_id,
            indexer_id=candidate.indexer_id,
            info_hash=candidate.info_hash,
            size_bytes=candidate.size_bytes,
        )
        if q_item.status != "failed":
            return True
    return False


async def _ordered_quality_profiles(
    session: AsyncSession, preferred_id: int | None = None
) -> list[QualityProfile]:
    """Return quality profiles ordered with the preferred/top profile first."""
    profiles = list(
        (
            await session.execute(
                select(QualityProfile).order_by(QualityProfile.sort_order.asc(), QualityProfile.id.asc())
            )
        )
        .scalars()
        .all()
    )
    if preferred_id is not None:
        preferred = next((p for p in profiles if p.id == preferred_id), None)
        if preferred is not None:
            return [preferred, *[p for p in profiles if p.id != preferred_id]]
    return profiles


def _serialize_candidate(
    candidate: Any,
    *,
    media_type: str,
    movie_id: int | None,
    episode_id: int | None,
) -> dict[str, Any]:
    return {
        "indexer_id": candidate.indexer_id,
        "title": candidate.title,
        "download_url": candidate.download_url,
        "media_type": media_type,
        "movie_id": movie_id,
        "episode_id": episode_id,
        "info_hash": candidate.info_hash,
        "size_bytes": candidate.size_bytes,
    }


def _candidate_dedupe_key(candidate: Any) -> str:
    ih = (getattr(candidate, "info_hash", None) or "").strip().lower()
    if ih:
        return f"ih:{ih}"
    url = (getattr(candidate, "download_url", None) or "").strip().lower()
    if url:
        return f"url:{url}"
    return f"title:{(getattr(candidate, 'title', None) or '').strip().lower()}"


async def _search_and_grab_with_fallback(
    session: AsyncSession,
    *,
    preferred_profile_id: int | None,
    query: str,
    search_type: str,
    media_type: str,
    season: int | None = None,
    episode: int | None = None,
    imdb_id: str | None = None,
    tmdb_id: int | None = None,
    movie_id: int | None = None,
    episode_id: int | None = None,
    target_title: str | None = None,
    target_year: int | None = None,
    check_size: bool = False,
) -> dict[str, Any]:
    """Search indexers for the preferred profile, optionally checking size guard before grabbing."""
    indexers = list((await session.execute(select(Indexer))).scalars().all())
    if not indexers:
        return {
            "grabbed": False,
            "confirmation_required": False,
            "candidate": None,
            "next_candidates": [],
            "reasons": [],
        }

    profiles = await _ordered_quality_profiles(session, preferred_profile_id)
    primary_qp = profiles[0] if profiles else None
    releases = await IndexerService().search_all(
        indexers,
        query=query,
        search_type=search_type,
        season=season,
        episode=episode,
        imdb_id=imdb_id,
        tmdb_id=tmdb_id,
        quality_profile=primary_qp,
    )
    if not releases:
        return {
            "grabbed": False,
            "confirmation_required": False,
            "candidate": None,
            "next_candidates": [],
            "reasons": [],
        }

    effective = await get_effective_settings(session)
    global_min_seeders = int(effective.get("minimum_seeders", 1) or 0)
    min_seeders_map = {idx.id: max(idx.min_seeders, global_min_seeders) for idx in indexers}
    payload_safety_cache: dict[str, bool] = {}

    async def _is_safe(info_hash: str | None) -> bool:
        key = (info_hash or "").strip().upper()
        if key not in payload_safety_cache:
            payload_safety_cache[key] = await _is_torrent_payload_safe(info_hash)
        return payload_safety_cache[key]

    profiles_to_try: list[QualityProfile | None] = list(profiles) if profiles else [None]
    ordered_per_profile: list[list[Any]] = []
    for idx_profile, qp in enumerate(profiles_to_try):
        current_releases = (
            releases
            if idx_profile == 0
            else rescore_releases(releases, qp, min_seeders_by_indexer=min_seeders_map)
        )
        ordered = await _select_best_candidate(
            session,
            current_releases,
            movie_id=movie_id,
            episode_id=episode_id,
            min_seeders=global_min_seeders,
            target_title=target_title,
            target_year=target_year,
        )
        ordered_per_profile.append(ordered)

    seen_keys: set[str] = set()
    for p_idx, ordered in enumerate(ordered_per_profile):
        for c_idx, candidate in enumerate(ordered):
            ckey = _candidate_dedupe_key(candidate)
            if ckey in seen_keys:
                continue
            seen_keys.add(ckey)
            if not await _is_safe(candidate.info_hash):
                continue
            if check_size:
                guard = await evaluate_download_size_guard(session, candidate.size_bytes, media_type)
                if guard["needs_confirmation"]:
                    next_candidates: list[dict[str, Any]] = []
                    rem_keys = set(seen_keys)
                    tail_lists = [ordered[c_idx + 1 :], *ordered_per_profile[p_idx + 1 :]]
                    for tail in tail_lists:
                        for alt in tail:
                            akey = _candidate_dedupe_key(alt)
                            if akey in rem_keys:
                                continue
                            rem_keys.add(akey)
                            next_candidates.append(
                                _serialize_candidate(
                                    alt,
                                    media_type=media_type,
                                    movie_id=movie_id,
                                    episode_id=episode_id,
                                )
                            )
                            if len(next_candidates) >= 20:
                                break
                        if len(next_candidates) >= 20:
                            break
                    return {
                        "grabbed": False,
                        "confirmation_required": True,
                        "reasons": guard["reasons"],
                        "candidate": _serialize_candidate(
                            candidate,
                            media_type=media_type,
                            movie_id=movie_id,
                            episode_id=episode_id,
                        ),
                        "next_candidates": next_candidates,
                    }
            q_item = await grab_release_to_client(
                session,
                title=candidate.title,
                download_url=candidate.download_url,
                media_type=media_type,
                movie_id=movie_id,
                episode_id=episode_id,
                indexer_id=candidate.indexer_id,
                info_hash=candidate.info_hash,
                size_bytes=candidate.size_bytes,
            )
            if q_item.status != "failed":
                return {
                    "grabbed": True,
                    "confirmation_required": False,
                    "candidate": None,
                    "next_candidates": [],
                    "reasons": [],
                }
    return {
        "grabbed": False,
        "confirmation_required": False,
        "candidate": None,
        "next_candidates": [],
        "reasons": [],
    }


async def auto_search_movie_with_guard(
    session: AsyncSession, movie: Movie, *, check_size: bool = False
) -> dict[str, Any]:
    """Search indexers for a movie and grab (or return confirmation details if oversized)."""
    clean_title = _clean_search_title(movie.title) or movie.title
    query = f"{clean_title} {movie.year}" if movie.year else clean_title
    res = await _search_and_grab_with_fallback(
        session,
        preferred_profile_id=movie.quality_profile_id,
        query=query,
        search_type="movie",
        media_type="movie",
        imdb_id=movie.imdb_id,
        tmdb_id=movie.tmdb_id,
        movie_id=movie.id,
        target_title=movie.title,
        target_year=movie.year,
        check_size=check_size,
    )
    if not res["grabbed"] and not res["confirmation_required"] and movie.year and clean_title != query:
        res = await _search_and_grab_with_fallback(
            session,
            preferred_profile_id=movie.quality_profile_id,
            query=clean_title,
            search_type="movie",
            media_type="movie",
            imdb_id=movie.imdb_id,
            tmdb_id=movie.tmdb_id,
            movie_id=movie.id,
            target_title=movie.title,
            target_year=movie.year,
            check_size=check_size,
        )
    return res


async def auto_search_and_grab_movie(session: AsyncSession, movie: Movie) -> bool:
    """Search indexers for a movie and grab the highest-scored accepted release."""
    res = await auto_search_movie_with_guard(session, movie, check_size=False)
    return bool(res["grabbed"])


async def auto_search_episode_with_guard(
    session: AsyncSession, series: Series, episode: Episode, *, check_size: bool = False
) -> dict[str, Any]:
    """Search indexers for an episode and grab (or return confirmation details if oversized)."""
    tag = f"S{episode.season_number:02d}E{episode.episode_number:02d}"
    clean_title = _clean_search_title(series.title) or series.title
    return await _search_and_grab_with_fallback(
        session,
        preferred_profile_id=series.quality_profile_id,
        query=f"{clean_title} {tag}",
        search_type="tvsearch",
        media_type="episode",
        season=episode.season_number,
        episode=episode.episode_number,
        imdb_id=series.imdb_id,
        episode_id=episode.id,
        target_title=series.title,
        check_size=check_size,
    )


async def auto_search_and_grab_episode(session: AsyncSession, series: Series, episode: Episode) -> bool:
    """Search indexers for a TV episode and grab the highest-scored accepted release."""
    res = await auto_search_episode_with_guard(session, series, episode, check_size=False)
    return bool(res["grabbed"])


async def auto_search_and_grab_series(session: AsyncSession, series: Series, episodes: list[Episode]) -> bool:
    """Search indexers for the first monitored missing episode (or series) and grab the best release."""
    target_ep = next((e for e in episodes if e.monitored and not e.has_file), None)
    if target_ep is not None:
        return await auto_search_and_grab_episode(session, series, target_ep)

    res = await _search_and_grab_with_fallback(
        session,
        preferred_profile_id=series.quality_profile_id,
        query=series.title,
        search_type="tvsearch",
        media_type="episode",
        imdb_id=series.imdb_id,
        check_size=False,
    )
    return bool(res["grabbed"])


async def search_missing_movies(session: AsyncSession) -> dict[str, int]:
    """Search indexers for all monitored movies with missing files."""
    active_statuses = ("queued", "downloading", "paused", "completed")
    active_movie_ids = set(
        (
            await session.execute(
                select(DownloadQueueItem.movie_id).where(
                    DownloadQueueItem.movie_id.is_not(None),
                    DownloadQueueItem.status.in_(active_statuses),
                )
            )
        )
        .scalars()
        .all()
    )

    missing_movies = [
        m
        for m in (
            await session.execute(
                select(Movie)
                .where(Movie.monitored.is_(True), Movie.has_file.is_(False))
                .order_by(Movie.title.asc())
            )
        )
        .scalars()
        .all()
        if m.id not in active_movie_ids
    ]

    movies_searched = 0
    movies_grabbed = 0
    for movie in missing_movies:
        movies_searched += 1
        if await auto_search_and_grab_movie(session, movie):
            movies_grabbed += 1

    return {
        "movies_searched": movies_searched,
        "movies_grabbed": movies_grabbed,
    }


async def search_all_missing(session: AsyncSession) -> dict[str, int]:
    """Search indexers for all monitored missing movies and aired episodes."""
    movie_result = await search_missing_movies(session)

    active_statuses = ("queued", "downloading", "paused", "completed")
    active_episode_ids = set(
        (
            await session.execute(
                select(DownloadQueueItem.episode_id).where(
                    DownloadQueueItem.episode_id.is_not(None),
                    DownloadQueueItem.status.in_(active_statuses),
                )
            )
        )
        .scalars()
        .all()
    )

    today = date.today()
    ep_rows = (
        await session.execute(
            select(Episode, Series)
            .join(Series, Episode.series_id == Series.id)
            .where(
                Series.monitored.is_(True),
                Episode.monitored.is_(True),
                Episode.has_file.is_(False),
                or_(Episode.air_date.is_(None), Episode.air_date <= today),
            )
            .order_by(Series.title.asc(), Episode.season_number.asc(), Episode.episode_number.asc())
        )
    ).all()
    missing_episodes = [(ep, series) for ep, series in ep_rows if ep.id not in active_episode_ids]

    movies_searched = movie_result["movies_searched"]
    movies_grabbed = movie_result["movies_grabbed"]

    episodes_searched = 0
    episodes_grabbed = 0
    for ep, series in missing_episodes:
        episodes_searched += 1
        if await auto_search_and_grab_episode(session, series, ep):
            episodes_grabbed += 1

    return {
        "movies_searched": movies_searched,
        "movies_grabbed": movies_grabbed,
        "episodes_searched": episodes_searched,
        "episodes_grabbed": episodes_grabbed,
        "total_searched": movies_searched + episodes_searched,
        "total_grabbed": movies_grabbed + episodes_grabbed,
    }


async def approve_request(session: AsyncSession, req: MediaRequest, notes: str | None = None) -> MediaRequest:
    """Approve a request, provision Movie/Series in library, and trigger search."""
    if notes is not None:
        req.notes = notes

    effective = await get_effective_settings(session)
    meta = MetadataService.from_settings(effective)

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
        requested_eps = {
            (int(ep["season_number"]), int(ep["episode_number"]))
            for ep in (req.episodes or [])
            if isinstance(ep, dict) and "season_number" in ep and "episode_number" in ep
        }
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
                    if requested_eps:
                        monitored = (ep["season_number"], ep["episode_number"]) in requested_eps
                    elif wanted_seasons is not None:
                        monitored = ep["season_number"] in wanted_seasons
                    else:
                        monitored = True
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
        await match_existing_series_files_on_disk(session, existing_series)

        if requested_eps:
            ep_rows = list(
                (
                    await session.execute(
                        select(Episode).where(Episode.series_id == existing_series.id)
                    )
                )
                .scalars()
                .all()
            )
            target_eps = [
                ep for ep in ep_rows if (ep.season_number, ep.episode_number) in requested_eps
            ]
            for ep in target_eps:
                if not ep.monitored:
                    ep.monitored = True
            if target_eps:
                await session.commit()
            for ep in target_eps:
                if not ep.has_file:
                    await auto_search_and_grab_episode(session, existing_series, ep)

    await session.refresh(req)
    return req
