"""Unified Torznab/Newznab indexer client, XML parser, and search coordinator."""

from __future__ import annotations

import asyncio
import re
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from html.parser import HTMLParser
from typing import Any
from urllib.parse import quote_plus, urljoin

import httpx

from rendarr.models import Indexer, QualityProfile
from rendarr.schemas import ReleaseResult
from rendarr.services.release_parser import parse_release_title, score_release
from rendarr.services.torrent_engine import DEFAULT_TRACKERS

DEFAULT_HTTP_HEADERS: dict[str, str] = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
    ),
    "Accept": "application/json, application/xml, text/xml, text/html;q=0.9, */*;q=0.8",
}

PROTOCOL_FALLBACK_URLS: dict[str, list[str]] = {
    "yts": [
        "https://yts.bz/api/v2",
        "https://movies-api.accel.li/api/v2",
        "https://yts.mx/api/v2",
    ],
    "eztv": [
        "https://eztvx.to/api",
        "https://eztv.re/api",
    ],
}


def _candidate_base_urls(protocol: str, configured_url: str) -> list[str]:
    """Return the configured base URL followed by any unique fallback mirrors for the protocol."""
    primary = configured_url.rstrip("/")
    candidates = [primary]
    for mirror in PROTOCOL_FALLBACK_URLS.get(protocol, []):
        clean = mirror.rstrip("/")
        if clean not in candidates:
            candidates.append(clean)
    return candidates


def _format_exc(exc: Exception) -> str:
    return str(exc) or type(exc).__name__


def _build_magnet_uri(info_hash: str, title: str) -> str:
    trackers = "".join(f"&tr={quote_plus(tr)}" for tr in DEFAULT_TRACKERS[:4])
    return f"magnet:?xt=urn:btih:{info_hash}&dn={quote_plus(title)}{trackers}"


def _first_http_url(*candidates: str | None, exclude: str | None = None) -> str | None:
    """Return the first HTTP(S) URL candidate that differs from exclude."""
    excluded = (exclude or "").strip()
    for cand in candidates:
        val = (cand or "").strip()
        if val.startswith(("http://", "https://")) and val != excluded:
            return val
    return None


def _local_name(tag: str) -> str:
    return tag.split("}", 1)[-1].lower()


def _parse_human_size(text: str) -> int:
    match = re.search(r"([\d.,]+)\s*(B|KB|MB|GB|TB)", text.strip(), re.IGNORECASE)
    if not match:
        return 0
    num = float(match.group(1).replace(",", ""))
    unit = match.group(2).upper()
    multipliers = {"B": 1, "KB": 1024, "MB": 1024**2, "GB": 1024**3, "TB": 1024**4}
    return int(num * multipliers.get(unit, 1))


def _raise_if_anti_bot_challenge(resp: httpx.Response, indexer_name: str) -> None:
    body = resp.text.lower()
    if resp.status_code in {403, 503} or "cf-browser-verification" in body or "just a moment..." in body:
        raise ValueError(
            f"{indexer_name} is gated by an anti-bot challenge (HTTP {resp.status_code}); "
            "direct HTTP access is blocked"
        )


class _1337xTableParser(HTMLParser):
    """Extracts torrent rows from a 1337x table-list HTML page."""

    def __init__(self) -> None:
        super().__init__()
        self.rows: list[dict[str, Any]] = []
        self._in_table = False
        self._in_tbody = False
        self._current_row: dict[str, Any] | None = None
        self._cell_kind: str | None = None
        self._in_size_span = False
        self._in_torrent_link = False
        self._buf: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attr_map = dict(attrs)
        classes = set((attr_map.get("class") or "").split())
        if tag == "table" and "table-list" in classes:
            self._in_table = True
            return
        if not self._in_table:
            return
        if tag == "tbody":
            self._in_tbody = True
        elif tag == "tr" and self._in_tbody:
            self._current_row = {"title": "", "href": "", "seeders": 0, "leeches": 0, "size": ""}
        elif tag == "td" and self._current_row is not None:
            self._buf = []
            if "name" in classes or "coll-1" in classes:
                self._cell_kind = "name"
            elif "seeds" in classes or "coll-2" in classes:
                self._cell_kind = "seeds"
            elif "leeches" in classes or "coll-3" in classes:
                self._cell_kind = "leeches"
            elif "size" in classes or "coll-4" in classes:
                self._cell_kind = "size"
            else:
                self._cell_kind = None
        elif tag == "span" and self._cell_kind == "size":
            self._in_size_span = True
        elif tag == "a" and self._cell_kind == "name" and self._current_row is not None:
            href = attr_map.get("href") or ""
            if "/torrent/" in href:
                self._current_row["href"] = href
                self._in_torrent_link = True
                self._buf = []

    def handle_endtag(self, tag: str) -> None:
        if tag == "table" and self._in_table:
            self._in_table = False
            self._in_tbody = False
        elif tag == "tbody" and self._in_table:
            self._in_tbody = False
        elif tag == "span" and self._in_size_span:
            self._in_size_span = False
        elif tag == "a" and self._in_torrent_link and self._current_row is not None:
            self._current_row["title"] = "".join(self._buf).strip()
            self._in_torrent_link = False
            self._buf = []
        elif tag == "td" and self._current_row is not None and self._cell_kind is not None:
            text = "".join(self._buf).strip()
            if self._cell_kind == "seeds" and text.isdigit():
                self._current_row["seeders"] = int(text)
            elif self._cell_kind == "leeches" and text.isdigit():
                self._current_row["leeches"] = int(text)
            elif self._cell_kind == "size":
                self._current_row["size"] = text
            self._cell_kind = None
            self._buf = []
        elif tag == "tr" and self._current_row is not None:
            if self._current_row["title"] and self._current_row["href"]:
                self.rows.append(self._current_row)
            self._current_row = None

    def handle_data(self, data: str) -> None:
        if self._current_row is None:
            return
        if self._in_torrent_link or (
            self._cell_kind in {"seeds", "leeches", "size"} and not self._in_size_span
        ):
            self._buf.append(data)


