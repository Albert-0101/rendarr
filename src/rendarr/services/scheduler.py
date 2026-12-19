"""Background automation scheduler (APScheduler) for RSS, downloads, subtitles, and scans."""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from apscheduler.schedulers.asyncio import AsyncIOScheduler
from sqlalchemy import select

from rendarr.config import settings
from rendarr.database import DatabaseManager
from rendarr.models import (
    DownloadClient,
    DownloadQueueItem,
    Episode,
    Indexer,
    MediaRequest,
    Movie,
    Series,
)
from rendarr.services.download_client import get_download_client
from rendarr.services.importer import import_episode_file, import_movie_file, scan_library
from rendarr.services.indexer import IndexerService
from rendarr.services.release_parser import parse_release_title
from rendarr.services.requests_service import (
    auto_search_and_grab_episode,
    auto_search_and_grab_movie,
    grab_release_to_client,
    search_missing_movies,
)
from rendarr.services.settings_store import get_effective_settings
from rendarr.services.subtitles import SubtitleService, list_missing_subtitles, record_downloaded_subtitle


class AutomationScheduler:
    """Coordinates periodic media automation jobs using APScheduler."""

    def __init__(self, db: DatabaseManager) -> None:
        self.db = db
        self.scheduler = AsyncIOScheduler(timezone="UTC")
        self.last_runs: dict[str, dict[str, Any]] = {}
        self.enable_scheduler: bool = settings.enable_scheduler
        self.rss_sync_minutes: int = settings.rss_sync_minutes
        self.download_sync_seconds: int = settings.download_sync_seconds
        self.subtitle_sync_minutes: int = settings.subtitle_sync_minutes
        self.library_scan_minutes: int = settings.library_scan_minutes

    def _schedule_jobs(self) -> None:
        if not self.enable_scheduler:
            for jid in ("rss_sync", "download_sync", "subtitle_sync", "library_scan"):
                if self.scheduler.running and self.scheduler.get_job(jid):
                    self.scheduler.remove_job(jid)
            return
        self.scheduler.add_job(
            self.run_rss_sync,
            "interval",
            minutes=max(1, self.rss_sync_minutes),
            id="rss_sync",
            name="Indexer RSS Sync",
            replace_existing=True,
        )
        self.scheduler.add_job(
            self.run_download_sync,
            "interval",
            seconds=max(10, self.download_sync_seconds),
            id="download_sync",
            name="Download Client Queue & Import",
            replace_existing=True,
        )
        self.scheduler.add_job(
            self.run_subtitle_sync,
            "interval",
            minutes=max(5, self.subtitle_sync_minutes),
            id="subtitle_sync",
            name="Missing Subtitle Search",
            replace_existing=True,
        )
        self.scheduler.add_job(
            self.run_library_scan,
            "interval",
            minutes=max(5, self.library_scan_minutes),
            id="library_scan",
            name="Library Disk Scan",
            replace_existing=True,
        )

    def start(self) -> None:
        if not self.enable_scheduler:
            return
        self._schedule_jobs()
        if not self.scheduler.running:
            self.scheduler.start()

    async def apply_runtime_settings(self, effective: dict[str, Any]) -> None:
        self.enable_scheduler = bool(effective.get("enable_scheduler", settings.enable_scheduler))
        self.rss_sync_minutes = max(1, int(effective.get("rss_sync_minutes", settings.rss_sync_minutes)))
        self.download_sync_seconds = max(
            10, int(effective.get("download_sync_seconds", settings.download_sync_seconds))
        )
        self.subtitle_sync_minutes = max(
            5, int(effective.get("subtitle_sync_minutes", settings.subtitle_sync_minutes))
        )
        self.library_scan_minutes = max(
            5, int(effective.get("library_scan_minutes", settings.library_scan_minutes))
        )
        if self.enable_scheduler and not self.scheduler.running:
            self._schedule_jobs()
            self.scheduler.start()
        elif self.scheduler.running:
            self._schedule_jobs()

    def shutdown(self) -> None:
        if self.scheduler.running:
            self.scheduler.shutdown(wait=False)

    def get_jobs_status(self) -> list[dict[str, Any]]:
        job_defs = [
            ("rss_sync", "Indexer RSS Sync", f"Every {self.rss_sync_minutes}m"),
            ("download_sync", "Download Client Queue & Import", f"Every {self.download_sync_seconds}s"),
            ("subtitle_sync", "Missing Subtitle Search", f"Every {self.subtitle_sync_minutes}m"),
            ("library_scan", "Library Disk Scan", f"Every {self.library_scan_minutes}m"),
        ]
        items: list[dict[str, Any]] = []
        for jid, name, interval in job_defs:
            job = self.scheduler.get_job(jid) if self.scheduler.running else None
            last = self.last_runs.get(jid, {})
            items.append(
                {
                    "id": jid,
                    "name": name,
                    "interval": interval,
                    "next_run": job.next_run_time.isoformat() if job and job.next_run_time else None,
                    "last_run": last.get("timestamp"),
                    "last_result": last.get("result"),
                }
            )
        return items

    async def trigger_job(self, job_id: str) -> dict[str, Any]:
        dispatch = {
            "rss_sync": self.run_rss_sync,
            "download_sync": self.run_download_sync,
            "subtitle_sync": self.run_subtitle_sync,
            "library_scan": self.run_library_scan,
        }
        fn = dispatch.get(job_id)
        if not fn:
            raise ValueError(f"Unknown job id: {job_id}")
        return await fn()

    def _record(self, job_id: str, result: dict[str, Any]) -> dict[str, Any]:
        self.last_runs[job_id] = {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "result": result,
        }
        return result

    async def run_rss_sync(self) -> dict[str, Any]:
        """Poll RSS feeds on enabled indexers and grab wanted missing movies/episodes."""
        grabbed = 0
        async with self.db.session_factory() as session:
            indexers = list(
                (
                    await session.execute(
                        select(Indexer).where(Indexer.enabled.is_(True), Indexer.enable_rss.is_(True))
                    )
                )
                .scalars()
                .all()
            )
            if not indexers:
                return self._record("rss_sync", {"indexers_polled": 0, "grabbed": 0})

            movies = list(
                (
                    await session.execute(
                        select(Movie).where(Movie.monitored.is_(True), Movie.has_file.is_(False))
                    )
                )
                .scalars()
                .all()
            )
            wanted_movies = {m.title.lower(): m for m in movies}

            svc = IndexerService()
            for idx in indexers:
                try:
                    releases = await svc.fetch_rss(idx)
                except Exception as exc:
                    idx.last_error = str(exc)
                    continue
                for rel in releases:
                    if not rel.accepted:
                        continue
                    parsed = parse_release_title(rel.title)
                    matched_movie = wanted_movies.get(parsed.clean_title.lower())
                    if matched_movie and rel.download_url:
                        await grab_release_to_client(
                            session,
                            title=rel.title,
                            download_url=rel.download_url,
                            media_type="movie",
                            movie_id=matched_movie.id,
                            indexer_id=idx.id,
                            info_hash=rel.info_hash,
                            size_bytes=rel.size_bytes,
                        )
                        wanted_movies.pop(parsed.clean_title.lower(), None)
                        grabbed += 1
            await session.commit()
        return self._record("rss_sync", {"indexers_polled": len(indexers), "grabbed": grabbed})

    async def run_download_sync(self) -> dict[str, Any]:
        """Sync active downloads from enabled clients and import completed files."""
        synced = 0
        imported = 0
        retried = 0
        retry_targets: list[tuple[str, int]] = []
        async with self.db.session_factory() as session:
            effective = await get_effective_settings(session)
            remove_completed = bool(effective.get("remove_completed_downloads", False))
            clients = list(
                (await session.execute(select(DownloadClient).where(DownloadClient.enabled.is_(True))))
                .scalars()
                .all()
            )
            queue_items = list((await session.execute(select(DownloadQueueItem))).scalars().all())
            by_ext = {item.external_id.lower(): item for item in queue_items if item.external_id}
            by_title = {item.title.lower(): item for item in queue_items}

            for cfg in clients:
                client = get_download_client(cfg)
                try:
                    torrents = await client.list_torrents()
                except Exception:
                    continue
                for t in torrents:
                    synced += 1
                    q = by_ext.get(t.external_id.lower()) or by_title.get(t.title.lower())
                    if q is None:
                        continue
                    if q.status == "imported":
                        continue
                    prev_status = q.status
                    q.status = t.status
                    q.progress = t.progress
                    q.size_bytes = t.size_bytes or q.size_bytes
                    q.eta_seconds = t.eta_seconds
                    q.download_speed = t.download_speed
                    q.save_path = t.save_path or q.save_path
                    if t.status in {"downloading", "completed"} and not t.error_message:
                        q.error_message = None
                    elif t.error_message is not None:
                        q.error_message = t.error_message

                    no_peers_stalled = (
                        t.status == "downloading"
                        and t.progress == 0.0
                        and t.download_speed == 0
                        and t.error_message == "No peers found from public trackers or DHT"
                    )
                    newly_failed = t.status == "failed" and prev_status != "failed"
                    if no_peers_stalled or newly_failed:
                        q.status = "failed"
                        if no_peers_stalled:
                            try:
                                await client.remove_torrent(t.external_id, delete_files=True)
                            except Exception:
                                pass
                        if q.media_type == "movie" and q.movie_id:
                            retry_targets.append(("movie", q.movie_id))
                        elif q.media_type == "episode" and q.episode_id:
                            retry_targets.append(("episode", q.episode_id))
                        continue

                    if t.status == "completed" and t.save_path:
                        src = Path(t.save_path)
                        if src.exists():
                            if q.media_type == "movie" and q.movie_id:
                                movie = await session.get(Movie, q.movie_id)
                                if movie and await import_movie_file(session, movie, src):
                                    q.status = "imported"
                                    imported += 1
                                    await _mark_request_available(session, movie_id=movie.id)
                                    if remove_completed:
                                        try:
                                            await client.remove_torrent(t.external_id, delete_files=False)
                                        except Exception:
                                            pass
                            elif q.media_type == "episode" and q.episode_id:
                                ep = await session.get(Episode, q.episode_id)
                                series = await session.get(Series, ep.series_id) if ep else None
                                if ep and series and await import_episode_file(session, series, ep, src):
                                    q.status = "imported"
                                    imported += 1
                                    if remove_completed:
                                        try:
                                            await client.remove_torrent(t.external_id, delete_files=False)
                                        except Exception:
                                            pass
            await session.commit()

            seen_targets: set[tuple[str, int]] = set()
            for media_type, target_id in retry_targets:
                key = (media_type, target_id)
                if key in seen_targets:
                    continue
                seen_targets.add(key)

                stmt = select(DownloadQueueItem).where(
                    DownloadQueueItem.movie_id == target_id
                    if media_type == "movie"
                    else DownloadQueueItem.episode_id == target_id
                )
                existing = list((await session.execute(stmt)).scalars().all())
                has_active = any(
                    item.status in {"queued", "downloading", "completed", "imported"}
                    for item in existing
                )
                failed_count = sum(1 for item in existing if item.status == "failed")
                if has_active or failed_count >= 5:
                    continue

                if media_type == "movie":
                    movie = await session.get(Movie, target_id)
                    if movie and not movie.has_file and await auto_search_and_grab_movie(session, movie):
                        retried += 1
                else:
                    ep = await session.get(Episode, target_id)
                    series = await session.get(Series, ep.series_id) if ep else None
                    if (
                        ep
                        and series
                        and not ep.has_file
                        and await auto_search_and_grab_episode(session, series, ep)
                    ):
                        retried += 1
        return self._record("download_sync", {"synced": synced, "imported": imported, "retried": retried})

    async def run_subtitle_sync(self) -> dict[str, Any]:
        """Search and download missing subtitles for imported movies and episodes."""
        downloaded = 0
        async with self.db.session_factory() as session:
            effective = await get_effective_settings(session)
            api_key = str(effective["opensubtitles_api_key"])
            missing = await list_missing_subtitles(session)
            if not missing:
                return self._record("subtitle_sync", {"missing": 0, "downloaded": 0})

            sub_svc = SubtitleService(
                api_key=api_key,
                subdl_api_key=str(effective["subdl_api_key"]),
            )
            for entry in missing[:10]:
                file_path = entry.get("file_path")
                if not file_path:
                    continue
                video_path = Path(file_path)
                if not video_path.exists():
                    continue
                for lang in entry["missing_languages"]:
                    try:
                        candidates = await sub_svc.search(
                            query=entry["title"],
                            languages=[lang],
                            video_name=video_path.name,
                            video_path=video_path,
                        )
                        for cand in candidates[:5]:
                            try:
                                saved = await sub_svc.download_to_sidecar(
                                    file_id=cand.file_id,
                                    video_path=video_path,
                                    language=lang,
                                    referer=cand.referer,
                                )
                                await record_downloaded_subtitle(
                                    session,
                                    media_type=entry["media_type"],
                                    media_id=entry["media_id"],
                                    language=lang,
                                    subtitle_path=saved,
                                    video_path=video_path,
                                )
                                downloaded += 1
                                break
                            except Exception:
                                continue
                    except Exception:
                        continue
        return self._record("subtitle_sync", {"missing": len(missing), "downloaded": downloaded})

    async def run_library_scan(self) -> dict[str, Any]:
        """Reconcile disk media files and sidecar subtitles with database, then search missing movies."""
        async with self.db.session_factory() as session:
            result = await scan_library(session)
            search_result = await search_missing_movies(session)
        return self._record(
            "library_scan",
            {
                **result,
                "movies_searched": search_result["movies_searched"],
                "movies_grabbed": search_result["movies_grabbed"],
            },
        )


async def _mark_request_available(session, *, movie_id: int) -> None:
    reqs = (
        await session.execute(select(MediaRequest).where(MediaRequest.movie_id == movie_id))
    ).scalars().all()
    for req in reqs:
        req.status = "available"
