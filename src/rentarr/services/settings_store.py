"""Persistent runtime settings store backed by AppSetting table + env defaults."""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from rentarr.config import settings
from rentarr.models import AppSetting

DEFAULT_MOVIE_FORMAT = "{Movie Title} ({Release Year})"
DEFAULT_SERIES_FORMAT = "{Series Title}/Season {season:00}/{Series Title} - S{season:00}E{episode:00}"


async def get_effective_settings(session: AsyncSession) -> dict[str, object]:
    """Return merged runtime settings (DB overrides env defaults)."""
    rows = {
        row.key: row.value
        for row in (await session.execute(select(AppSetting))).scalars().all()
    }
    auto_approve_raw = rows.get("auto_approve_requests")
    auto_approve = (
        auto_approve_raw.lower() == "true"
        if auto_approve_raw is not None
        else settings.auto_approve_requests
    )
    return {
        "tmdb_api_key": rows.get("tmdb_api_key", settings.tmdb_api_key),
        "opensubtitles_api_key": rows.get("opensubtitles_api_key", settings.opensubtitles_api_key),
        "subdl_api_key": rows.get("subdl_api_key", settings.subdl_api_key),
        "auto_approve_requests": auto_approve,
        "movie_naming_format": rows.get("movie_naming_format", DEFAULT_MOVIE_FORMAT),
        "series_naming_format": rows.get("series_naming_format", DEFAULT_SERIES_FORMAT),
    }


async def upsert_settings(session: AsyncSession, updates: dict[str, object]) -> dict[str, object]:
    """Persist updated runtime settings into AppSetting."""
    for key, value in updates.items():
        if value is None:
            continue
        str_val = str(value).lower() if isinstance(value, bool) else str(value)
        existing = await session.get(AppSetting, key)
        if existing:
            existing.value = str_val
        else:
            session.add(AppSetting(key=key, value=str_val))
    await session.commit()
    return await get_effective_settings(session)