def _build_release_result(
    *,
    indexer_id: int,
    indexer_name: str,
    protocol: str,
    title: str,
    guid: str,
    download_url: str,
    info_url: str | None = None,
    info_hash: str | None = None,
    size_bytes: int = 0,
    seeders: int = 0,
    peers: int = 0,
    publish_date: str | None = None,
    quality_profile: QualityProfile | None = None,
    min_seeders: int = 0,
) -> ReleaseResult:
    allowed = quality_profile.allowed_qualities if quality_profile else None
    cutoff = quality_profile.cutoff if quality_profile else "720p"
    min_mb = quality_profile.min_size_mb if quality_profile else 0
    max_mb = quality_profile.max_size_mb if quality_profile else 1_000_000
    target_mb = 1024 if cutoff.lower() == "720p" else None

    parsed = parse_release_title(title)
    accepted, score, reasons = score_release(
        parsed,
        allowed_qualities=allowed,
        cutoff=cutoff,
        min_size_mb=min_mb,
        max_size_mb=max_mb,
        min_seeders=min_seeders,
        size_bytes=size_bytes,
        seeders=seeders,
        target_size_mb=target_mb,
    )
    return ReleaseResult(
        indexer_id=indexer_id,
        indexer_name=indexer_name,
        protocol=protocol,
        title=title,
        guid=guid,
        download_url=download_url,
        info_url=info_url,
        info_hash=info_hash,
        size_bytes=size_bytes,
        seeders=seeders,
        peers=peers,
        publish_date=publish_date,
        quality=parsed.quality,
        resolution=parsed.resolution,
        source=parsed.source,
        codec=parsed.codec,
        release_group=parsed.release_group,
        score=score,
        accepted=accepted,
        rejection_reasons=reasons,
    )


def rescore_releases(
    releases: list[ReleaseResult],
    quality_profile: QualityProfile | None,
    *,
    min_seeders_by_indexer: dict[int, int] | None = None,
) -> list[ReleaseResult]:
    """Re-score an existing list of releases against a different quality profile."""
    rescored = [
        _build_release_result(
            indexer_id=r.indexer_id,
            indexer_name=r.indexer_name,
            protocol=r.protocol,
            title=r.title,
            guid=r.guid,
            download_url=r.download_url,
            info_url=r.info_url,
            info_hash=r.info_hash,
            size_bytes=r.size_bytes,
            seeders=r.seeders,
            peers=r.peers,
            publish_date=r.publish_date,
            quality_profile=quality_profile,
            min_seeders=(min_seeders_by_indexer or {}).get(r.indexer_id, 0),
        )
        for r in releases
    ]
    rescored.sort(key=lambda r: (r.accepted, r.score, r.seeders), reverse=True)
    return rescored


def parse_torznab_xml(
    xml_text: str,
    *,
    indexer_id: int,
    indexer_name: str,
    protocol: str = "torznab",
    quality_profile: QualityProfile | None = None,
    min_seeders: int = 0,
) -> list[ReleaseResult]:
    """Parse Torznab/Newznab RSS XML feed into scored ReleaseResult objects."""
    root = ET.fromstring(xml_text)
    items = root.findall(".//item")
    results: list[ReleaseResult] = []

    for item in items:
        title = (item.findtext("title") or "").strip()
        if not title:
            continue
        guid = (item.findtext("guid") or title).strip()
        raw_link = (item.findtext("link") or "").strip()
        comments = (item.findtext("comments") or "").strip()
        link = raw_link
        pub_date = (item.findtext("pubDate") or "").strip() or None

        enclosure = item.find("enclosure")
        if enclosure is not None and enclosure.attrib.get("url"):
            link = enclosure.attrib["url"]

        attrs: dict[str, str] = {}
        for child in item:
            if _local_name(child.tag) == "attr":
                k = (child.attrib.get("name") or "").lower()
                v = child.attrib.get("value") or ""
                if k:
                    attrs[k] = v

        size_bytes = 0
        if "size" in attrs and attrs["size"].isdigit():
            size_bytes = int(attrs["size"])
        elif enclosure is not None and (enclosure.attrib.get("length") or "").isdigit():
            size_bytes = int(enclosure.attrib["length"])
        elif (item.findtext("size") or "").isdigit():
            size_bytes = int(item.findtext("size") or "0")

        seeders = int(attrs["seeders"]) if attrs.get("seeders", "").isdigit() else 0
        peers = int(attrs["peers"]) if attrs.get("peers", "").isdigit() else seeders
        info_hash = attrs.get("infohash") or None
        download_url = attrs.get("magneturl") or link
        info_url = _first_http_url(comments, guid, raw_link, exclude=download_url)

        results.append(
            _build_release_result(
                indexer_id=indexer_id,
                indexer_name=indexer_name,
                protocol=protocol,
                title=title,
                guid=guid,
                download_url=download_url,
                info_url=info_url,
                info_hash=info_hash,
                size_bytes=size_bytes,
                seeders=seeders,
                peers=peers,
                publish_date=pub_date,
                quality_profile=quality_profile,
                min_seeders=min_seeders,
            )
        )

    results.sort(key=lambda r: (r.accepted, r.score, r.seeders), reverse=True)
    return results


def _build_api_url(base_url: str) -> str:
    clean = base_url.rstrip("/")
    return clean if clean.endswith("/api") else f"{clean}/api"


