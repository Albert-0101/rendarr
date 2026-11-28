"""Unified Torznab/Newznab indexer client, XML parser, and search coordinator."""

from __future__ import annotations

import asyncio
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from typing import Any

import httpx

from rentarr.models import Indexer, QualityProfile
from rentarr.schemas import ReleaseResult
from rentarr.services.release_parser import parse_release_title, score_release


def _local_name(tag: str) -> str:
    return tag.split("}", 1)[-1].lower()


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

    allowed = quality_profile.allowed_qualities if quality_profile else None
    cutoff = quality_profile.cutoff if quality_profile else "1080p"
    min_mb = quality_profile.min_size_mb if quality_profile else 0
    max_mb = quality_profile.max_size_mb if quality_profile else 1_000_000

    for item in items:
        title = (item.findtext("title") or "").strip()
        if not title:
            continue
        guid = (item.findtext("guid") or title).strip()
        link = (item.findtext("link") or "").strip()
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
        )

        results.append(
            ReleaseResult(
                indexer_id=indexer_id,
                indexer_name=indexer_name,
                protocol=protocol,
                title=title,
                guid=guid,
                download_url=download_url,
                info_hash=info_hash,
                size_bytes=size_bytes,
                seeders=seeders,
                peers=peers,
                publish_date=pub_date,
                quality=parsed.quality,
                resolution=parsed.resolution,
                source=parsed.source,
                codec=parsed.codec,
                release_group=parsed.release_group,
                score=score,
                accepted=accepted,
                rejection_reasons=reasons,
            )
        )

    results.sort(key=lambda r: (r.accepted, r.score, r.seeders), reverse=True)
    return results


def _build_api_url(base_url: str) -> str:
    clean = base_url.rstrip("/")
    return clean if clean.endswith("/api") else f"{clean}/api"


class IndexerService:
    """Async client for testing, searching, and RSS-polling Torznab/Newznab indexers."""

    def __init__(self, timeout: float = 15.0) -> None:
        self.timeout = timeout

    async def test_indexer(self, indexer: Indexer) -> dict[str, Any]:
        """Verify connectivity and capabilities via `?t=caps`."""
        params = {"t": "caps"}
        if indexer.api_key:
            params["apikey"] = indexer.api_key

        url = _build_api_url(indexer.base_url)
        async with httpx.AsyncClient(timeout=self.timeout) as client:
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
        """Run a single Torznab/Newznab query against an indexer."""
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
        async with httpx.AsyncClient(timeout=self.timeout) as client:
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
                idx.last_error = str(exc)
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
