"""Subtitle discovery, torrent-folder matching, online search (Addic7ed + OpenSubtitles), and sync."""

from __future__ import annotations

import asyncio
import html as html_lib
import logging
import re
from pathlib import Path
from typing import Any
from urllib.parse import urljoin

import httpx
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from rendarr.models import DownloadQueueItem, Episode, HistoryEvent, Movie, Series, SubtitleProfile
from rendarr.schemas import SubtitleSearchResult
from rendarr.services.importer import (
    find_largest_video,
    find_sidecar_subtitle_files,
    normalize_language_code,
    scan_sidecar_subtitles,
)
from rendarr.services.release_parser import parse_release_title
from rendarr.services.settings_store import get_effective_settings
from rendarr.services.subtitle_providers import (
    download_provider_subtitle,
    download_subdb_subtitle,
    search_podnapisi,
    search_subdb,
    search_subdl,
)

logger = logging.getLogger(__name__)
OPENSUBTITLES_API = "https://api.opensubtitles.com/api/v1"
ADDIC7ED_BASE = "https://www.addic7ed.com"

_ADDIC7ED_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36"
    ),
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.9",
}


def _is_anti_bot_html(status_code: int, text: str) -> bool:
    if status_code in {403, 429, 503}:
        return True
    low = text.lower()
    return "just a moment" in low or "cf-chl-" in low or "attention required! | cloudflare" in low


def _strip_tags(raw: str) -> str:
    return html_lib.unescape(re.sub(r"<[^>]+>", " ", raw)).strip()


def score_subtitle_sync(
    candidate_release: str,
    video_name: str | None,
    *,
    download_count: int = 0,
    rating: float = 0.0,
    hearing_impaired: bool = False,
    forced: bool = False,
) -> tuple[float, bool]:
    """Score how accurately a subtitle release matches a video file for synchronization."""
    score = min(max(download_count, 0), 5000) / 500.0 + float(rating or 0.0)
    if forced:
        score -= 15.0
    if hearing_impaired:
        score -= 3.0

    if not video_name:
        return round(score, 2), False

    vid = parse_release_title(video_name)
    cand = parse_release_title(candidate_release)
    cand_low = candidate_release.lower()

    group_matched = False
    if vid.release_group:
        grp = vid.release_group.lower()
        if (cand.release_group and cand.release_group.lower() == grp) or re.search(
            rf"(?<![a-z0-9]){re.escape(grp)}(?![a-z0-9])", cand_low
        ):
            score += 100.0
            group_matched = True

    source_matched = False
    if vid.source:
        src = vid.source.lower()
        source_tokens = {
            "webdl": ("webdl", "web-dl", "web"),
            "webrip": ("webrip", "web-rip"),
            "bluray": ("bluray", "blu-ray", "bdrip", "brrip"),
            "remux": ("remux",),
            "hdtv": ("hdtv",),
        }.get(src, (src,))
        if (cand.source and cand.source.lower() == src) or any(tok in cand_low for tok in source_tokens):
            score += 45.0
            source_matched = True

    res_matched = False
    if vid.resolution and (
        (cand.resolution and cand.resolution.lower() == vid.resolution.lower())
        or vid.resolution.lower() in cand_low
    ):
        score += 20.0
        res_matched = True

    if vid.codec and (
        (cand.codec and cand.codec.lower() == vid.codec.lower()) or vid.codec.lower() in cand_low
    ):
        score += 10.0

    sync_matched = group_matched or (source_matched and res_matched)
    return round(score, 2), sync_matched


def _parse_addic7ed_blocks(html_text: str, page_url: str, fallback_query: str) -> list[SubtitleSearchResult]:
    """Parse Addic7ed HTML subtitle blocks into SubtitleSearchResult items."""
    blocks = re.findall(
        r'<table[^>]*class=["\'][^"\']*tabel95[^"\']*["\'][^>]*>(.*?)</table>',
        html_text,
        flags=re.IGNORECASE | re.DOTALL,
    )
    results: list[SubtitleSearchResult] = []
    for block in blocks:
        ver_m = re.search(r"Version\s+([^,<]+)", block, flags=re.IGNORECASE)
        version = _strip_tags(ver_m.group(1)) if ver_m else fallback_query

        # Language cell typically has class="language"
        lang_m = re.search(
            r'class=["\'][^"\']*language[^"\']*["\'][^>]*>(.*?)</td>',
            block,
            flags=re.IGNORECASE | re.DOTALL,
        )
        raw_lang = _strip_tags(lang_m.group(1)) if lang_m else "en"
        lang = normalize_language_code(raw_lang)
        if lang == "und":
            lang = "en"

        dl_matches = re.findall(
            r'href=["\'](/(?:original|updated)/[^"\']+)["\']',
            block,
            flags=re.IGNORECASE,
        )
        if not dl_matches:
            continue
        # Prefer /updated/ if available, else /original/
        chosen_href = next((h for h in dl_matches if h.startswith("/updated/")), dl_matches[0])
        abs_url = urljoin(ADDIC7ED_BASE, chosen_href)

        hi = bool(re.search(r"hearing\s*impaired|ic_hi", block, flags=re.IGNORECASE))
        cnt_m = re.search(r"(\d+)\s+Downloads", block, flags=re.IGNORECASE)
        downloads = int(cnt_m.group(1)) if cnt_m else 0

        results.append(
            SubtitleSearchResult(
                provider="addic7ed",
                file_id=f"addic7ed:{abs_url}",
                language=lang,
                release_name=version,
                download_count=downloads,
                hearing_impaired=hi,
                forced=False,
                score=0.0,
                download_url=abs_url,
                referer=page_url,
            )
        )
    return results