class IndexerService:
    """Async client for testing, searching, and RSS-polling Torznab/Newznab and public indexers."""

    def __init__(self, timeout: float = 15.0) -> None:
        self.timeout = timeout

    def _client(self, *, follow_redirects: bool = True) -> httpx.AsyncClient:
        return httpx.AsyncClient(
            timeout=self.timeout,
            headers=DEFAULT_HTTP_HEADERS,
            follow_redirects=follow_redirects,
        )

    async def _get_with_mirrors(
        self,
        protocol: str,
        configured_url: str,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        indexer_name: str = "",
    ) -> httpx.Response:
        """GET a path across the configured base URL and any protocol fallback mirrors."""
        candidates = _candidate_base_urls(protocol, configured_url)
        last_exc: Exception | None = None
        async with self._client(follow_redirects=True) as client:
            for base in candidates:
                url = f"{base}{path}" if path else base
                try:
                    resp = await client.get(url, params=params)
                    if indexer_name:
                        _raise_if_anti_bot_challenge(resp, indexer_name)
                    resp.raise_for_status()
                    return resp
                except (httpx.RequestError, httpx.HTTPStatusError, ValueError) as exc:
                    last_exc = exc
                    continue
        assert last_exc is not None
        raise last_exc

    async def test_indexer(self, indexer: Indexer) -> dict[str, Any]:
        """Verify connectivity and capabilities for the indexer's protocol."""
        proto = (indexer.protocol or "torznab").lower()
        base = indexer.base_url.rstrip("/")
        if proto == "yts":
            resp = await self._get_with_mirrors(
                proto,
                base,
                "/list_movies.json",
                params={"limit": 1},
                indexer_name=indexer.name,
            )
            data = resp.json()
            if data.get("status") != "ok":
                raise ValueError(data.get("status_message") or "YTS API error")
            return {"ok": True, "server_title": "YTS Movies API", "category_count": 1}

        if proto == "eztv":
            resp = await self._get_with_mirrors(
                proto,
                base,
                "/get-torrents",
                params={"limit": 1, "page": 1},
                indexer_name=indexer.name,
            )
            data = resp.json()
            if "torrents" not in data:
                raise ValueError("Unexpected EZTV API response")
            return {"ok": True, "server_title": "EZTV API", "category_count": 1}

        if proto == "apibay":
            async with self._client() as client:
                resp = await client.get(f"{base}/precompiled/data_top100_recent.json")
                _raise_if_anti_bot_challenge(resp, indexer.name)
                resp.raise_for_status()
                data = resp.json()
            if not isinstance(data, list):
                raise ValueError("Unexpected APIBay response")
            return {"ok": True, "server_title": "APIBay", "category_count": 2}

        if proto == "1337x":
            async with self._client() as client:
                resp = await client.get(f"{base}/trending")
                _raise_if_anti_bot_challenge(resp, indexer.name)
                resp.raise_for_status()
            if "table-list" not in resp.text:
                raise ValueError("Unexpected 1337x HTML response")
            return {"ok": True, "server_title": "1337x", "category_count": 2}

        if proto in {"nyaa", "subsplease"}:
            rss_url = f"{base}/?page=rss" if proto == "nyaa" and "page=rss" not in base else base
            async with self._client() as client:
                resp = await client.get(rss_url)
                _raise_if_anti_bot_challenge(resp, indexer.name)
                resp.raise_for_status()
                root = ET.fromstring(resp.text)
            return {
                "ok": True,
                "server_title": "Nyaa" if proto == "nyaa" else "SubsPlease",
                "category_count": len(root.findall(".//item")),
            }

        if proto == "animetosho":
            async with self._client() as client:
                resp = await client.get(base, params={"t": "1"})
                _raise_if_anti_bot_challenge(resp, indexer.name)
                resp.raise_for_status()
                data = resp.json()
            if not isinstance(data, (list, dict)):
                raise ValueError("Unexpected AnimeTosho JSON response")
            return {"ok": True, "server_title": "AnimeTosho", "category_count": 1}

        if proto == "solidtorrents":
            async with self._client() as client:
                resp = await client.get(f"{base}/search", params={"q": "ubuntu", "category": "all"})
                _raise_if_anti_bot_challenge(resp, indexer.name)
                resp.raise_for_status()
                data = resp.json()
            if not isinstance(data, dict):
                raise ValueError("Unexpected SolidTorrents JSON response")
            return {"ok": True, "server_title": "SolidTorrents", "category_count": 2}

        if proto == "bitsearch":
            async with self._client() as client:
                resp = await client.get(f"{base}/search", params={"q": "ubuntu"})
                _raise_if_anti_bot_challenge(resp, indexer.name)
                resp.raise_for_status()
                data = resp.json()
            if not isinstance(data, dict):
                raise ValueError("Unexpected Bitsearch JSON response")
            return {"ok": True, "server_title": "Bitsearch", "category_count": 2}

        if proto == "knaben":
            async with self._client() as client:
                resp = await client.post(
                    base,
                    json={"query": "ubuntu", "size": 1, "hide_unsafe": True},
                )
                _raise_if_anti_bot_challenge(resp, indexer.name)
                resp.raise_for_status()
                data = resp.json()
            if not isinstance(data, dict) or not isinstance(data.get("hits"), list):
                raise ValueError("Unexpected Knaben JSON response")
            return {"ok": True, "server_title": "Knaben API", "category_count": 2}

        if proto == "torrentscsv":
            async with self._client() as client:
                resp = await client.get(base, params={"q": "ubuntu", "size": 1})
                _raise_if_anti_bot_challenge(resp, indexer.name)
                resp.raise_for_status()
                data = resp.json()
            if not isinstance(data, dict) or not isinstance(data.get("torrents"), list):
                raise ValueError("Unexpected Torrents-CSV JSON response")
            return {"ok": True, "server_title": "Torrents-CSV", "category_count": 2}

        if proto == "archive":
            async with self._client() as client:
                resp = await client.get(
                    base,
                    params={"q": "mediatype:(movies)", "rows": 1, "output": "json"},
                )
                resp.raise_for_status()
                data = resp.json()
            if "response" not in data:
                raise ValueError("Unexpected Internet Archive response")
            return {"ok": True, "server_title": "Internet Archive", "category_count": 1}

        params = {"t": "caps"}
        if indexer.api_key:
            params["apikey"] = indexer.api_key

        url = _build_api_url(indexer.base_url)
        async with self._client() as client:
            resp = await client.get(url, params=params)
            resp.raise_for_status()
            root = ET.fromstring(resp.text)

        if _local_name(root.tag) == "error":
            desc = root.attrib.get("description") or "Indexer returned an API error"
            raise ValueError(desc)

        server = root.find("server")
        title = server.attrib.get("title") if server is not None else indexer.name
        categories = [
            {"id": c.attrib.get("id"), "name": c.attrib.get("name")}
            for c in root.findall(".//category")
            if c.attrib.get("id")
        ]
        return {"ok": True, "server_title": title, "category_count": len(categories)}

    async def search_indexer(
        self,
        indexer: Indexer,
        *,
        query: str = "",
        search_type: str = "search",
        season: int | None = None,
        episode: int | None = None,
        imdb_id: str | None = None,
        tmdb_id: int | None = None,
        quality_profile: QualityProfile | None = None,
    ) -> list[ReleaseResult]:
        """Run a single query against a Torznab/Newznab or public JSON indexer."""
        proto = (indexer.protocol or "torznab").lower()
        if proto == "yts":
            return await self._search_yts(indexer, query, search_type, quality_profile)
        if proto == "eztv":
            return await self._search_eztv(indexer, query, search_type, imdb_id, quality_profile)
        if proto == "apibay":
            return await self._search_apibay(indexer, query, quality_profile)
        if proto == "1337x":
            return await self._search_1337x(indexer, query, search_type, quality_profile)
        if proto in {"nyaa", "subsplease"}:
            return await self._search_nyaa_rss(indexer, query, proto, quality_profile)
        if proto == "animetosho":
            return await self._search_animetosho(indexer, query, quality_profile)
        if proto == "solidtorrents":
            return await self._search_solidtorrents(indexer, query, quality_profile)
        if proto == "bitsearch":
            return await self._search_bitsearch(indexer, query, search_type, quality_profile)
        if proto == "knaben":
            return await self._search_knaben(indexer, query, search_type, quality_profile)
        if proto == "torrentscsv":
            return await self._search_torrentscsv(indexer, query, quality_profile)
        if proto == "archive":
            return await self._search_archive(indexer, query, quality_profile)

        params: dict[str, Any] = {"t": search_type}
        if indexer.api_key:
            params["apikey"] = indexer.api_key
        if query:
            params["q"] = query
        if indexer.categories:
            params["cat"] = ",".join(str(c) for c in indexer.categories)
        if season is not None:
            params["season"] = season
        if episode is not None:
            params["ep"] = episode
        if imdb_id:
            params["imdbid"] = imdb_id.lstrip("t")
        if tmdb_id:
            params["tmdbid"] = tmdb_id

        url = _build_api_url(indexer.base_url)
        async with self._client() as client:
            resp = await client.get(url, params=params)
            resp.raise_for_status()
            indexer.last_sync_at = datetime.now(timezone.utc)
            indexer.last_error = None
            return parse_torznab_xml(
                resp.text,
                indexer_id=indexer.id,
                indexer_name=indexer.name,
                protocol=indexer.protocol,
                quality_profile=quality_profile,
                min_seeders=indexer.min_seeders,
            )

    async def _search_yts(
        self,
        indexer: Indexer,
        query: str,
        search_type: str,
        quality_profile: QualityProfile | None,
    ) -> list[ReleaseResult]:
        if search_type == "tvsearch":
            return []
        params: dict[str, Any] = {"limit": 20}
        if query.strip():
            params["query_term"] = query.strip()
        resp = await self._get_with_mirrors(
            "yts",
            indexer.base_url,
            "/list_movies.json",
            params=params,
            indexer_name=indexer.name,
        )
        data = resp.json()

        indexer.last_sync_at = datetime.now(timezone.utc)
        indexer.last_error = None
        movies = (data.get("data") or {}).get("movies") or []
        results: list[ReleaseResult] = []
        for movie in movies:
            base_title = movie.get("title_long") or movie.get("title") or "Movie"
            for t in movie.get("torrents") or []:
                info_hash = (t.get("hash") or "").strip()
                if not info_hash:
                    continue
                quality = t.get("quality") or ""
                source_type = t.get("type") or ""
                rel_title = " ".join(part for part in [base_title, quality, source_type] if part)
                rel_title = f"{rel_title}-YTS"
                magnet = _build_magnet_uri(info_hash, rel_title)
                info_url = _first_http_url(t.get("url"), movie.get("url"))
                results.append(
                    _build_release_result(
                        indexer_id=indexer.id,
                        indexer_name=indexer.name,
                        protocol=indexer.protocol,
                        title=rel_title,
                        guid=f"yts:{info_hash}",
                        download_url=magnet,
                        info_url=info_url,
                        info_hash=info_hash,
                        size_bytes=int(t.get("size_bytes") or 0),
                        seeders=int(t.get("seeds") or 0),
                        peers=int(t.get("peers") or 0),
                        publish_date=t.get("date_uploaded"),
                        quality_profile=quality_profile,
                        min_seeders=indexer.min_seeders,
                    )
                )
        results.sort(key=lambda r: (r.accepted, r.score, r.seeders), reverse=True)
        return results

    async def _search_eztv(
        self,
        indexer: Indexer,
        query: str,
        search_type: str,
        imdb_id: str | None,
        quality_profile: QualityProfile | None,
    ) -> list[ReleaseResult]:
        if search_type == "movie":
            return []
        params: dict[str, Any] = {"limit": 50, "page": 1}
        if imdb_id:
            params["imdb_id"] = imdb_id.lstrip("t")
        resp = await self._get_with_mirrors(
            "eztv",
            indexer.base_url,
            "/get-torrents",
            params=params,
            indexer_name=indexer.name,
        )
        data = resp.json()

        indexer.last_sync_at = datetime.now(timezone.utc)
        indexer.last_error = None
        tokens = [tok for tok in query.lower().split() if tok]
        results: list[ReleaseResult] = []
        for t in data.get("torrents") or []:
            title = (t.get("title") or t.get("filename") or "").strip()
            if not title:
                continue
            if tokens and not all(tok in title.lower() for tok in tokens):
                continue
            info_hash = (t.get("hash") or "").strip() or None
            dl_url = (t.get("magnet_url") or t.get("torrent_url") or "").strip()
            if not dl_url:
                continue
            raw_size = str(t.get("size_bytes") or "0")
            size_bytes = int(raw_size) if raw_size.isdigit() else 0
            results.append(
                _build_release_result(
                    indexer_id=indexer.id,
                    indexer_name=indexer.name,
                    protocol=indexer.protocol,
                    title=title,
                    guid=f"eztv:{t.get('id') or info_hash or title}",
                    download_url=dl_url,
                    info_url=_first_http_url(t.get("episode_url"), exclude=dl_url),
                    info_hash=info_hash,
                    size_bytes=size_bytes,
                    seeders=int(t.get("seeds") or 0),
                    peers=int(t.get("peers") or 0),
                    quality_profile=quality_profile,
                    min_seeders=indexer.min_seeders,
                )
            )
        results.sort(key=lambda r: (r.accepted, r.score, r.seeders), reverse=True)
        return results

    async def _search_apibay(
        self,
        indexer: Indexer,
        query: str,
        quality_profile: QualityProfile | None,
    ) -> list[ReleaseResult]:
        base = indexer.base_url.rstrip("/")
        async with self._client() as client:
            if query.strip():
                resp = await client.get(f"{base}/q.php", params={"q": query.strip()})
            else:
                resp = await client.get(f"{base}/precompiled/data_top100_recent.json")
            _raise_if_anti_bot_challenge(resp, indexer.name)
            resp.raise_for_status()
            rows = resp.json()

        indexer.last_sync_at = datetime.now(timezone.utc)
        indexer.last_error = None
        if not isinstance(rows, list):
            return []

        results: list[ReleaseResult] = []
        for row in rows[:30]:
            title = (row.get("name") or "").strip()
            info_hash = (row.get("info_hash") or "").strip()
            if not title or str(row.get("id")) == "0" or not info_hash or set(info_hash) == {"0"}:
                continue
            magnet = _build_magnet_uri(info_hash, title)
            raw_size = str(row.get("size") or "0")
            raw_seeds = str(row.get("seeders") or "0")
            raw_peers = str(row.get("leechers") or "0")
            row_id = str(row.get("id") or "").strip()
            info_url = (
                f"https://thepiratebay.org/description.php?id={row_id}"
                if row_id and row_id != "0"
                else None
            )
            results.append(
                _build_release_result(
                    indexer_id=indexer.id,
                    indexer_name=indexer.name,
                    protocol=indexer.protocol,
                    title=title,
                    guid=f"apibay:{row.get('id') or info_hash}",
                    download_url=magnet,
                    info_url=info_url,
                    info_hash=info_hash,
                    size_bytes=int(raw_size) if raw_size.isdigit() else 0,
                    seeders=int(raw_seeds) if raw_seeds.isdigit() else 0,
                    peers=int(raw_peers) if raw_peers.isdigit() else 0,
                    quality_profile=quality_profile,
                    min_seeders=indexer.min_seeders,
                )
            )
        results.sort(key=lambda r: (r.accepted, r.score, r.seeders), reverse=True)
        return results

    async def _search_1337x(
        self,
        indexer: Indexer,
        query: str,
        search_type: str,
        quality_profile: QualityProfile | None,
    ) -> list[ReleaseResult]:
        base = indexer.base_url.rstrip("/")
        clean_q = query.strip()
        if clean_q:
            encoded_q = quote_plus(clean_q)
            if search_type == "movie":
                search_url = f"{base}/category-search/{encoded_q}/Movies/1/"
            elif search_type == "tvsearch":
                search_url = f"{base}/category-search/{encoded_q}/TV/1/"
            else:
                search_url = f"{base}/search/{encoded_q}/1/"
        else:
            search_url = f"{base}/trending"

        async with self._client() as client:
            resp = await client.get(search_url)
            _raise_if_anti_bot_challenge(resp, indexer.name)
            resp.raise_for_status()

            parser = _1337xTableParser()
            parser.feed(resp.text)
            rows = parser.rows[:10]

            async def _fetch_magnet(detail_href: str) -> tuple[str, str | None, str]:
                detail_url = urljoin(f"{base}/", detail_href)
                try:
                    d_resp = await client.get(detail_url)
                    _raise_if_anti_bot_challenge(d_resp, indexer.name)
                    d_resp.raise_for_status()
                except Exception:
                    return "", None, detail_url
                m = re.search(
                    r"(magnet:\?xt=urn:btih:([A-Za-z0-9]+)[^\s\"'<>]*)",
                    d_resp.text,
                    re.IGNORECASE,
                )
                if not m:
                    return "", None, detail_url
                return m.group(1), m.group(2), detail_url

            magnets = await asyncio.gather(*[_fetch_magnet(row["href"]) for row in rows])

        indexer.last_sync_at = datetime.now(timezone.utc)
        indexer.last_error = None
        results: list[ReleaseResult] = []
        for row, (magnet, info_hash, detail_url) in zip(rows, magnets):
            if not magnet:
                continue
            results.append(
                _build_release_result(
                    indexer_id=indexer.id,
                    indexer_name=indexer.name,
                    protocol=indexer.protocol,
                    title=row["title"],
                    guid=f"1337x:{row['href']}",
                    download_url=magnet,
                    info_url=detail_url,
                    info_hash=info_hash,
                    size_bytes=_parse_human_size(row["size"]),
                    seeders=row["seeders"],
                    peers=row["leeches"],
                    quality_profile=quality_profile,
                    min_seeders=indexer.min_seeders,
                )
            )
        results.sort(key=lambda r: (r.accepted, r.score, r.seeders), reverse=True)
        return results

    async def _search_nyaa_rss(
        self,
        indexer: Indexer,
        query: str,
        proto: str,
        quality_profile: QualityProfile | None,
    ) -> list[ReleaseResult]:
        base = indexer.base_url.rstrip("/")
        params: dict[str, Any] = {}
        if proto == "nyaa":
            rss_url = base if "page=rss" in base else f"{base}/"
            if "page=rss" not in base:
                params["page"] = "rss"
            params["c"] = "1_0"
            if query.strip():
                params["q"] = query.strip()
        else:
            rss_url = base

        async with self._client() as client:
            resp = await client.get(rss_url, params=params)
            _raise_if_anti_bot_challenge(resp, indexer.name)
            resp.raise_for_status()

        indexer.last_sync_at = datetime.now(timezone.utc)
        indexer.last_error = None
        root = ET.fromstring(resp.text)
        tokens = [tok for tok in query.lower().split() if tok]
        results: list[ReleaseResult] = []
        for item in root.findall(".//item")[:40]:
            title = (item.findtext("title") or "").strip()
            if not title:
                continue
            if proto == "subsplease" and tokens and not all(tok in title.lower() for tok in tokens):
                continue

            ns_vals: dict[str, str] = {}
            for child in item:
                ns_vals[_local_name(child.tag)] = (child.text or "").strip()

            info_hash = ns_vals.get("infohash") or None
            guid_text = (item.findtext("guid") or "").strip()
            raw_link = (item.findtext("link") or "").strip()
            link = raw_link
            enclosure = item.find("enclosure")
            if enclosure is not None and enclosure.attrib.get("url"):
                link = enclosure.attrib["url"]
            dl_url = _build_magnet_uri(info_hash, title) if info_hash else link
            if not dl_url:
                continue

            info_url = _first_http_url(
                guid_text,
                raw_link if not raw_link.lower().endswith(".torrent") else None,
                exclude=dl_url,
            )
            size_bytes = _parse_human_size(ns_vals.get("size", ""))
            seeders = int(ns_vals["seeders"]) if ns_vals.get("seeders", "").isdigit() else 0
            peers = int(ns_vals["leechers"]) if ns_vals.get("leechers", "").isdigit() else seeders
            results.append(
                _build_release_result(
                    indexer_id=indexer.id,
                    indexer_name=indexer.name,
                    protocol=indexer.protocol,
                    title=title,
                    guid=(guid_text or link or title),
                    download_url=dl_url,
                    info_url=info_url,
                    info_hash=info_hash,
                    size_bytes=size_bytes,
                    seeders=seeders,
                    peers=peers,
                    publish_date=(item.findtext("pubDate") or "").strip() or None,
                    quality_profile=quality_profile,
                    min_seeders=indexer.min_seeders,
                )
            )
        results.sort(key=lambda r: (r.accepted, r.score, r.seeders), reverse=True)
        return results

    async def _search_animetosho(
        self,
        indexer: Indexer,
        query: str,
        quality_profile: QualityProfile | None,
    ) -> list[ReleaseResult]:
        params = {"q": query.strip()} if query.strip() else {}
        async with self._client() as client:
            resp = await client.get(indexer.base_url.rstrip("/"), params=params)
            _raise_if_anti_bot_challenge(resp, indexer.name)
            resp.raise_for_status()
            data = resp.json()

        rows = data.get("items") if isinstance(data, dict) else data
        if not isinstance(rows, list):
            return []

        indexer.last_sync_at = datetime.now(timezone.utc)
        indexer.last_error = None
        results: list[ReleaseResult] = []
        for row in rows[:30]:
            title = (row.get("title") or "").strip()
            if not title:
                continue
            info_hash = (row.get("info_hash") or "").strip() or None
            dl_url = (row.get("magnet") or row.get("torrent_url") or "").strip()
            if not dl_url and info_hash:
                dl_url = _build_magnet_uri(info_hash, title)
            if not dl_url:
                continue
            item_id = row.get("id")
            info_url = _first_http_url(
                row.get("link"),
                f"https://animetosho.org/view/n{item_id}" if item_id else None,
                exclude=dl_url,
            )
            results.append(
                _build_release_result(
                    indexer_id=indexer.id,
                    indexer_name=indexer.name,
                    protocol=indexer.protocol,
                    title=title,
                    guid=f"animetosho:{item_id or info_hash or title}",
                    download_url=dl_url,
                    info_url=info_url,
                    info_hash=info_hash,
                    size_bytes=int(row.get("total_size") or 0),
                    seeders=int(row.get("seeders") or 0),
                    peers=int(row.get("leechers") or 0),
                    quality_profile=quality_profile,
                    min_seeders=indexer.min_seeders,
                )
            )
        results.sort(key=lambda r: (r.accepted, r.score, r.seeders), reverse=True)
        return results

    async def _search_solidtorrents(
        self,
        indexer: Indexer,
        query: str,
        quality_profile: QualityProfile | None,
    ) -> list[ReleaseResult]:
        params = {"q": query.strip() or "1080p", "category": "Video", "sort": "seeders"}
        async with self._client() as client:
            resp = await client.get(f"{indexer.base_url.rstrip('/')}/search", params=params)
            _raise_if_anti_bot_challenge(resp, indexer.name)
            resp.raise_for_status()
            data = resp.json()

        rows = data.get("results") or data.get("hits") or []
        indexer.last_sync_at = datetime.now(timezone.utc)
        indexer.last_error = None
        results: list[ReleaseResult] = []
        for row in rows[:30]:
            title = (row.get("title") or "").strip()
            if not title:
                continue
            swarm = row.get("swarm") or {}
            info_hash = (row.get("infohash") or row.get("hash") or "").strip() or None
            dl_url = (row.get("magnet") or "").strip() or (
                _build_magnet_uri(info_hash, title) if info_hash else ""
            )
            if not dl_url:
                continue
            results.append(
                _build_release_result(
                    indexer_id=indexer.id,
                    indexer_name=indexer.name,
                    protocol=indexer.protocol,
                    title=title,
                    guid=f"solid:{row.get('torrent_id') or row.get('_id') or info_hash or title}",
                    download_url=dl_url,
                    info_url=_first_http_url(row.get("link"), row.get("url"), exclude=dl_url),
                    info_hash=info_hash,
                    size_bytes=int(row.get("size") or 0),
                    seeders=int(swarm.get("seeders") or row.get("seeders") or 0),
                    peers=int(swarm.get("leechers") or row.get("leechers") or 0),
                    quality_profile=quality_profile,
                    min_seeders=indexer.min_seeders,
                )
            )
        results.sort(key=lambda r: (r.accepted, r.score, r.seeders), reverse=True)
        return results

    async def _search_bitsearch(
        self,
        indexer: Indexer,
        query: str,
        search_type: str,
        quality_profile: QualityProfile | None,
    ) -> list[ReleaseResult]:
        clean_q = re.sub(r"[:;|/]+", " ", query).strip()
        clean_q = re.sub(r"\s{2,}", " ", clean_q)
        params: dict[str, Any] = {"q": clean_q or "1080p"}
        if search_type == "movie":
            params["category"] = "Movies"
        elif search_type == "tvsearch":
            params["category"] = "TV"

        async with self._client() as client:
            resp = await client.get(f"{indexer.base_url.rstrip('/')}/search", params=params)
            _raise_if_anti_bot_challenge(resp, indexer.name)
            resp.raise_for_status()
            data = resp.json()

        rows = (data.get("data") or {}).get("torrents") or data.get("results") or []
        indexer.last_sync_at = datetime.now(timezone.utc)
        indexer.last_error = None
        results: list[ReleaseResult] = []
        for row in rows[:30]:
            if search_type in {"movie", "tvsearch"} and row.get("subCategory") in {1, 5}:
                continue
            title = (row.get("name") or row.get("title") or "").strip()
            if not title:
                continue
            info_hash = (row.get("hash") or row.get("infohash") or "").strip() or None
            dl_url = (row.get("magnet") or "").strip() or (
                _build_magnet_uri(info_hash, title) if info_hash else ""
            )
            if not dl_url:
                continue
            row_id = str(row.get("id") or "").strip()
            info_url = f"https://bitsearch.to/torrent/{row_id}" if row_id else None
            results.append(
                _build_release_result(
                    indexer_id=indexer.id,
                    indexer_name=indexer.name,
                    protocol=indexer.protocol,
                    title=title,
                    guid=f"bitsearch:{row.get('id') or info_hash or title}",
                    download_url=dl_url,
                    info_url=info_url,
                    info_hash=info_hash,
                    size_bytes=int(row.get("size") or 0),
                    seeders=int(row.get("seeders") or 0),
                    peers=int(row.get("leechers") or 0),
                    quality_profile=quality_profile,
                    min_seeders=indexer.min_seeders,
                )
            )
        results.sort(key=lambda r: (r.accepted, r.score, r.seeders), reverse=True)
        return results

    async def _search_knaben(
        self,
        indexer: Indexer,
        query: str,
        search_type: str,
        quality_profile: QualityProfile | None,
    ) -> list[ReleaseResult]:
        payload: dict[str, Any] = {
            "query": query.strip() or "1080p",
            "size": 30,
            "order_by": "seeders",
            "hide_unsafe": True,
        }
        if search_type == "movie":
            payload["categories"] = [3000000]
        elif search_type == "tvsearch":
            payload["categories"] = [2000000]

        async with self._client() as client:
            resp = await client.post(indexer.base_url.rstrip("/"), json=payload)
            _raise_if_anti_bot_challenge(resp, indexer.name)
            resp.raise_for_status()
            data = resp.json()

        rows = data.get("hits") or []
        indexer.last_sync_at = datetime.now(timezone.utc)
        indexer.last_error = None
        results: list[ReleaseResult] = []
        for row in rows[:30]:
            title = (row.get("title") or "").strip()
            if not title:
                continue
            info_hash = (row.get("hash") or "").strip() or None
            dl_url = (row.get("magnetUrl") or row.get("link") or "").strip()
            if not dl_url and info_hash:
                dl_url = _build_magnet_uri(info_hash, title)
            if not dl_url:
                continue
            seeders = max(int(row.get("seeders") or 0), int(row.get("liveSeeders") or 0))
            peers = max(int(row.get("peers") or 0), int(row.get("livePeers") or 0))
            info_url = _first_http_url(row.get("details"), row.get("link"), exclude=dl_url)
            results.append(
                _build_release_result(
                    indexer_id=indexer.id,
                    indexer_name=indexer.name,
                    protocol=indexer.protocol,
                    title=title,
                    guid=f"knaben:{row.get('id') or info_hash or title}",
                    download_url=dl_url,
                    info_url=info_url,
                    info_hash=info_hash,
                    size_bytes=int(row.get("bytes") or 0),
                    seeders=seeders,
                    peers=peers,
                    publish_date=row.get("date"),
                    quality_profile=quality_profile,
                    min_seeders=indexer.min_seeders,
                )
            )
        results.sort(key=lambda r: (r.accepted, r.score, r.seeders), reverse=True)
        return results

    async def _search_torrentscsv(
        self,
        indexer: Indexer,
        query: str,
        quality_profile: QualityProfile | None,
    ) -> list[ReleaseResult]:
        params: dict[str, Any] = {"q": query.strip() or "1080p", "size": 30}
        async with self._client() as client:
            resp = await client.get(indexer.base_url.rstrip("/"), params=params)
            _raise_if_anti_bot_challenge(resp, indexer.name)
            resp.raise_for_status()
            data = resp.json()

        rows = data.get("torrents") or []
        indexer.last_sync_at = datetime.now(timezone.utc)
        indexer.last_error = None
        results: list[ReleaseResult] = []
        for row in rows[:30]:
            title = (row.get("name") or "").strip()
            info_hash = (row.get("infohash") or "").strip()
            if not title or not info_hash:
                continue
            dl_url = _build_magnet_uri(info_hash, title)
            created_unix = row.get("created_unix")
            pub_date = (
                datetime.fromtimestamp(int(created_unix), tz=timezone.utc).isoformat()
                if created_unix
                else None
            )
            results.append(
                _build_release_result(
                    indexer_id=indexer.id,
                    indexer_name=indexer.name,
                    protocol=indexer.protocol,
                    title=title,
                    guid=f"torrentscsv:{info_hash}",
                    download_url=dl_url,
                    info_url=f"https://torrents-csv.com/search?q={quote_plus(title)}",
                    info_hash=info_hash,
                    size_bytes=int(row.get("size_bytes") or 0),
                    seeders=int(row.get("seeders") or 0),
                    peers=int(row.get("leechers") or 0),
                    publish_date=pub_date,
                    quality_profile=quality_profile,
                    min_seeders=indexer.min_seeders,
                )
            )
        results.sort(key=lambda r: (r.accepted, r.score, r.seeders), reverse=True)
        return results

    async def _search_archive(
        self,
        indexer: Indexer,
        query: str,
        quality_profile: QualityProfile | None,
    ) -> list[ReleaseResult]:
        clean_q = query.strip()
        solr_q = f"({clean_q}) AND mediatype:(movies)" if clean_q else "mediatype:(movies)"
        params = {
            "q": solr_q,
            "fl[]": ["identifier", "title", "item_size", "downloads", "publicdate"],
            "sort[]": "downloads desc",
            "rows": 20,
            "output": "json",
        }
        async with self._client() as client:
            resp = await client.get(indexer.base_url.rstrip("/"), params=params)
            resp.raise_for_status()
            docs = (resp.json().get("response") or {}).get("docs") or []

        indexer.last_sync_at = datetime.now(timezone.utc)
        indexer.last_error = None
        results: list[ReleaseResult] = []
        for doc in docs:
            ident = (doc.get("identifier") or "").strip()
            title = (doc.get("title") or ident).strip()
            if not ident or not title:
                continue
            torrent_url = f"https://archive.org/download/{ident}/{ident}_archive.torrent"
            info_url = f"https://archive.org/details/{ident}"
            raw_size = doc.get("item_size")
            size_bytes = int(raw_size) if str(raw_size or "").isdigit() else 0
            results.append(
                _build_release_result(
                    indexer_id=indexer.id,
                    indexer_name=indexer.name,
                    protocol=indexer.protocol,
                    title=title,
                    guid=f"archive:{ident}",
                    download_url=torrent_url,
                    info_url=info_url,
                    size_bytes=size_bytes,
                    seeders=max(1, min(50, int(doc.get("downloads") or 1))),
                    publish_date=doc.get("publicdate"),
                    quality_profile=quality_profile,
                    min_seeders=indexer.min_seeders,
                )
            )
        results.sort(key=lambda r: (r.accepted, r.score, r.seeders), reverse=True)
        return results

    async def search_all(
        self,
        indexers: list[Indexer],
        *,
        query: str = "",
        search_type: str = "search",
        season: int | None = None,
        episode: int | None = None,
        imdb_id: str | None = None,
        tmdb_id: int | None = None,
        quality_profile: QualityProfile | None = None,
    ) -> list[ReleaseResult]:
        """Query all enabled indexers concurrently and merge ranked releases."""
        active = [idx for idx in indexers if idx.enabled and idx.enable_search]
        if not active:
            return []

        async def _safe_query(idx: Indexer) -> list[ReleaseResult]:
            try:
                return await self.search_indexer(
                    idx,
                    query=query,
                    search_type=search_type,
                    season=season,
                    episode=episode,
                    imdb_id=imdb_id,
                    tmdb_id=tmdb_id,
                    quality_profile=quality_profile,
                )
            except Exception as exc:
                idx.last_error = _format_exc(exc)
                return []

        batches = await asyncio.gather(*[_safe_query(idx) for idx in active])
        merged = [item for batch in batches for item in batch]
        merged.sort(key=lambda r: (r.accepted, r.score, r.seeders), reverse=True)
        return merged

    async def fetch_rss(
        self,
        indexer: Indexer,
        *,
        quality_profile: QualityProfile | None = None,
    ) -> list[ReleaseResult]:
        """Fetch latest RSS releases from an indexer."""
        return await self.search_indexer(
            indexer,
            query="",
            search_type="search",
            quality_profile=quality_profile,
        )
