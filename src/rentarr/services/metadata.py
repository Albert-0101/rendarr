"""Metadata discovery and lookup service (TMDB primary + TVMaze zero-key fallback)."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from typing import Any

import httpx

TMDB_BASE = "https://api.themoviedb.org/3"
TMDB_IMG_W500 = "https://image.tmdb.org/t/p/w500"
TMDB_IMG_ORIG = "https://image.tmdb.org/t/p/original"
TVMAZE_BASE = "https://api.tvmaze.com"


@dataclass(slots=True)
class MetadataItem:
    media_type: str  # movie | series
    tmdb_id: int | None = None
    tvdb_id: int | None = None
    imdb_id: str | None = None
    title: str = ""
    original_title: str | None = None
    year: int | None = None
    overview: str = ""
    status: str = "released"
    runtime_minutes: int | None = None
    network: str | None = None
    genres: list[str] = field(default_factory=list)
    poster_url: str | None = None
    backdrop_url: str | None = None
    released_date: date | None = None
    vote_average: float | None = None
    episodes: list[dict[str, Any]] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "media_type": self.media_type,
            "tmdb_id": self.tmdb_id,
            "tvdb_id": self.tvdb_id,
            "imdb_id": self.imdb_id,
            "title": self.title,
            "original_title": self.original_title,
            "year": self.year,
            "overview": self.overview,
            "status": self.status,
            "runtime_minutes": self.runtime_minutes,
            "network": self.network,
            "genres": self.genres,
            "poster_url": self.poster_url,
            "backdrop_url": self.backdrop_url,
            "released_date": self.released_date.isoformat() if self.released_date else None,
            "vote_average": self.vote_average,
            "episodes": self.episodes,
        }


def _parse_year(date_str: str | None) -> int | None:
    if not date_str or len(date_str) < 4:
        return None
    try:
        return int(date_str[:4])
    except ValueError:
        return None


def _parse_date(date_str: str | None) -> date | None:
    if not date_str:
        return None
    try:
        return date.fromisoformat(date_str[:10])
    except ValueError:
        return None


def _strip_html(text: str | None) -> str:
    if not text:
        return ""
    import re

    return re.sub(r"<[^>]+>", "", text).strip()


class MetadataService:
    """Queries TMDB (when key is configured) with TVMaze fallback for TV discovery."""

    def __init__(self, tmdb_api_key: str = "", timeout: float = 12.0) -> None:
        self.tmdb_api_key = tmdb_api_key.strip()
        self.timeout = timeout

    async def search(self, query: str, media_type: str = "multi") -> list[dict[str, Any]]:
        query = query.strip()
        if not query:
            return []

        if self.tmdb_api_key:
            try:
                return await self._tmdb_search(query, media_type)
            except httpx.HTTPError:
                pass

        if media_type in {"multi", "series", "tv"}:
            try:
                return await self._tvmaze_search(query)
            except httpx.HTTPError:
                return []
        return []

    async def discover(self, media_type: str = "all", category: str = "trending") -> list[dict[str, Any]]:
        if self.tmdb_api_key:
            try:
                return await self._tmdb_discover(media_type, category)
            except httpx.HTTPError:
                pass

        # Zero-key fallback using TVMaze schedule/shows
        try:
            return await self._tvmaze_discover()
        except httpx.HTTPError:
            return []

    async def get_movie_details(self, tmdb_id: int) -> MetadataItem | None:
        if not self.tmdb_api_key:
            return None
        async with httpx.AsyncClient(timeout=self.timeout) as client:
            resp = await client.get(
                f"{TMDB_BASE}/movie/{tmdb_id}",
                params={"api_key": self.tmdb_api_key, "append_to_response": "external_ids"},
            )
            resp.raise_for_status()
            data = resp.json()

        release_str = data.get("release_date")
        return MetadataItem(
            media_type="movie",
            tmdb_id=data.get("id"),
            imdb_id=(data.get("external_ids") or {}).get("imdb_id") or data.get("imdb_id"),
            title=data.get("title") or "Untitled",
            original_title=data.get("original_title"),
            year=_parse_year(release_str),
            overview=data.get("overview") or "",
            status=(data.get("status") or "released").lower(),
            runtime_minutes=data.get("runtime"),
            genres=[g["name"] for g in data.get("genres", []) if g.get("name")],
            poster_url=f"{TMDB_IMG_W500}{data['poster_path']}" if data.get("poster_path") else None,
            backdrop_url=f"{TMDB_IMG_ORIG}{data['backdrop_path']}" if data.get("backdrop_path") else None,
            released_date=_parse_date(release_str),
            vote_average=data.get("vote_average"),
        )

    async def get_series_details(self, tmdb_id: int) -> MetadataItem | None:
        if not self.tmdb_api_key:
            return None
        async with httpx.AsyncClient(timeout=self.timeout) as client:
            resp = await client.get(
                f"{TMDB_BASE}/tv/{tmdb_id}",
                params={"api_key": self.tmdb_api_key, "append_to_response": "external_ids"},
            )
            resp.raise_for_status()
            data = resp.json()

            episodes: list[dict[str, Any]] = []
            for season in data.get("seasons", []):
                season_num = season.get("season_number")
                if season_num is None or season_num < 1:
                    continue
                s_resp = await client.get(
                    f"{TMDB_BASE}/tv/{tmdb_id}/season/{season_num}",
                    params={"api_key": self.tmdb_api_key},
                )
                if s_resp.status_code == 200:
                    s_data = s_resp.json()
                    for ep in s_data.get("episodes", []):
                        episodes.append(
                            {
                                "season_number": season_num,
                                "episode_number": ep.get("episode_number", 1),
                                "title": ep.get("name") or "TBA",
                                "overview": ep.get("overview") or "",
                                "air_date": _parse_date(ep.get("air_date")),
                                "monitored": True,
                            }
                        )

        ext = data.get("external_ids") or {}
        first_air = data.get("first_air_date")
        networks = data.get("networks") or []
        return MetadataItem(
            media_type="series",
            tmdb_id=data.get("id"),
            tvdb_id=ext.get("tvdb_id"),
            imdb_id=ext.get("imdb_id"),
            title=data.get("name") or "Untitled Series",
            original_title=data.get("original_name"),
            year=_parse_year(first_air),
            overview=data.get("overview") or "",
            status=(data.get("status") or "continuing").lower(),
            network=networks[0].get("name") if networks else None,
            genres=[g["name"] for g in data.get("genres", []) if g.get("name")],
            poster_url=f"{TMDB_IMG_W500}{data['poster_path']}" if data.get("poster_path") else None,
            backdrop_url=f"{TMDB_IMG_ORIG}{data['backdrop_path']}" if data.get("backdrop_path") else None,
            released_date=_parse_date(first_air),
            vote_average=data.get("vote_average"),
            episodes=episodes,
        )

    async def _tmdb_search(self, query: str, media_type: str) -> list[dict[str, Any]]:
        endpoint = "multi" if media_type == "multi" else ("tv" if media_type in {"tv", "series"} else "movie")
        async with httpx.AsyncClient(timeout=self.timeout) as client:
            resp = await client.get(
                f"{TMDB_BASE}/search/{endpoint}",
                params={"api_key": self.tmdb_api_key, "query": query, "include_adult": "false"},
            )
            resp.raise_for_status()
            results = resp.json().get("results", [])

        items: list[dict[str, Any]] = []
        for row in results:
            kind = row.get("media_type") or endpoint
            if kind not in {"movie", "tv"}:
                continue
            is_movie = kind == "movie"
            date_str = row.get("release_date") if is_movie else row.get("first_air_date")
            items.append(
                MetadataItem(
                    media_type="movie" if is_movie else "series",
                    tmdb_id=row.get("id"),
                    title=row.get("title") if is_movie else row.get("name", ""),
                    year=_parse_year(date_str),
                    overview=row.get("overview") or "",
                    poster_url=(
                        f"{TMDB_IMG_W500}{row['poster_path']}" if row.get("poster_path") else None
                    ),
                    backdrop_url=(
                        f"{TMDB_IMG_ORIG}{row['backdrop_path']}" if row.get("backdrop_path") else None
                    ),
                    released_date=_parse_date(date_str),
                    vote_average=row.get("vote_average"),
                ).to_dict()
            )
        return items

    async def _tmdb_discover(self, media_type: str, category: str) -> list[dict[str, Any]]:
        async with httpx.AsyncClient(timeout=self.timeout) as client:
            if category == "trending":
                kind = "all" if media_type == "all" else ("tv" if media_type in {"tv", "series"} else "movie")
                resp = await client.get(
                    f"{TMDB_BASE}/trending/{kind}/week",
                    params={"api_key": self.tmdb_api_key},
                )
            else:
                kind = "tv" if media_type in {"tv", "series"} else "movie"
                resp = await client.get(
                    f"{TMDB_BASE}/{kind}/popular",
                    params={"api_key": self.tmdb_api_key},
                )
            resp.raise_for_status()
            results = resp.json().get("results", [])

        items: list[dict[str, Any]] = []
        for row in results[:24]:
            kind = row.get("media_type") or ("tv" if media_type in {"tv", "series"} else "movie")
            if kind not in {"movie", "tv"}:
                continue
            is_movie = kind == "movie"
            date_str = row.get("release_date") if is_movie else row.get("first_air_date")
            items.append(
                MetadataItem(
                    media_type="movie" if is_movie else "series",
                    tmdb_id=row.get("id"),
                    title=row.get("title") if is_movie else row.get("name", ""),
                    year=_parse_year(date_str),
                    overview=row.get("overview") or "",
                    poster_url=(
                        f"{TMDB_IMG_W500}{row['poster_path']}" if row.get("poster_path") else None
                    ),
                    backdrop_url=(
                        f"{TMDB_IMG_ORIG}{row['backdrop_path']}" if row.get("backdrop_path") else None
                    ),
                    released_date=_parse_date(date_str),
                    vote_average=row.get("vote_average"),
                ).to_dict()
            )
        return items

    async def _tvmaze_search(self, query: str) -> list[dict[str, Any]]:
        async with httpx.AsyncClient(timeout=self.timeout) as client:
            resp = await client.get(f"{TVMAZE_BASE}/search/shows", params={"q": query})
            resp.raise_for_status()
            rows = resp.json()

        items: list[dict[str, Any]] = []
        for entry in rows[:20]:
            show = entry.get("show") or {}
            ext = show.get("externals") or {}
            img = show.get("image") or {}
            premiered = show.get("premiered")
            network = (show.get("network") or show.get("webChannel") or {}).get("name")
            items.append(
                MetadataItem(
                    media_type="series",
                    tvdb_id=ext.get("thetvdb"),
                    imdb_id=ext.get("imdb"),
                    title=show.get("name") or "",
                    year=_parse_year(premiered),
                    overview=_strip_html(show.get("summary")),
                    status=(show.get("status") or "continuing").lower(),
                    network=network,
                    genres=show.get("genres") or [],
                    poster_url=img.get("medium") or img.get("original"),
                    backdrop_url=img.get("original"),
                    released_date=_parse_date(premiered),
                    vote_average=(show.get("rating") or {}).get("average"),
                ).to_dict()
            )
        return items

    async def _tvmaze_discover(self) -> list[dict[str, Any]]:
        async with httpx.AsyncClient(timeout=self.timeout) as client:
            resp = await client.get(f"{TVMAZE_BASE}/shows", params={"page": 0})
            resp.raise_for_status()
            shows = resp.json()

        shows_sorted = sorted(
            shows,
            key=lambda s: (s.get("rating") or {}).get("average") or 0,
            reverse=True,
        )[:20]

        items: list[dict[str, Any]] = []
        for show in shows_sorted:
            ext = show.get("externals") or {}
            img = show.get("image") or {}
            premiered = show.get("premiered")
            network = (show.get("network") or show.get("webChannel") or {}).get("name")
            items.append(
                MetadataItem(
                    media_type="series",
                    tvdb_id=ext.get("thetvdb"),
                    imdb_id=ext.get("imdb"),
                    title=show.get("name") or "",
                    year=_parse_year(premiered),
                    overview=_strip_html(show.get("summary")),
                    status=(show.get("status") or "continuing").lower(),
                    network=network,
                    genres=show.get("genres") or [],
                    poster_url=img.get("medium") or img.get("original"),
                    backdrop_url=img.get("original"),
                    released_date=_parse_date(premiered),
                    vote_average=(show.get("rating") or {}).get("average"),
                ).to_dict()
            )
        return items
