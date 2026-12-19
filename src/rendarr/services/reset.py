"""Transactional full-application reset."""

from __future__ import annotations

from pathlib import Path

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from rendarr.config import settings
from rendarr.database import _seed_defaults
from rendarr.models import (
    AppSetting,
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
    TranscodeJob,
)
from rendarr.services.importer import SUBTITLE_EXTENSIONS, VIDEO_EXTENSIONS
from rendarr.services.settings_store import DEFAULT_MOVIE_FORMAT, DEFAULT_SERIES_FORMAT


async def reset_application(session: AsyncSession, data_dir: Path) -> None:
    """Clear persisted app state and restore seeded defaults without deleting files."""
    async with session.begin():
        for model in (
            TranscodeJob,
            DownloadQueueItem,
            MediaRequest,
            HistoryEvent,
            Episode,
            Movie,
            Series,
            Indexer,
            DownloadClient,
            RootFolder,
            QualityProfile,
            SubtitleProfile,
            AppSetting,
        ):
            await session.execute(delete(model))

        await _seed_defaults(session, data_dir, commit=False)
        session.add_all(
            [
                AppSetting(key="tmdb_api_key", value=""),
                AppSetting(key="opensubtitles_api_key", value=""),
                AppSetting(key="subdl_api_key", value=""),
                AppSetting(
                    key="auto_approve_requests",
                    value=str(settings.auto_approve_requests).lower(),
                ),
                AppSetting(key="movie_naming_format", value=DEFAULT_MOVIE_FORMAT),
                AppSetting(key="series_naming_format", value=DEFAULT_SERIES_FORMAT),
            ]
        )


def _unlink_media_path(path: Path, seen: set[Path]) -> tuple[int, int]:
    """Delete a media file if present and return (files_deleted, bytes_freed)."""
    try:
        resolved = path.resolve()
    except OSError:
        return 0, 0
    if resolved in seen or not resolved.is_file():
        return 0, 0
    seen.add(resolved)
    try:
        size = resolved.stat().st_size
        resolved.unlink()
        return 1, size
    except OSError:
        return 0, 0


async def delete_all_media_files_from_disk(session: AsyncSession, data_dir: Path) -> dict[str, int]:
    """Delete all tracked and root-folder media/subtitle files from disk without dropping DB entries."""
    media_exts = VIDEO_EXTENSIONS | SUBTITLE_EXTENSIONS
    seen_files: set[Path] = set()
    files_deleted = 0
    bytes_freed = 0

    movies = list((await session.execute(select(Movie))).scalars().all())
    for movie in movies:
        if movie.file_path:
            p = Path(movie.file_path)
            cnt, freed = _unlink_media_path(p, seen_files)
            files_deleted += cnt
            bytes_freed += freed
            if p.parent.is_dir():
                for candidate in list(p.parent.iterdir()):
                    if (
                        candidate.is_file()
                        and candidate.suffix.lower() in SUBTITLE_EXTENSIONS
                        and candidate.stem.startswith(p.stem)
                    ):
                        scnt, sfreed = _unlink_media_path(candidate, seen_files)
                        files_deleted += scnt
                        bytes_freed += sfreed
        movie.has_file = False
        movie.file_path = None
        movie.file_size_bytes = 0
        movie.quality = None
        movie.release_group = None
        movie.subtitles_found = []

    episodes = list((await session.execute(select(Episode))).scalars().all())
    for ep in episodes:
        if ep.file_path:
            p = Path(ep.file_path)
            cnt, freed = _unlink_media_path(p, seen_files)
            files_deleted += cnt
            bytes_freed += freed
            if p.parent.is_dir():
                for candidate in list(p.parent.iterdir()):
                    if (
                        candidate.is_file()
                        and candidate.suffix.lower() in SUBTITLE_EXTENSIONS
                        and candidate.stem.startswith(p.stem)
                    ):
                        scnt, sfreed = _unlink_media_path(candidate, seen_files)
                        files_deleted += scnt
                        bytes_freed += sfreed
        ep.has_file = False
        ep.file_path = None
        ep.file_size_bytes = 0
        ep.quality = None
        ep.subtitles_found = []

    root_dirs: list[Path] = [
        Path(rf.path) for rf in (await session.execute(select(RootFolder))).scalars().all()
    ]
    default_media_dir = data_dir / "media"
    if default_media_dir.is_dir():
        root_dirs.append(default_media_dir)

    seen_roots: set[Path] = set()
    for root in root_dirs:
        try:
            resolved_root = root.resolve()
        except OSError:
            continue
        if resolved_root in seen_roots or not resolved_root.is_dir():
            continue
        seen_roots.add(resolved_root)
        for item in list(resolved_root.rglob("*")):
            if item.is_file() and item.suffix.lower() in media_exts:
                cnt, freed = _unlink_media_path(item, seen_files)
                files_deleted += cnt
                bytes_freed += freed
        for subdir in sorted(
            (p for p in resolved_root.rglob("*") if p.is_dir()),
            key=lambda p: len(p.parts),
            reverse=True,
        ):
            try:
                if not any(subdir.iterdir()):
                    subdir.rmdir()
            except OSError:
                pass

    queued_transcodes = list(
        (await session.execute(select(TranscodeJob).where(TranscodeJob.status == "queued"))).scalars().all()
    )
    for job in queued_transcodes:
        job.status = "cancelled"
        job.message = "Cancelled because media files were deleted from disk"

    session.add(
        HistoryEvent(
            event_type="media_files_deleted",
            media_type="system",
            title="Deleted all media files from disk",
            details={"files_deleted": files_deleted, "bytes_freed": bytes_freed},
        )
    )
    await session.commit()
    return {"files_deleted": files_deleted, "bytes_freed": bytes_freed}
