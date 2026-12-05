"""Persistent runtime settings store backed by AppSetting table + env defaults."""

from __future__ import annotations

import json

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from rendarr.config import DEFAULT_OPENSUBTITLES_API_KEY, settings
from rendarr.models import AppSetting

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
    sub_providers_raw = rows.get("subtitle_providers")
    sub_providers = ["opensubtitles", "subdl", "podnapisi"]
    if sub_providers_raw:
        try:
            parsed = json.loads(sub_providers_raw)
            if isinstance(parsed, list):
                sub_providers = [str(p) for p in parsed]
        except ValueError:
            pass
    return {
        "tmdb_api_key": rows.get("tmdb_api_key", settings.tmdb_api_key),
        "opensubtitles_api_key": rows.get("opensubtitles_api_key") or settings.opensubtitles_api_key,
        "subdl_api_key": rows.get("subdl_api_key", settings.subdl_api_key),
        "auto_approve_requests": auto_approve,
        "movie_naming_format": rows.get("movie_naming_format", DEFAULT_MOVIE_FORMAT),
        "series_naming_format": rows.get("series_naming_format", DEFAULT_SERIES_FORMAT),
        "subtitle_providers": sub_providers,
    }


async def upsert_settings(session: AsyncSession, updates: dict[str, object]) -> dict[str, object]:
    """Persist updated runtime settings into AppSetting."""
    for key, value in updates.items():
        if value is None:
            continue
        if isinstance(value, list):
            str_val = json.dumps([str(item) for item in value])
        elif isinstance(value, bool):
            str_val = str(value).lower()
        else:
            str_val = str(value)
        existing = await session.get(AppSetting, key)
        if existing:
            existing.value = str_val
        else:
            session.add(AppSetting(key=key, value=str_val))
    await session.commit()
    return await get_effective_settings(session)


def redact_default_keys(effective: dict[str, object]) -> dict[str, object]:
    """Return a copy of settings with the built-in default OpenSubtitles key hidden."""
    public = dict(effective)
    if public.get("opensubtitles_api_key") == DEFAULT_OPENSUBTITLES_API_KEY:
        public["opensubtitles_api_key"] = ""
    return public
