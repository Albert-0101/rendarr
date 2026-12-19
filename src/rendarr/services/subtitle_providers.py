"""Adapters for additional online subtitle providers."""

from __future__ import annotations

import asyncio
import html
import re
import struct
import zipfile
from io import BytesIO
from pathlib import Path
from urllib.parse import urljoin, urlsplit

import httpx

from rendarr.schemas import SubtitleSearchResult
from rendarr.services.importer import normalize_language_code

SUBDL_API = "https://api.subdl.com/api/v1/subtitles"
PODNAPISI_BASE = "https://www.podnapisi.net"
SUBDB_API = "http://api.thesubdb.com/"

_PROVIDER_HOSTS = {
    "addic7ed": {"addic7ed.com", "www.addic7ed.com"},
    "subdl": {"subdl.com", "www.subdl.com", "dl.subdl.com"},
    "podnapisi": {"podnapisi.net", "www.podnapisi.net", "dl.podnapisi.net"},
}
_SUBTITLE_EXTENSIONS = {".srt", ".vtt", ".ass", ".ssa"}
_MAX_SUBTITLE_SIZE = 25 * 1024 * 1024
_PODNAPISI_LANGUAGE_CODES = {
    "en": "eng",
    "es": "spa",
    "fr": "fre",
    "de": "ger",
    "it": "ita",
    "pt": "por",
    "zh": "chi",
    "ja": "jpn",
    "ko": "kor",
    "ru": "rus",
}


def _normalize_result_language(raw: object) -> str:
    return normalize_language_code(str(raw or ""))


def _wanted_languages(languages: list[str]) -> set[str]:
    return {normalize_language_code(language) for language in languages}


def _valid_download_url(provider: str, url: str) -> str:
    parsed = urlsplit(url)
    if (
        parsed.scheme != "https"
        or parsed.hostname not in _PROVIDER_HOSTS[provider]
        or parsed.port not in (None, 443)
        or parsed.username
        or parsed.password
    ):
        raise ValueError(f"Invalid {provider} subtitle download URL")
    return url


async def search_subdl(
    *,
    api_key: str,
    query: str,
    languages: list[str],
    imdb_id: str | None = None,
    tmdb_id: int | None = None,
    season_number: int | None = None,
    episode_number: int | None = None,
    timeout: float = 15.0,
) -> list[SubtitleSearchResult]:
    """Search SubDL's subtitle API (requires a SubDL API key)."""
    if not api_key.strip():
        return []

    params: dict[str, object] = {
        "api_key": api_key.strip(),
        "languages": ",".join(language.upper() for language in (languages or ["en"])),
    }
    if imdb_id:
        params["imdb_id"] = imdb_id
    if tmdb_id:
        params["tmdb_id"] = tmdb_id
    if query:
        params["film_name"] = query
    if season_number is not None:
        params["season_number"] = season_number
    if episode_number is not None:
        params["episode_number"] = episode_number

    async with httpx.AsyncClient(timeout=timeout, follow_redirects=True) as client:
        response = await client.get(SUBDL_API, params=params)
        response.raise_for_status()
        rows = response.json().get("subtitles", [])

    wanted = _wanted_languages(languages)
    results: list[SubtitleSearchResult] = []
    for row in rows[:20]:
        raw_url = row.get("url") or row.get("download_url")
        if not raw_url:
            continue
        url = urljoin("https://subdl.com", str(raw_url))
        try:
            url = _valid_download_url("subdl", url)
        except ValueError:
            continue
        language = _normalize_result_language(row.get("language") or row.get("lang"))
        if language == "und":
            continue
        if wanted and language not in wanted:
            continue
        results.append(
            SubtitleSearchResult(
                provider="subdl",
                file_id=f"subdl:{url}",
                language=language,
                release_name=str(row.get("release_name") or row.get("name") or query),
                download_count=int(row.get("downloads") or row.get("download_count") or 0),
                hearing_impaired=bool(row.get("hi") or row.get("hearing_impaired")),
                forced=bool(row.get("forced", False)),
                score=float(row.get("rating") or 0.0),
                download_url=url,
            )
        )
    return results


def _strip_html(raw: str) -> str:
    return html.unescape(re.sub(r"<[^>]*>", " ", raw)).strip()


