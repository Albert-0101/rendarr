"""First-start onboarding setup service for directories, indexers, and download clients."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

import json

from rentarr.models import AppSetting, DownloadClient, HistoryEvent, Indexer, RootFolder
from rentarr.schemas import OnboardingCompleteIn

SUBTITLE_PROVIDER_CHOICES: list[str] = ["opensubtitles", "subdl", "podnapisi"]

DEFAULT_INDEXERS: list[dict[str, Any]] = [
    {
        "name": "YTS (Movies)",
        "protocol": "yts",
        "base_url": "https://yts.mx/api/v2",
        "api_key": "",
        "categories": [2000],
        "priority": 10,
        "enabled": True,
        "enable_rss": True,
        "enable_search": True,
        "min_seeders": 1,
    },
    {
        "name": "EZTV (TV Series)",
        "protocol": "eztv",
        "base_url": "https://eztv.re/api",
        "api_key": "",
        "categories": [5000],
        "priority": 15,
        "enabled": True,
        "enable_rss": True,
        "enable_search": True,
        "min_seeders": 1,
    },
    {
        "name": "APIBay (Movies & TV)",
        "protocol": "apibay",
        "base_url": "https://apibay.org",
        "api_key": "",
        "categories": [2000, 5000],
        "priority": 20,
        "enabled": True,
        "enable_rss": True,
        "enable_search": True,
        "min_seeders": 1,
    },
    {
        "name": "1337x (Movies & TV)",
        "protocol": "1337x",
        "base_url": "https://1337x.to",
        "api_key": "",
        "categories": [2000, 5000],
        "priority": 25,
        "enabled": True,
        "enable_rss": True,
        "enable_search": True,
        "min_seeders": 1,
    },
    {
        "name": "Nyaa (Anime & Asian Media)",
        "protocol": "nyaa",
        "base_url": "https://nyaa.si/?page=rss",
        "api_key": "",
        "categories": [5070, 5000, 2000],
        "priority": 30,
        "enabled": True,
        "enable_rss": True,
        "enable_search": True,
        "min_seeders": 1,
    },
    {
        "name": "AnimeTosho (Anime Releases)",
        "protocol": "animetosho",
        "base_url": "https://feed.animetosho.org/json",
        "api_key": "",
        "categories": [5070, 5000],
        "priority": 35,
        "enabled": True,
        "enable_rss": True,
        "enable_search": True,
        "min_seeders": 1,
    },
    {
        "name": "SubsPlease (1080p Anime)",
        "protocol": "subsplease",
        "base_url": "https://subsplease.org/rss/?r=1080",
        "api_key": "",
        "categories": [5070, 5000],
        "priority": 40,
        "enabled": True,
        "enable_rss": True,
        "enable_search": True,
        "min_seeders": 1,
    },
    {
        "name": "SolidTorrents (Movies & TV)",
        "protocol": "solidtorrents",
        "base_url": "https://solidtorrents.to/api/v1",
        "api_key": "",
        "categories": [2000, 5000],
        "priority": 45,
        "enabled": True,
        "enable_rss": True,
        "enable_search": True,
        "min_seeders": 1,
    },
    {
        "name": "Bitsearch (Movies & TV)",
        "protocol": "bitsearch",
        "base_url": "https://bitsearch.to/api/v1",
        "api_key": "",
        "categories": [2000, 5000],
        "priority": 50,
        "enabled": True,
        "enable_rss": True,
        "enable_search": True,
        "min_seeders": 1,
    },
    {
        "name": "Internet Archive (Public Domain)",
        "protocol": "archive",
        "base_url": "https://archive.org/advancedsearch.php",
        "api_key": "",
        "categories": [2000, 5000],
        "priority": 55,
        "enabled": True,
        "enable_rss": True,
        "enable_search": True,
        "min_seeders": 0,
    },
]

DEFAULT_BUILTIN_CLIENT: dict[str, Any] = {
    "name": "Built-in Torrent Downloader",
    "client_type": "builtin",
    "host": "localhost",
    "port": 6881,
    "use_ssl": False,
    "username": "",
    "password": "",
    "url_base": "",
    "category_movies": "rentarr-movies",
    "category_tv": "rentarr-tv",
    "enabled": True,
    "priority": 1,
}


async def _persist_subtitle_providers(session: AsyncSession, providers: list[str]) -> None:
    """Save the selected subtitle provider list as a JSON app setting."""
    valid = [p for p in providers if p in SUBTITLE_PROVIDER_CHOICES]
    value = json.dumps(valid)
    row = await session.get(AppSetting, "subtitle_providers")
    if row:
        row.value = value
    else:
        session.add(AppSetting(key="subtitle_providers", value=value))


async def _set_onboarding_completed(session: AsyncSession) -> None:
    row = await session.get(AppSetting, "onboarding_completed")
    if row:
        row.value = "true"
    else:
        session.add(AppSetting(key="onboarding_completed", value="true"))


async def _upsert_default_root_folder(session: AsyncSession, media_type: str, raw_path: str) -> str:
    resolved = Path(raw_path).expanduser().resolve()
    resolved.mkdir(parents=True, exist_ok=True)
    path_str = str(resolved)

    existing_same = (
        await session.execute(
            select(RootFolder).where(RootFolder.path == path_str, RootFolder.media_type == media_type)
        )
    ).scalar_one_or_none()
    if existing_same:
        existing_same.is_default = True
        return path_str

    current_default = (
        await session.execute(
            select(RootFolder)
            .where(RootFolder.media_type == media_type)
            .order_by(RootFolder.is_default.desc(), RootFolder.id.asc())
            .limit(1)
        )
    ).scalar_one_or_none()
    if current_default:
        current_default.path = path_str
        current_default.is_default = True
    else:
        session.add(RootFolder(path=path_str, media_type=media_type, is_default=True))
    return path_str


async def _ensure_default_indexers(session: AsyncSession) -> list[str]:
    existing_names = set((await session.execute(select(Indexer.name))).scalars().all())
    added: list[str] = []
    for cfg in DEFAULT_INDEXERS:
        if cfg["name"] in existing_names:
            continue
        session.add(Indexer(**cfg))
        added.append(cfg["name"])
    return added


async def _ensure_builtin_downloader(session: AsyncSession, name: str | None = None) -> str | None:
    existing_builtin = (
        await session.execute(select(DownloadClient).where(DownloadClient.client_type == "builtin").limit(1))
    ).scalar_one_or_none()
    if existing_builtin:
        return None
    cfg = dict(DEFAULT_BUILTIN_CLIENT)
    if name:
        cfg["name"] = name
    existing_name = (
        await session.execute(select(DownloadClient).where(DownloadClient.name == cfg["name"]))
    ).scalar_one_or_none()
    if existing_name:
        return None
    session.add(DownloadClient(**cfg))
    return str(cfg["name"])


async def get_onboarding_status(session: AsyncSession) -> dict[str, Any]:
    """Return whether the first-run setup popup should appear and current directory defaults."""
    completed_row = await session.get(AppSetting, "onboarding_completed")
    completed = completed_row is not None and completed_row.value.lower() == "true"

    indexer_count = (await session.execute(select(func.count(Indexer.id)))).scalar_one()
    client_count = (await session.execute(select(func.count(DownloadClient.id)))).scalar_one()

    movie_rf = (
        await session.execute(
            select(RootFolder)
            .where(RootFolder.media_type == "movie")
            .order_by(RootFolder.is_default.desc(), RootFolder.id.asc())
            .limit(1)
        )
    ).scalar_one_or_none()
    series_rf = (
        await session.execute(
            select(RootFolder)
            .where(RootFolder.media_type == "series")
            .order_by(RootFolder.is_default.desc(), RootFolder.id.asc())
            .limit(1)
        )
    ).scalar_one_or_none()

    needs_onboarding = (not completed) and indexer_count == 0 and client_count == 0
    return {
        "needs_onboarding": needs_onboarding,
        "onboarding_completed": completed,
        "movie_directory": movie_rf.path if movie_rf else "",
        "series_directory": series_rf.path if series_rf else "",
        "indexer_count": indexer_count,
        "client_count": client_count,
    }


async def skip_onboarding(session: AsyncSession) -> dict[str, Any]:
    """Complete onboarding with 3 default indexers and the built-in torrent downloader."""
    added_indexers = await _ensure_default_indexers(session)
    added_client = await _ensure_builtin_downloader(session)
    await _persist_subtitle_providers(session, SUBTITLE_PROVIDER_CHOICES)
    await _set_onboarding_completed(session)
    session.add(
        HistoryEvent(
            event_type="onboarding_skipped",
            media_type="system",
            title="Initialized default indexers and built-in torrent downloader",
            details={
                "indexers_added": added_indexers,
                "download_client_added": added_client,
            },
        )
    )
    await session.commit()
    return {
        "ok": True,
        "onboarding_completed": True,
        "indexers_added": added_indexers,
        "download_client_added": added_client,
    }


async def complete_onboarding(session: AsyncSession, payload: OnboardingCompleteIn) -> dict[str, Any]:
    """Save optional user-configured directories, indexer(s), and torrent downloader."""
    updated_dirs: dict[str, str] = {}
    if payload.movie_directory and payload.movie_directory.strip():
        updated_dirs["movie"] = await _upsert_default_root_folder(
            session, "movie", payload.movie_directory.strip()
        )
    if payload.series_directory and payload.series_directory.strip():
        updated_dirs["series"] = await _upsert_default_root_folder(
            session, "series", payload.series_directory.strip()
        )

    added_indexers: list[str] = []
    if payload.indexer is not None:
        dup = (
            await session.execute(select(Indexer).where(Indexer.name == payload.indexer.name))
        ).scalar_one_or_none()
        if not dup:
            session.add(Indexer(**payload.indexer.model_dump()))
            added_indexers.append(payload.indexer.name)

    if payload.add_default_indexers:
        added_indexers.extend(await _ensure_default_indexers(session))

    added_client: str | None = None
    if payload.download_client is not None:
        dc = payload.download_client
        if dc.client_type == "builtin":
            added_client = await _ensure_builtin_downloader(session, name=dc.name)
        else:
            dup_dc = (
                await session.execute(select(DownloadClient).where(DownloadClient.name == dc.name))
            ).scalar_one_or_none()
            if not dup_dc:
                session.add(DownloadClient(**dc.model_dump()))
                added_client = dc.name

    await _persist_subtitle_providers(session, payload.subtitle_providers)
    await _set_onboarding_completed(session)
    session.add(
        HistoryEvent(
            event_type="onboarding_completed",
            media_type="system",
            title="Completed first-run setup",
            details={
                "directories": updated_dirs,
                "indexers_added": added_indexers,
                "download_client_added": added_client,
                "subtitle_providers": payload.subtitle_providers,
            },
        )
    )
    await session.commit()
    return {
        "ok": True,
        "onboarding_completed": True,
        "directories": updated_dirs,
        "indexers_added": added_indexers,
        "download_client_added": added_client,
        "subtitle_providers": payload.subtitle_providers,
    }
