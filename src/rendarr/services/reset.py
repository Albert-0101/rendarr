"""Transactional full-application reset."""

from __future__ import annotations

from pathlib import Path

from sqlalchemy import delete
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