async def search_podnapisi(
    *,
    query: str,
    languages: list[str],
    timeout: float = 15.0,
) -> list[SubtitleSearchResult]:
    """Search Podnapisi's public subtitle listing."""
    if not query.strip():
        return []
    wanted = _wanted_languages(languages)
    params = {
        "keywords": query,
        "language": ",".join(
            _PODNAPISI_LANGUAGE_CODES.get(language, language)
            for language in languages
            if language
        ),
    }
    async with httpx.AsyncClient(timeout=timeout, follow_redirects=True) as client:
        response = await client.get(
            f"{PODNAPISI_BASE}/subtitles/search/advanced",
            params=params,
            headers={"Accept": "text/html", "User-Agent": "Rendarr"},
        )
        response.raise_for_status()
        page_url = str(response.url)
        body = response.text

    results: list[SubtitleSearchResult] = []
    rows = re.findall(r"<tr\b[^>]*>.*?</tr>", body, flags=re.IGNORECASE | re.DOTALL)
    if not rows:
        rows = [body]
    for row in rows:
        links = re.findall(
            r"<a\b([^>]*href=[\"']([^\"']+)[\"'][^>]*)>(.*?)</a>",
            row,
            flags=re.IGNORECASE | re.DOTALL,
        )
        for attrs, href, label in links:
            if not re.search(r"download|subtitle", f"{attrs} {label}", flags=re.IGNORECASE):
                continue
            if not re.search(r"/download(?:/|$)|download=", href, flags=re.IGNORECASE):
                continue
            try:
                url = _valid_download_url("podnapisi", urljoin(page_url, html.unescape(href)))
            except ValueError:
                continue
            lang_match = re.search(
                r"(?:data-language|lang)=[\"']([^\"']+)[\"']",
                row,
                flags=re.IGNORECASE,
            )
            language = _normalize_result_language(lang_match.group(1) if lang_match else "")
            if language == "und":
                continue
            if wanted and language not in wanted:
                continue
            row_text = _strip_html(row)
            download_match = re.search(r"([\d,]+)\s+downloads?", row_text, flags=re.IGNORECASE)
            results.append(
                SubtitleSearchResult(
                    provider="podnapisi",
                    file_id=f"podnapisi:{url}",
                    language=language,
                    release_name=row_text[:300] or query,
                    download_count=int(download_match.group(1).replace(",", "")) if download_match else 0,
                    download_url=url,
                    referer=page_url,
                )
            )
            break
        if len(results) >= 20:
            break
    return results


def _subdb_hash(video_path: Path) -> str | None:
    size = video_path.stat().st_size
    if size < 128 * 1024:
        return None
    with video_path.open("rb") as video_file:
        first = video_file.read(64 * 1024)
        video_file.seek(-64 * 1024, 2)
        last = video_file.read(64 * 1024)
    if len(first) != 64 * 1024 or len(last) != 64 * 1024:
        return None
    value = size
    for data in (first, last):
        for offset in range(0, len(data), 8):
            value += struct.unpack_from("<Q", data, offset)[0]
    return f"{value & 0xFFFFFFFFFFFFFFFF:016x}"


async def search_subdb(
    *,
    query: str,
    languages: list[str],
    video_path: Path | None,
    timeout: float = 15.0,
) -> list[SubtitleSearchResult]:
    """Search SubDB by the first/last 64 KiB video hash."""
    if video_path is None or not video_path.is_file():
        return []
    video_hash = await asyncio.to_thread(_subdb_hash, video_path)
    if not video_hash:
        return []
    params = {
        "action": "search",
        "hash": video_hash,
        "language": ",".join(languages or ["en"]),
    }
    headers = {"User-Agent": "SubDB/1.0 (Rendarr/0.1.0)"}
    async with httpx.AsyncClient(timeout=timeout) as client:
        response = await client.get(SUBDB_API, params=params, headers=headers)
        if response.status_code == 404:
            return []
        response.raise_for_status()

    wanted = _wanted_languages(languages)
    available = {language.strip() for language in response.text.split(",") if language.strip()}
    results: list[SubtitleSearchResult] = []
    for language_code in sorted(available):
        language = _normalize_result_language(language_code)
        if language == "und":
            continue
        if wanted and language not in wanted:
            continue
        results.append(
            SubtitleSearchResult(
                provider="subdb",
                file_id=f"subdb:{video_hash}",
                language=language,
                release_name=query,
            )
        )
    return results


