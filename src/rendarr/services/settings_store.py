"""Persistent runtime settings store backed by AppSetting table + env defaults."""

from __future__ import annotations

import json

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from rendarr.config import DEFAULT_OPENSUBTITLES_API_KEY, settings
from rendarr.models import AppSetting

DEFAULT_MOVIE_FORMAT = "{Movie Title} ({Release Year})"
DEFAULT_SERIES_FORMAT = "{Series Title}/Season {season:00}/{Series Title} - S{season:00}E{episode:00}"
VALID_IMPORT_MODES = {"hardlink", "copy", "move"}
VALID_LOG_LEVELS = {"debug", "info", "warning", "error"}


def _parse_bool(raw: str | None, default: bool) -> bool:
    if raw is None:
        return default
    return raw.strip().lower() in {"true", "1", "yes", "on"}


def _parse_int(raw: str | None, default: int, *, minimum: int = 0) -> int:
    if raw is None:
        return default
    try:
        return max(minimum, int(raw))
    except (TypeError, ValueError):
        return default


def _parse_float(raw: str | None, default: float, *, minimum: float = 0.0) -> float:
    if raw is None:
        return default
    try:
        return max(minimum, float(raw))
    except (TypeError, ValueError):
        return default


async def get_effective_settings(session: AsyncSession) -> dict[str, object]:
    """Return merged runtime settings (DB overrides env defaults)."""
    rows = {
        row.key: row.value
        for row in (await session.execute(select(AppSetting))).scalars().all()
    }
    auto_approve = _parse_bool(rows.get("auto_approve_requests"), settings.auto_approve_requests)
    auto_search_on_add = _parse_bool(rows.get("auto_search_on_add"), False)
    include_adult = _parse_bool(rows.get("include_adult"), False)
    enable_scheduler = _parse_bool(rows.get("enable_scheduler"), settings.enable_scheduler)
    remove_completed_downloads = _parse_bool(rows.get("remove_completed_downloads"), False)

    import_mode = (rows.get("file_import_mode") or "hardlink").strip().lower()
    if import_mode not in VALID_IMPORT_MODES:
        import_mode = "hardlink"
    log_level = (rows.get("log_level") or "info").strip().lower()
    if log_level not in VALID_LOG_LEVELS:
        log_level = "info"
    auto_add_on_scan = _parse_bool(rows.get("auto_add_on_scan"), True)
    confirm_large_downloads = _parse_bool(rows.get("confirm_large_downloads"), True)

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
        "auto_search_on_add": auto_search_on_add,
        "movie_naming_format": rows.get("movie_naming_format", DEFAULT_MOVIE_FORMAT),
        "series_naming_format": rows.get("series_naming_format", DEFAULT_SERIES_FORMAT),
        "subtitle_providers": sub_providers,
        # Metadata
        "metadata_language": rows.get("metadata_language") or "en-US",
        "metadata_region": rows.get("metadata_region") or "US",
        "include_adult": include_adult,
        # Automation & Scheduler
        "enable_scheduler": enable_scheduler,
        "rss_sync_minutes": _parse_int(rows.get("rss_sync_minutes"), settings.rss_sync_minutes, minimum=1),
        "download_sync_seconds": _parse_int(
            rows.get("download_sync_seconds"), settings.download_sync_seconds, minimum=10
        ),
        "subtitle_sync_minutes": _parse_int(
            rows.get("subtitle_sync_minutes"), settings.subtitle_sync_minutes, minimum=5
        ),
        "library_scan_minutes": _parse_int(
            rows.get("library_scan_minutes"), settings.library_scan_minutes, minimum=5
        ),
        # Downloads & Importing
        "file_import_mode": import_mode,
        "minimum_seeders": _parse_int(rows.get("minimum_seeders"), 1, minimum=0),
        "remove_completed_downloads": remove_completed_downloads,
        "seed_ratio_limit": _parse_float(rows.get("seed_ratio_limit"), 0.0, minimum=0.0),
        "seed_time_limit_minutes": _parse_int(rows.get("seed_time_limit_minutes"), 0, minimum=0),
        "preferred_size_mb": _parse_int(rows.get("preferred_size_mb"), 2048, minimum=0),
        "max_storage_gb": _parse_float(rows.get("max_storage_gb"), 0.0, minimum=0.0),
        "confirm_large_downloads": confirm_large_downloads,
        # Miscellaneous
        "auto_add_on_scan": auto_add_on_scan,
        "log_level": log_level,
        "history_retention_days": _parse_int(rows.get("history_retention_days"), 90, minimum=0),
        "default_request_user": (rows.get("default_request_user") or "admin").strip() or "admin",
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