class SubtitleService:
    """Search and download subtitles from five online providers."""

    def __init__(
        self, api_key: str = "", subdl_api_key: str = "", timeout: float = 15.0
    ) -> None:
        self.api_key = api_key.strip()
        self.subdl_api_key = subdl_api_key.strip()
        self.timeout = timeout

    def _os_headers(self) -> dict[str, str]:
        return {
            "Api-Key": self.api_key,
            "User-Agent": "Rendarr v0.1.0",
            "Accept": "application/json",
            "Content-Type": "application/json",
        }

    async def _search_opensubtitles(
        self,
        *,
        query: str,
        languages: list[str],
        imdb_id: str | None = None,
        tmdb_id: int | None = None,
        season_number: int | None = None,
        episode_number: int | None = None,
    ) -> list[SubtitleSearchResult]:
        if not self.api_key:
            return []

        params: dict[str, Any] = {"languages": ",".join(languages or ["en"])}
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

        async with httpx.AsyncClient(timeout=self.timeout, follow_redirects=True) as client:
            resp = await client.get(
                f"{OPENSUBTITLES_API}/subtitles",
                params=params,
                headers=self._os_headers(),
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
                    language=normalize_language_code(str(attrs.get("language") or "en")),
                    release_name=str(attrs.get("release") or file_info.get("file_name") or query),
                    download_count=int(attrs.get("download_count") or 0),
                    hearing_impaired=bool(attrs.get("hearing_impaired", False)),
                    forced=bool(attrs.get("foreign_parts_only", False)),
                    score=float(attrs.get("ratings") or 0.0),
                )
            )
        return results

    async def _search_addic7ed(
        self,
        *,
        query: str,
        languages: list[str],
        season_number: int | None = None,
        episode_number: int | None = None,
    ) -> list[SubtitleSearchResult]:
        q = query.strip()
        if not q:
            return []
        if season_number is not None and episode_number is not None:
            tag = f"S{season_number:02d}E{episode_number:02d}"
            if tag.lower() not in q.lower():
                q = f"{q} {tag}"

        wanted = {normalize_language_code(lang) for lang in languages} if languages else set()

        async with httpx.AsyncClient(timeout=self.timeout, follow_redirects=True) as client:
            resp = await client.get(
                f"{ADDIC7ED_BASE}/srch.php",
                params={"search": q, "Submit": "Search"},
                headers={**_ADDIC7ED_HEADERS, "Referer": f"{ADDIC7ED_BASE}/"},
            )
            if _is_anti_bot_html(resp.status_code, resp.text):
                return []
            resp.raise_for_status()
            page_url = str(resp.url)
            html_text = resp.text

            parsed = _parse_addic7ed_blocks(html_text, page_url, q)
            if not parsed:
                link_m = re.search(
                    r'href=["\'](/(?:serie|show|movie)/[^"\']+)["\']',
                    html_text,
                    flags=re.IGNORECASE,
                )
                if link_m:
                    target_url = urljoin(ADDIC7ED_BASE, html_lib.unescape(link_m.group(1)))
                    sub_resp = await client.get(
                        target_url,
                        headers={**_ADDIC7ED_HEADERS, "Referer": page_url},
                    )
                    if not _is_anti_bot_html(sub_resp.status_code, sub_resp.text):
                        sub_resp.raise_for_status()
                        parsed = _parse_addic7ed_blocks(sub_resp.text, str(sub_resp.url), q)

        if wanted:
            parsed = [r for r in parsed if r.language in wanted]
        return parsed[:20]

    async def search(
        self,
        *,
        query: str,
        languages: list[str] | None = None,
        imdb_id: str | None = None,
        tmdb_id: int | None = None,
        season_number: int | None = None,
        episode_number: int | None = None,
        video_name: str | None = None,
        video_path: Path | None = None,
    ) -> list[SubtitleSearchResult]:
        langs = [normalize_language_code(lang) for lang in (languages or ["en"])]

        provider_names = ("OpenSubtitles", "Addic7ed", "SubDL", "Podnapisi", "SubDB")
        outcomes = await asyncio.gather(
            self._search_opensubtitles(
                query=query,
                languages=langs,
                imdb_id=imdb_id,
                tmdb_id=tmdb_id,
                season_number=season_number,
                episode_number=episode_number,
            ),
            self._search_addic7ed(
                query=query,
                languages=langs,
                season_number=season_number,
                episode_number=episode_number,
            ),
            search_subdl(
                api_key=self.subdl_api_key,
                query=query,
                languages=langs,
                imdb_id=imdb_id,
                tmdb_id=tmdb_id,
                season_number=season_number,
                episode_number=episode_number,
                timeout=self.timeout,
            ),
            search_podnapisi(query=query, languages=langs, timeout=self.timeout),
            search_subdb(
                query=query,
                languages=langs,
                video_path=video_path,
                timeout=self.timeout,
            ),
            return_exceptions=True,
        )
        combined: list[SubtitleSearchResult] = []
        for name, result in zip(provider_names, outcomes, strict=True):
            if isinstance(result, asyncio.CancelledError):
                raise result
            if isinstance(result, Exception):
                logger.warning("Subtitle search failed for %s (%s)", name, type(result).__name__)
            else:
                combined.extend(result)

        for item in combined:
            s_score, s_matched = score_subtitle_sync(
                item.release_name,
                video_name,
                download_count=item.download_count,
                rating=item.score,
                hearing_impaired=item.hearing_impaired,
                forced=item.forced,
            )
            item.sync_score = s_score
            item.sync_matched = s_matched

        combined.sort(key=lambda r: (r.sync_score, r.download_count), reverse=True)
        return combined

    async def download_to_sidecar(
        self,
        *,
        file_id: str,
        video_path: Path,
        language: str,
        referer: str | None = None,
    ) -> Path:
        """Download a provider result and save it next to the media file."""
        lang = normalize_language_code(language)
        if lang == "und":
            lang = "en"

        if file_id.partition(":")[0] == "subdb":
            content = await download_subdb_subtitle(
                file_id=file_id,
                language=lang,
                timeout=self.timeout,
            )
        elif file_id.partition(":")[0] in {"addic7ed", "subdl", "podnapisi"}:
            content = await download_provider_subtitle(
                file_id=file_id,
                timeout=self.timeout,
                referer=referer,
            )
        else:
            if not file_id.isdigit():
                raise ValueError("Unsupported subtitle provider result")
            if not self.api_key:
                raise ValueError("OpenSubtitles API key is not configured in Settings")
            async with httpx.AsyncClient(timeout=self.timeout, follow_redirects=True) as client:
                dl_resp = await client.post(
                    f"{OPENSUBTITLES_API}/download",
                    json={"file_id": int(file_id) if file_id.isdigit() else file_id},
                    headers=self._os_headers(),
                )
                dl_resp.raise_for_status()
                link = dl_resp.json().get("link")
                if not link:
                    raise ValueError("OpenSubtitles did not return a download link")

                sub_resp = await client.get(link)
                sub_resp.raise_for_status()
                content = sub_resp.content

        ext = ".vtt" if content.lstrip().startswith(b"WEBVTT") else ".srt"
        target = video_path.with_name(f"{video_path.stem}.{lang}{ext}")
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