async def download_subdb_subtitle(
    *,
    file_id: str,
    language: str,
    timeout: float = 15.0,
) -> bytes:
    """Download a SubDB subtitle by validated hash and language."""
    provider, separator, video_hash = file_id.partition(":")
    if (
        provider != "subdb"
        or not separator
        or not re.fullmatch(r"[0-9a-fA-F]{16}", video_hash)
    ):
        raise ValueError("Invalid SubDB subtitle identifier")
    params = {
        "action": "download",
        "hash": video_hash,
        "language": _normalize_result_language(language),
    }
    headers = {"User-Agent": "SubDB/1.0 (Rendarr/0.1.0)"}
    async with httpx.AsyncClient(timeout=timeout) as client:
        response = await client.get(SUBDB_API, params=params, headers=headers)
        if response.status_code == 404:
            return []
        response.raise_for_status()
    content = response.content
    if b"-->" not in content:
        raise ValueError("SubDB did not return a valid subtitle file")
    return content


def _extract_subtitle_content(content: bytes) -> bytes:
    if content.startswith(b"PK\x03\x04"):
        try:
            with zipfile.ZipFile(BytesIO(content)) as archive:
                members = [
                    member
                    for member in archive.infolist()
                    if _path_suffix(member.filename) in _SUBTITLE_EXTENSIONS
                    and not member.is_dir()
                    and member.file_size <= _MAX_SUBTITLE_SIZE
                ]
                if not members:
                    raise ValueError("Subtitle archive contains no supported subtitle file")
                return archive.read(members[0])
        except zipfile.BadZipFile as exc:
            raise ValueError("Subtitle archive is invalid or corrupted") from exc
    return content


def _path_suffix(filename: str) -> str:
    basename = filename.replace("\\", "/").rsplit("/", 1)[-1]
    return f".{basename.rsplit('.', 1)[-1].lower()}" if "." in basename else ""


async def download_provider_subtitle(
    *,
    file_id: str,
    timeout: float = 15.0,
    referer: str | None = None,
) -> bytes:
    """Download a provider result, allowing only known HTTPS provider hosts."""
    provider, separator, raw_url = file_id.partition(":")
    if not separator or provider not in _PROVIDER_HOSTS or provider == "opensubtitles":
        raise ValueError("Unsupported subtitle provider")
    current_url = _valid_download_url(provider, raw_url)
    headers = {"User-Agent": "Rendarr", "Referer": referer or current_url}
    async with httpx.AsyncClient(timeout=timeout, follow_redirects=False) as client:
        for _ in range(6):
            response = await client.get(current_url, headers=headers)
            if response.status_code in {301, 302, 303, 307, 308}:
                location = response.headers.get("location")
                if not location:
                    raise ValueError("Subtitle provider returned an invalid redirect")
                current_url = _valid_download_url(provider, urljoin(current_url, location))
                continue
            response.raise_for_status()
            content = response.content
            if "text/html" in response.headers.get("content-type", "").lower():
                match = re.search(
                    r"<a\b(?=[^>]*href=[\"']([^\"']+)[\"'])([^>]*)>(.*?)</a>",
                    response.text,
                    flags=re.IGNORECASE,
                )
                if not match or not re.search(
                    r"download|subtitle",
                    f"{match.group(2)} {match.group(3)}",
                    flags=re.IGNORECASE,
                ):
                    raise ValueError(f"{provider} did not return a subtitle file")
                current_url = _valid_download_url(
                    provider,
                    urljoin(current_url, html.unescape(match.group(1))),
                )
                continue
            content = _extract_subtitle_content(content)
            if len(content) > _MAX_SUBTITLE_SIZE:
                raise ValueError("Subtitle file exceeds the maximum supported size")
            is_subtitle = (
                content.lstrip().startswith(b"WEBVTT")
                or b"-->" in content
                or b"[Script Info]" in content
            )
            if not is_subtitle:
                raise ValueError(f"{provider} returned an invalid subtitle file")
            return content
    raise ValueError("Subtitle provider exceeded the redirect limit")
