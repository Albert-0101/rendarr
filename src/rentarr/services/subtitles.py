"""Subtitle discovery and automation service (Bazarr-style)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import httpx
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from rentarr.models import Episode, HistoryEvent, Movie, Series, SubtitleProfile
from rentarr.schemas import SubtitleSearchResult
from rentarr.services.importer import scan_sidecar_subtitles

OPENSUBTITLES_API = "https://api.opensubtitles.com/api/v1"


class SubtitleService:
    """Manages missing-subtitle detection and OpenSubtitles v1 search/download."""

    def __init__(self, api_key: str = "", timeout: float = 15.0) -> None:
        self.api_key = api_key.strip()
        self.timeout = timeout

    def _headers(self) -> dict[str, str]:
        return {
            "Api-Key": self.api_key,
            "User-Agent": "Rentarr v0.1.0",
            "Accept": "application/json",
            "Content-Type": "application/json",
        }

    async def search(
        self,
        *,
        query: str,
        languages: list[str] | None = None,
        imdb_id: str | None = None,
        tmdb_id: int | None = None,
        season_number: int | None = None,
        episode_number: int | None = None,
    ) -> list[SubtitleSearchResult]:
        if not self.api_key:
            return []

        params: dict[str, Any] = {
            "languages": ",".join(languages or ["en"]),
        }
        if query:
            params["query"] = query
        if imdb_id:
            params["imdb_id"] = imdb_id.lstrip("t")
        if tmdb_id:
            params["tmdb_id"] = tmdb_id
        if season_number is not None:
            params["season_number"] = season_number
        if episode_number is not None:
            params["episode_number"] = episode_number

        async with httpx.AsyncClient(timeout=self.timeout) as client:
            resp = await client.get(
                f"{OPENSUBTITLES_API}/subtitles",
                params=params,
                headers=self._headers(),
            )
            resp.raise_for_status()
            rows = resp.json().get("data", [])

        results: list[SubtitleSearchResult] = []
        for row in rows[:20]:
            attrs = row.get("attributes") or {}
            files = attrs.get("files") or []
            if not files:
                continue
            file_info = files[0]
            results.append(
                SubtitleSearchResult(
                    provider="opensubtitles",
                    file_id=str(file_info.get("file_id") or ""),
                    language=str(attrs.get("language") or "en"),
                    release_name=str(attrs.get("release") or file_info.get("file_name") or query),
                    download_count=int(attrs.get("download_count") or 0),
                    hearing_impaired=bool(attrs.get("hearing_impaired", False)),
                    forced=bool(attrs.get("foreign_parts_only", False)),
                    score=float(attrs.get("ratings") or 0.0),
                )
            )
        return results

    async def download_to_sidecar(
        self,
        *,
        file_id: str,
        video_path: Path,
        language: str,
    ) -> Path:
        """Download subtitle via OpenSubtitles and save next to the media file."""
        if not self.api_key:
            raise ValueError("OpenSubtitles API key is not configured in Settings")

        async with httpx.AsyncClient(timeout=self.timeout) as client:
            dl_resp = await client.post(
                f"{OPENSUBTITLES_API}/download",
                json={"file_id": int(file_id) if file_id.isdigit() else file_id},
                headers=self._headers(),
            )
            dl_resp.raise_for_status()
            link = dl_resp.json().get("link")
            if not link:
                raise ValueError("OpenSubtitles did not return a download link")

            sub_resp = await client.get(link)
            sub_resp.raise_for_status()
            content = sub_resp.content

        target = video_path.with_name(f"{video_path.stem}.{language}.srt")
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(content)
        return target


async def list_missing_subtitles(session: AsyncSession) -> list[dict[str, Any]]:
    """Return downloaded movies and episodes missing one or more profile languages."""
    profiles = {
        p.id: p for p in (await session.execute(select(SubtitleProfile))).scalars().all()
    }
    default_langs = ["en"]
    missing: list[dict[str, Any]] = []

    movies = (await session.execute(select(Movie).where(Movie.has_file.is_(True)))).scalars().all()
    for m in movies:
        prof = profiles.get(m.subtitle_profile_id)
        wanted = prof.languages if prof else default_langs
        found = set(m.subtitles_found or [])
        need = [lang for lang in wanted if lang not in found]
        if need:
            missing.append(
                {
                    "media_type": "movie",
                    "media_id": m.id,
                    "title": m.title,
                    "year": m.year,
                    "file_path": m.file_path,
                    "missing_languages": need,
                    "found_languages": sorted(found),
                }
            )

    series_map = {s.id: s for s in (await session.execute(select(Series))).scalars().all()}
    episodes = (await session.execute(select(Episode).where(Episode.has_file.is_(True)))).scalars().all()
    for ep in episodes:
        series = series_map.get(ep.series_id)
        if not series:
            continue
        prof = profiles.get(series.subtitle_profile_id)
        wanted = prof.languages if prof else default_langs
        found = set(ep.subtitles_found or [])
        need = [lang for lang in wanted if lang not in found]
        if need:
            missing.append(
                {
                    "media_type": "episode",
                    "media_id": ep.id,
                    "series_id": series.id,
                    "title": f"{series.title} S{ep.season_number:02d}E{ep.episode_number:02d} - {ep.title}",
                    "file_path": ep.file_path,
                    "missing_languages": need,
                    "found_languages": sorted(found),
                }
            )
    return missing


async def record_downloaded_subtitle(
    session: AsyncSession,
    *,
    media_type: str,
    media_id: int,
    language: str,
    subtitle_path: Path,
    video_path: Path,
) -> None:
    """Update entity subtitle metadata and log history event."""
    langs = scan_sidecar_subtitles(video_path)
    if language not in langs:
        langs = sorted(set(langs + [language]))

    if media_type == "movie":
        entity = await session.get(Movie, media_id)
        title = entity.title if entity else f"Movie #{media_id}"
    else:
        entity = await session.get(Episode, media_id)
        title = f"Episode #{media_id}"
        if entity:
            series = await session.get(Series, entity.series_id)
            if series:
                title = f"{series.title} S{entity.season_number:02d}E{entity.episode_number:02d}"

    if entity:
        entity.subtitles_found = langs

    session.add(
        HistoryEvent(
            event_type="subtitle_downloaded",
            media_type=media_type,
            title=title,
            source_title=subtitle_path.name,
            details={"language": language, "path": str(subtitle_path)},
        )
    )
    await session.commit()