async def _resolve_media_video_and_meta(
    session: AsyncSession, *, media_type: str, media_id: int
) -> tuple[Path | None, Path | None, dict[str, Any], list[str]]:
    default_prof = (
        await session.execute(select(SubtitleProfile).order_by(SubtitleProfile.id.asc()).limit(1))
    ).scalar_one_or_none()
    fallback_langs = list(default_prof.languages) if default_prof and default_prof.languages else ["en"]

    if media_type == "movie":
        movie = await session.get(Movie, media_id)
        if not movie:
            return None, None, {}, fallback_langs
        prof = (
            await session.get(SubtitleProfile, movie.subtitle_profile_id)
            if movie.subtitle_profile_id
            else None
        )
        prefs = list(prof.languages) if prof and prof.languages else fallback_langs
        meta = {
            "query": movie.title,
            "imdb_id": movie.imdb_id,
            "tmdb_id": movie.tmdb_id,
            "season_number": None,
            "episode_number": None,
        }
        if movie.has_file and movie.file_path:
            p = find_largest_video(Path(movie.file_path))
            if p:
                return p, p.parent, meta, prefs
        q_rows = (
            await session.execute(
                select(DownloadQueueItem)
                .where(DownloadQueueItem.movie_id == movie.id)
                .order_by(DownloadQueueItem.created_at.desc())
            )
        ).scalars().all()
        for q in q_rows:
            if q.save_path:
                sp = Path(q.save_path)
                p = find_largest_video(sp)
                if p:
                    return p, sp if sp.is_dir() else p.parent, meta, prefs
        return None, None, meta, prefs

    ep = await session.get(Episode, media_id)
    if not ep:
        return None, None, {}, fallback_langs
    series = await session.get(Series, ep.series_id)
    prof = (
        await session.get(SubtitleProfile, series.subtitle_profile_id)
        if series and series.subtitle_profile_id
        else None
    )
    prefs = list(prof.languages) if prof and prof.languages else fallback_langs
    meta = {
        "query": series.title if series else ep.title,
        "imdb_id": series.imdb_id if series else None,
        "tmdb_id": series.tmdb_id if series else None,
        "season_number": ep.season_number,
        "episode_number": ep.episode_number,
    }
    if ep.has_file and ep.file_path:
        p = find_largest_video(Path(ep.file_path))
        if p:
            return p, p.parent, meta, prefs
    q_rows = (
        await session.execute(
            select(DownloadQueueItem)
            .where(DownloadQueueItem.episode_id == ep.id)
            .order_by(DownloadQueueItem.created_at.desc())
        )
    ).scalars().all()
    for q in q_rows:
        if q.save_path:
            sp = Path(q.save_path)
            p = find_largest_video(sp)
            if p:
                return p, sp if sp.is_dir() else p.parent, meta, prefs
    return None, None, meta, prefs


async def ensure_subtitles_for_media(
    session: AsyncSession,
    *,
    media_type: str,
    media_id: int,
    language: str | None = None,
) -> dict[str, Any]:
    """Use torrent-folder/local subtitles if present; otherwise search online (Addic7ed/OpenSubtitles)."""
    video_path, search_root, meta, prefs = await _resolve_media_video_and_meta(
        session, media_type=media_type, media_id=media_id
    )
    if not video_path:
        return {
            "source": "none",
            "provider": None,
            "sync_matched": False,
            "preferred_languages": prefs,
            "tracks": [],
        }

    local_tracks = find_sidecar_subtitle_files(video_path, search_root=search_root)
    wanted_lang = normalize_language_code(language) if language else None
    if wanted_lang == "und":
        wanted_lang = None

    if local_tracks:
        if not wanted_lang or any(t["language"] == wanted_lang for t in local_tracks):
            return {
                "source": "local",
                "provider": "torrent-folder",
                "sync_matched": True,
                "preferred_languages": prefs,
                "tracks": local_tracks,
            }

    effective = await get_effective_settings(session)
    svc = SubtitleService(
        api_key=str(effective.get("opensubtitles_api_key") or ""),
        subdl_api_key=str(effective.get("subdl_api_key") or ""),
    )
    search_langs = [wanted_lang] if wanted_lang else prefs
    candidates = await svc.search(
        query=str(meta.get("query") or video_path.stem),
        languages=search_langs,
        imdb_id=meta.get("imdb_id"),
        tmdb_id=meta.get("tmdb_id"),
        season_number=meta.get("season_number"),
        episode_number=meta.get("episode_number"),
        video_name=video_path.name,
        video_path=video_path,
    )
    if not candidates:
        return {
            "source": "none",
            "provider": None,
            "sync_matched": False,
            "preferred_languages": prefs,
            "tracks": local_tracks,
        }

    chosen: SubtitleSearchResult | None = None
    saved: Path | None = None
    for candidate in candidates[:5]:
        try:
            saved = await svc.download_to_sidecar(
                file_id=candidate.file_id,
                video_path=video_path,
                language=candidate.language or (wanted_lang or prefs[0]),
                referer=candidate.referer,
            )
            chosen = candidate
            break
        except (httpx.HTTPError, ValueError, OSError) as exc:
            logger.warning(
                "Subtitle download failed for %s (%s): %s",
                candidate.provider,
                type(exc).__name__,
                exc,
            )
    if not chosen or not saved:
        return {
            "source": "none",
            "provider": None,
            "sync_matched": False,
            "preferred_languages": prefs,
            "tracks": local_tracks,
        }

    await record_downloaded_subtitle(
        session,
        media_type=media_type,
        media_id=media_id,
        language=chosen.language or (wanted_lang or prefs[0]),
        subtitle_path=saved,
        video_path=video_path,
    )
    updated_tracks = find_sidecar_subtitle_files(video_path, search_root=search_root)
    return {
        "source": "online",
        "provider": chosen.provider,
        "sync_matched": chosen.sync_matched,
        "preferred_languages": prefs,
        "tracks": updated_tracks,
    }
