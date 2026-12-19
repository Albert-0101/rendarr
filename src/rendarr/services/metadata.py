"""Metadata discovery and lookup service (IMDb primary + TMDB/iTunes/TVMaze fallback)."""

from __future__ import annotations

import asyncio
import re
import time
from dataclasses import dataclass, field
from datetime import date
from typing import Any
from urllib.parse import quote

import httpx

_ORIG_ASYNC_CLIENT = httpx.AsyncClient
_CATALOG_CACHE: dict[str, tuple[float, list[dict[str, Any]]]] = {}
_META_GENRE_CACHE: dict[str, tuple[float, list[str]]] = {}
_CATALOG_TTL_SECONDS = 300.0
_GENRE_TTL_SECONDS = 1800.0

TMDB_BASE = "https://api.themoviedb.org/3"
TMDB_IMG_W500 = "https://image.tmdb.org/t/p/w500"
TMDB_IMG_ORIG = "https://image.tmdb.org/t/p/original"
IMDB_SUGGEST_BASE = "https://v3.sg.media-imdb.com/suggestion"
CINEMETA_BASE = "https://v3-cinemeta.strem.io"
METAHUB_POSTER = "https://images.metahub.space/poster/medium"
TVMAZE_BASE = "https://api.tvmaze.com"
ITUNES_SEARCH_URL = "https://itunes.apple.com/search"
ITUNES_TOP_MOVIES_URL = "https://itunes.apple.com/us/rss/topmovies/limit=25/json"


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
    return re.sub(r"<[^>]+>", "", text).strip()


def _normalize_media_type(media_type: str | None) -> str:
    """Normalize media type filters to 'all', 'movie', or 'series'."""
    val = (media_type or "all").strip().lower()
    if val in {"all", "multi", ""}:
        return "all"
    if val in {"movie", "movies"}:
        return "movie"
    if val in {"series", "tv", "show", "shows"}:
        return "series"
    return "all"


TMDB_MOVIE_GENRE_IDS: dict[str, int] = {
    "action": 28,
    "adventure": 12,
    "animation": 16,
    "comedy": 35,
    "crime": 80,
    "documentary": 99,
    "drama": 18,
    "family": 10751,
    "fantasy": 14,
    "history": 36,
    "horror": 27,
    "mystery": 9648,
    "romance": 10749,
    "sci-fi": 878,
    "thriller": 53,
    "war": 10752,
    "western": 37,
}

TMDB_TV_GENRE_IDS: dict[str, int] = {
    "action": 10759,
    "adventure": 10759,
    "animation": 16,
    "comedy": 35,
    "crime": 80,
    "documentary": 99,
    "drama": 18,
    "family": 10751,
    "fantasy": 10765,
    "mystery": 9648,
    "reality-tv": 10764,
    "sci-fi": 10765,
    "talk-show": 10767,
    "war": 10768,
    "western": 37,
}


TMDB_GENRE_NAMES: dict[int, str] = {
    28: "Action",
    12: "Adventure",
    16: "Animation",
    35: "Comedy",
    80: "Crime",
    99: "Documentary",
    18: "Drama",
    10751: "Family",
    14: "Fantasy",
    36: "History",
    27: "Horror",
    9648: "Mystery",
    10749: "Romance",
    878: "Sci-Fi",
    53: "Thriller",
    10752: "War",
    37: "Western",
    10759: "Action",
    10764: "Reality-TV",
    10765: "Sci-Fi",
    10767: "Talk-Show",
    10768: "War",
}


def _normalize_genre(genre: str | None) -> str:
    return (genre or "").strip()


def _filter_by_genre(items: list[dict[str, Any]], genre: str) -> list[dict[str, Any]]:
    clean = _normalize_genre(genre).lower()
    if not clean:
        return items
    matched: list[dict[str, Any]] = []
    for item in items:
        item_genres = [str(g).strip().lower() for g in (item.get("genres") or [])]
        if clean in item_genres:
            matched.append(item)
    return matched


def _filter_by_media_type(items: list[dict[str, Any]], kind: str) -> list[dict[str, Any]]:
    if kind in {"movie", "series"}:
        return [item for item in items if item.get("media_type") == kind]
    return items


def _interleave_items(
    movies: list[dict[str, Any]],
    series: list[dict[str, Any]],
    limit: int = 24,
) -> list[dict[str, Any]]:
    """Interleave movie and series items so 'all' discovery shows a balanced mix."""
    combined: list[dict[str, Any]] = []
    max_len = max(len(movies), len(series), 0)
    for idx in range(max_len):
        if idx < len(movies):
            combined.append(movies[idx])
        if idx < len(series):
            combined.append(series[idx])
        if len(combined) >= limit:
            break
    return combined[:limit]


def _upscale_itunes_artwork(url: str | None) -> str | None:
    if not url:
        return None
    return re.sub(r"/\d+x\d+bb\b", "/600x600bb", url)


def _tmdb_row_to_dict(row: dict[str, Any], default_kind: str) -> dict[str, Any] | None:
    kind = row.get("media_type") or default_kind
    if kind not in {"movie", "tv"}:
        return None
    is_movie = kind == "movie"
    date_str = row.get("release_date") if is_movie else row.get("first_air_date")
    genres = [
        TMDB_GENRE_NAMES[gid]
        for gid in (row.get("genre_ids") or [])
        if isinstance(gid, int) and gid in TMDB_GENRE_NAMES
    ]
    return MetadataItem(
        media_type="movie" if is_movie else "series",
        tmdb_id=row.get("id"),
        title=row.get("title") if is_movie else row.get("name", ""),
        year=_parse_year(date_str),
        overview=row.get("overview") or "",
        genres=genres,
        poster_url=f"{TMDB_IMG_W500}{row['poster_path']}" if row.get("poster_path") else None,
        backdrop_url=f"{TMDB_IMG_ORIG}{row['backdrop_path']}" if row.get("backdrop_path") else None,
        released_date=_parse_date(date_str),
        vote_average=row.get("vote_average"),
    ).to_dict()


def _tvmaze_show_to_dict(show: dict[str, Any]) -> dict[str, Any]:
    ext = show.get("externals") or {}
    img = show.get("image") or {}
    premiered = show.get("premiered")
    network = (show.get("network") or show.get("webChannel") or {}).get("name")
    return MetadataItem(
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


def _parse_runtime(raw: Any) -> int | None:
    if isinstance(raw, int):
        return raw
    if isinstance(raw, str):
        m = re.search(r"(\d+)", raw)
        if m:
            return int(m.group(1))
    return None


def _imdb_poster_fallback(imdb_id: str | None) -> str | None:
    if imdb_id and imdb_id.startswith("tt"):
        return f"{METAHUB_POSTER}/{imdb_id}/img"
    return None


def _cinemeta_row_to_dict(row: dict[str, Any], default_type: str) -> dict[str, Any]:
    raw_id = str(row.get("imdb_id") or row.get("id") or "")
    imdb_id = raw_id if raw_id.startswith("tt") else None
    kind = "movie" if (row.get("type") or default_type) == "movie" else "series"
    rel_info = str(row.get("releaseInfo") or row.get("year") or "")
    rating_raw = row.get("imdbRating")
    try:
        rating = float(rating_raw) if rating_raw not in (None, "") else None
    except (TypeError, ValueError):
        rating = None
    poster = row.get("poster") or _imdb_poster_fallback(imdb_id)
    return MetadataItem(
        media_type=kind,
        imdb_id=imdb_id,
        title=row.get("name") or row.get("title") or "",
        year=_parse_year(rel_info),
        overview=row.get("description") or "",
        runtime_minutes=_parse_runtime(row.get("runtime")),
        genres=row.get("genres") or row.get("genre") or [],
        poster_url=poster,
        backdrop_url=row.get("background") or poster,
        released_date=_parse_date(row.get("released")),
        vote_average=rating,
    ).to_dict()


def _imdb_suggest_row_to_dict(row: dict[str, Any]) -> dict[str, Any] | None:
    imdb_id = str(row.get("id") or "")
    if not imdb_id.startswith("tt"):
        return None
    q_type = str(row.get("q") or row.get("qid") or "").lower()
    if any(tok in q_type for tok in ("series", "tv mini", "tv special", "tvseries", "tvminiseries")):
        media_type = "series"
    elif any(tok in q_type for tok in ("feature", "movie", "video", "tv movie", "tvmovie", "short")):
        media_type = "movie"
    else:
        return None
    img = row.get("i") or {}
    poster = img.get("imageUrl") if isinstance(img, dict) else None
    if not poster:
        poster = _imdb_poster_fallback(imdb_id)
    year_val = row.get("y")
    return MetadataItem(
        media_type=media_type,
        imdb_id=imdb_id,
        title=str(row.get("l") or ""),
        year=int(year_val) if isinstance(year_val, int) else None,
        overview=str(row.get("s") or ""),
        poster_url=poster,
        backdrop_url=poster,
    ).to_dict()


class MetadataService:
    """Queries IMDb (primary zero-key), falling back to TMDB (when key configured) and iTunes/TVMaze."""

    def __init__(
        self,
        tmdb_api_key: str = "",
        timeout: float = 12.0,
        language: str = "en-US",
        region: str = "US",
        include_adult: bool = False,
    ) -> None:
        self.tmdb_api_key = tmdb_api_key.strip()
        self.timeout = timeout
        self.language = (language or "en-US").strip()
        self.region = (region or "US").strip()
        self.include_adult = bool(include_adult)

    @classmethod
    def from_settings(cls, effective: dict[str, Any]) -> MetadataService:
        return cls(
            tmdb_api_key=str(effective.get("tmdb_api_key") or ""),
            language=str(effective.get("metadata_language") or "en-US"),
            region=str(effective.get("metadata_region") or "US"),
            include_adult=bool(effective.get("include_adult", False)),
        )

    def _tmdb_params(self, **extra: Any) -> dict[str, Any]:
        params: dict[str, Any] = {
            "api_key": self.tmdb_api_key,
            "language": self.language,
            "region": self.region,
        }
        params.update(extra)
        return params

    async def search(
        self, query: str, media_type: str = "multi", page: int = 1, genre: str = ""
    ) -> list[dict[str, Any]]:
        query = query.strip()
        if not query:
            return []

        kind = _normalize_media_type(media_type)
        clean_genre = _normalize_genre(genre)
        if page == 1:
            if clean_genre:
                cinemeta_items = await self._safe_imdb_search(query, kind, prefer_catalog=True)
                filtered = _filter_by_genre(_filter_by_media_type(cinemeta_items, kind), clean_genre)
                if filtered:
                    return filtered
            imdb_items = await self._safe_imdb_search(query, kind)
            if imdb_items:
                typed = _filter_by_media_type(imdb_items, kind)
                if clean_genre:
                    genre_hits = _filter_by_genre(typed, clean_genre)
                    return genre_hits or typed
                return typed

        if self.tmdb_api_key:
            try:
                items = await self._tmdb_search(query, kind, page=page)
                if items:
                    return _filter_by_media_type(items, kind)
            except httpx.HTTPError:
                pass

        if page > 1:
            return []

        if kind == "movie":
            res = await self._safe_itunes_movie_search(query)
        elif kind == "series":
            res = await self._safe_tvmaze_search(query)
        else:
            movies_res, series_res = await asyncio.gather(
                self._safe_itunes_movie_search(query),
                self._safe_tvmaze_search(query),
            )
            res = _interleave_items(movies_res, series_res, limit=24)
        return _filter_by_genre(res, clean_genre) if clean_genre else res

    async def discover(
        self,
        media_type: str = "all",
        category: str = "trending",
        page: int = 1,
        genre: str = "",
    ) -> list[dict[str, Any]]:
        kind = _normalize_media_type(media_type)
        cat = (category or "trending").strip().lower()
        clean_genre = _normalize_genre(genre)
        if page == 1:
            imdb_items = await self._safe_imdb_discover(kind, category=cat, page=1, genre=clean_genre)
            if imdb_items:
                return _filter_by_media_type(imdb_items, kind)

            if self.tmdb_api_key:
                try:
                    items = await self._tmdb_discover(kind, cat, page=page, genre=clean_genre)
                    if items:
                        return _filter_by_media_type(items, kind)
                except httpx.HTTPError:
                    pass

            if kind == "movie":
                items = await self._safe_itunes_movie_discover()
                return _filter_by_genre(items, clean_genre) if clean_genre else items
            if kind == "series":
                items = await self._safe_tvmaze_discover(page=1)
                return _filter_by_genre(items, clean_genre) if clean_genre else items

            movies_res, series_res = await asyncio.gather(
                self._safe_itunes_movie_discover(),
                self._safe_tvmaze_discover(page=1),
            )
            combined = _interleave_items(movies_res, series_res, limit=24)
            return _filter_by_genre(combined, clean_genre) if clean_genre else combined

        discover_queries = [
            "action", "sci-fi", "thriller", "drama", "comedy", "animation",
            "mystery", "crime", "adventure", "fantasy", "horror", "romance",
            "documentary", "classic", "war", "western",
        ]
        q_term = clean_genre.lower() if clean_genre else discover_queries[(page - 2) % len(discover_queries)]
        if kind == "movie":
            items = await self._free_movies_page(q_term, page, category=cat, genre=clean_genre)
            if items:
                return items
        elif kind == "series":
            items = await self._safe_imdb_discover("series", category=cat, page=page, genre=clean_genre)
            if not items and not clean_genre:
                items = await self._safe_tvmaze_discover(page=page)
            if items:
                return items
        else:
            movies_res, series_res = await asyncio.gather(
                self._free_movies_page(q_term, page, category=cat, genre=clean_genre),
                self._safe_imdb_discover("series", category=cat, page=page, genre=clean_genre),
            )
            if not series_res and not clean_genre:
                series_res = await self._safe_tvmaze_discover(page=page)
            combined = _interleave_items(movies_res, series_res, limit=24)
            if combined:
                return combined

        if self.tmdb_api_key:
            try:
                items = await self._tmdb_discover(kind, cat, page=page, genre=clean_genre)
                if items:
                    return _filter_by_media_type(items, kind)
            except httpx.HTTPError:
                pass
        return []

    @staticmethod
    def _cinemeta_catalog_for_category(category: str) -> str:
        cat = (category or "trending").strip().lower()
        if cat == "popular":
            return "top"
        if cat == "new":
            return "year"
        return "imdbRating"

    async def _free_movies_page(
        self, q_term: str, page: int, *, category: str = "trending", genre: str = ""
    ) -> list[dict[str, Any]]:
        catalog = self._cinemeta_catalog_for_category(category)
        items = await self._safe_cinemeta_discover_kind(
            "movie", category=category, page=page, genre=genre
        )
        if not items and catalog != "top" and not genre:
            items = await self._safe_cinemeta_catalog("movie", page=page, catalog="top")
        if items:
            return items
        if genre:
            return []
        items = await self._safe_cinemeta_catalog("movie", query=q_term)
        if items:
            return items
        return await self._safe_itunes_movie_search(q_term)

    async def get_movie_details(
        self,
        tmdb_id: int | None = None,
        *,
        imdb_id: str | None = None,
        title: str | None = None,
    ) -> MetadataItem | None:
        resolved_imdb = imdb_id
        if not resolved_imdb and title:
            matches = await self._safe_imdb_suggest(title, "movie")
            if matches:
                resolved_imdb = matches[0].get("imdb_id")
        if resolved_imdb:
            imdb_item = await self._imdb_movie_details(resolved_imdb)
            if imdb_item:
                if tmdb_id and not imdb_item.tmdb_id:
                    imdb_item.tmdb_id = tmdb_id
                return imdb_item

        if tmdb_id and self.tmdb_api_key:
            try:
                async with httpx.AsyncClient(timeout=self.timeout) as client:
                    resp = await client.get(
                        f"{TMDB_BASE}/movie/{tmdb_id}",
                        params=self._tmdb_params(append_to_response="external_ids"),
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
                    backdrop_url=(
                        f"{TMDB_IMG_ORIG}{data['backdrop_path']}" if data.get("backdrop_path") else None
                    ),
                    released_date=_parse_date(release_str),
                    vote_average=data.get("vote_average"),
                )
            except httpx.HTTPError:
                pass
        return None

    async def get_series_details(
        self,
        tmdb_id: int | None = None,
        *,
        imdb_id: str | None = None,
        title: str | None = None,
    ) -> MetadataItem | None:
        resolved_imdb = imdb_id
        if not resolved_imdb and title:
            matches = await self._safe_imdb_suggest(title, "series")
            if matches:
                resolved_imdb = matches[0].get("imdb_id")
        if resolved_imdb:
            imdb_item = await self._imdb_series_details(resolved_imdb)
            if imdb_item:
                if tmdb_id and not imdb_item.tmdb_id:
                    imdb_item.tmdb_id = tmdb_id
                return imdb_item

        if tmdb_id and self.tmdb_api_key:
            try:
                async with httpx.AsyncClient(timeout=self.timeout) as client:
                    resp = await client.get(
                        f"{TMDB_BASE}/tv/{tmdb_id}",
                        params=self._tmdb_params(append_to_response="external_ids"),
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
                            params=self._tmdb_params(),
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
                    backdrop_url=(
                        f"{TMDB_IMG_ORIG}{data['backdrop_path']}" if data.get("backdrop_path") else None
                    ),
                    released_date=_parse_date(first_air),
                    vote_average=data.get("vote_average"),
                    episodes=episodes,
                )
            except httpx.HTTPError:
                pass
        return None

    async def _safe_imdb_suggest(
        self, query: str, kind: str, *, client: httpx.AsyncClient | None = None
    ) -> list[dict[str, Any]]:
        clean = query.strip()
        if not clean:
            return []
        first = clean[0].lower() if clean[0].isalnum() else "x"
        url = f"{IMDB_SUGGEST_BASE}/{first}/{quote(clean)}.json"
        try:
            if client is not None:
                resp = await client.get(url)
            else:
                async with httpx.AsyncClient(timeout=self.timeout, follow_redirects=True) as local_client:
                    resp = await local_client.get(url)
            resp.raise_for_status()
            rows = resp.json().get("d") or []
        except (httpx.HTTPError, ValueError):
            return []

        items: list[dict[str, Any]] = []
        for row in rows:
            parsed = _imdb_suggest_row_to_dict(row)
            if parsed is not None:
                items.append(parsed)
        return _filter_by_media_type(items, kind)[:24]

    async def _safe_cinemeta_catalog(
        self,
        catalog_kind: str,
        query: str = "",
        page: int = 1,
        catalog: str = "top",
        genre: str = "",
        *,
        client: httpx.AsyncClient | None = None,
    ) -> list[dict[str, Any]]:
        cat_name = catalog if catalog in {"top", "year", "imdbRating"} else "top"
        clean_genre = _normalize_genre(genre)
        offset = max(0, (page - 1) * 20)
        batch_skip = (offset // 50) * 50
        local_start = offset - batch_skip

        if query:
            path = f"{CINEMETA_BASE}/catalog/{catalog_kind}/top/search={quote(query)}.json"
        elif clean_genre and cat_name in {"top", "imdbRating"}:
            extra = (
                f"genre={quote(clean_genre)}&skip={batch_skip}"
                if batch_skip > 0
                else f"genre={quote(clean_genre)}"
            )
            path = f"{CINEMETA_BASE}/catalog/{catalog_kind}/{cat_name}/{extra}.json"
        elif batch_skip > 0:
            path = f"{CINEMETA_BASE}/catalog/{catalog_kind}/{cat_name}/skip={batch_skip}.json"
        else:
            path = f"{CINEMETA_BASE}/catalog/{catalog_kind}/{cat_name}.json"

        use_cache = httpx.AsyncClient is _ORIG_ASYNC_CLIENT
        now = time.monotonic()
        metas: list[dict[str, Any]] | None = None
        if use_cache and path in _CATALOG_CACHE:
            exp, cached_metas = _CATALOG_CACHE[path]
            if now < exp:
                metas = cached_metas

        if metas is None:
            try:
                if client is not None:
                    resp = await client.get(path)
                else:
                    async with httpx.AsyncClient(timeout=self.timeout, follow_redirects=True) as local_client:
                        resp = await local_client.get(path)
                resp.raise_for_status()
                metas = resp.json().get("metas") or []
                if use_cache and metas:
                    if len(_CATALOG_CACHE) > 96:
                        _CATALOG_CACHE.clear()
                    _CATALOG_CACHE[path] = (now + _CATALOG_TTL_SECONDS, metas)
            except (httpx.HTTPError, ValueError):
                return []
        start = 0 if query else local_start
        return [_cinemeta_row_to_dict(row, catalog_kind) for row in metas[start : start + 20]]

    async def _enrich_missing_genres(
        self, items: list[dict[str, Any]], client: httpx.AsyncClient
    ) -> None:
        """Populate genres on search items via TVMaze/Cinemeta metadata when missing."""
        use_cache = httpx.AsyncClient is _ORIG_ASYNC_CLIENT
        now = time.monotonic()
        pending: list[dict[str, Any]] = []
        for item in items[:8]:
            if item.get("genres"):
                continue
            imdb_id = item.get("imdb_id")
            if not imdb_id:
                continue
            if use_cache and imdb_id in _META_GENRE_CACHE:
                exp, cached_genres = _META_GENRE_CACHE[imdb_id]
                if now < exp:
                    item["genres"] = list(cached_genres)
                    continue
            pending.append(item)

        if not pending:
            return

        async def _fetch_one(it: dict[str, Any]) -> None:
            imdb_id = str(it.get("imdb_id") or "")
            c_type = "series" if it.get("media_type") == "series" else "movie"
            try:
                resp = await client.get(f"{CINEMETA_BASE}/meta/{c_type}/{quote(imdb_id)}.json")
                if resp.status_code != 200:
                    return
                meta = resp.json().get("meta")
                if not isinstance(meta, dict):
                    return
                genres = [str(g).strip() for g in (meta.get("genres") or meta.get("genre") or []) if g]
                if genres:
                    it["genres"] = genres
                    if use_cache:
                        if len(_META_GENRE_CACHE) > 256:
                            _META_GENRE_CACHE.clear()
                        _META_GENRE_CACHE[imdb_id] = (now + _GENRE_TTL_SECONDS, genres)
                if not it.get("overview") and meta.get("description"):
                    it["overview"] = str(meta["description"])
                if not it.get("vote_average") and meta.get("imdbRating"):
                    try:
                        it["vote_average"] = float(meta["imdbRating"])
                    except (TypeError, ValueError):
                        pass
            except (httpx.HTTPError, ValueError):
                pass

        await asyncio.gather(*[_fetch_one(it) for it in pending[:6]])

    async def _safe_imdb_search(
        self, query: str, kind: str, *, prefer_catalog: bool = False
    ) -> list[dict[str, Any]]:
        async with httpx.AsyncClient(timeout=self.timeout, follow_redirects=True) as client:
            if not prefer_catalog:
                if kind in {"all", "series"}:
                    suggest_items, tvmaze_items = await asyncio.gather(
                        self._safe_imdb_suggest(query, kind, client=client),
                        self._safe_tvmaze_search(query),
                    )
                else:
                    suggest_items = await self._safe_imdb_suggest(query, kind, client=client)
                    tvmaze_items = []

                if suggest_items:
                    tv_by_imdb = {
                        it["imdb_id"]: it for it in tvmaze_items if it.get("imdb_id")
                    }
                    tv_by_title = {
                        re.sub(r"[^a-z0-9]", "", (it.get("title") or "").lower()): it
                        for it in tvmaze_items
                    }
                    for it in suggest_items:
                        if it.get("media_type") == "series" and not it.get("genres"):
                            match = tv_by_imdb.get(it.get("imdb_id") or "") or tv_by_title.get(
                                re.sub(r"[^a-z0-9]", "", (it.get("title") or "").lower())
                            )
                            if match:
                                if match.get("genres"):
                                    it["genres"] = list(match["genres"])
                                if not it.get("overview") and match.get("overview"):
                                    it["overview"] = match["overview"]
                                if not it.get("vote_average") and match.get("vote_average"):
                                    it["vote_average"] = match["vote_average"]
                    await self._enrich_missing_genres(suggest_items, client)
                    return suggest_items

            if kind == "movie":
                res = await self._safe_cinemeta_catalog("movie", query, client=client)
            elif kind == "series":
                res = await self._safe_cinemeta_catalog("series", query, client=client)
            else:
                movies, series = await asyncio.gather(
                    self._safe_cinemeta_catalog("movie", query, client=client),
                    self._safe_cinemeta_catalog("series", query, client=client),
                )
                res = _interleave_items(movies, series, limit=24)
            await self._enrich_missing_genres(res, client)
            return res

    async def _safe_cinemeta_discover_kind(
        self,
        catalog_kind: str,
        *,
        category: str,
        page: int,
        genre: str = "",
        client: httpx.AsyncClient | None = None,
    ) -> list[dict[str, Any]]:
        catalog = self._cinemeta_catalog_for_category(category)
        clean_genre = _normalize_genre(genre)
        if clean_genre and catalog == "year":
            raw = await self._safe_cinemeta_catalog(
                catalog_kind, page=page, catalog="year", client=client
            )
            filtered = _filter_by_genre(raw, clean_genre)
            if filtered or page > 1:
                return filtered
            top_genre = await self._safe_cinemeta_catalog(
                catalog_kind, page=page, catalog="top", genre=clean_genre, client=client
            )
            return sorted(top_genre, key=lambda x: x.get("year") or 0, reverse=True)

        items = await self._safe_cinemeta_catalog(
            catalog_kind, page=page, catalog=catalog, genre=clean_genre, client=client
        )
        if not items and catalog != "top":
            items = await self._safe_cinemeta_catalog(
                catalog_kind, page=page, catalog="top", genre=clean_genre, client=client
            )
        return items

    async def _safe_imdb_discover(
        self,
        kind: str,
        *,
        category: str = "trending",
        page: int = 1,
        genre: str = "",
    ) -> list[dict[str, Any]]:
        async with httpx.AsyncClient(timeout=self.timeout, follow_redirects=True) as client:
            if kind == "movie":
                return await self._safe_cinemeta_discover_kind(
                    "movie", category=category, page=page, genre=genre, client=client
                )
            if kind == "series":
                return await self._safe_cinemeta_discover_kind(
                    "series", category=category, page=page, genre=genre, client=client
                )
            movies, series = await asyncio.gather(
                self._safe_cinemeta_discover_kind(
                    "movie", category=category, page=page, genre=genre, client=client
                ),
                self._safe_cinemeta_discover_kind(
                    "series", category=category, page=page, genre=genre, client=client
                ),
            )
            return _interleave_items(movies, series, limit=24)

    async def _imdb_movie_details(self, imdb_id: str) -> MetadataItem | None:
        try:
            async with httpx.AsyncClient(timeout=self.timeout, follow_redirects=True) as client:
                resp = await client.get(f"{CINEMETA_BASE}/meta/movie/{quote(imdb_id)}.json")
                resp.raise_for_status()
                meta = resp.json().get("meta")
            if isinstance(meta, dict) and meta.get("name"):
                parsed = _cinemeta_row_to_dict(meta, "movie")
                return MetadataItem(
                    media_type="movie",
                    imdb_id=parsed.get("imdb_id") or imdb_id,
                    title=parsed["title"],
                    year=parsed.get("year"),
                    overview=parsed.get("overview") or "",
                    runtime_minutes=parsed.get("runtime_minutes"),
                    genres=parsed.get("genres") or [],
                    poster_url=parsed.get("poster_url"),
                    backdrop_url=parsed.get("backdrop_url"),
                    released_date=_parse_date(parsed.get("released_date")),
                    vote_average=parsed.get("vote_average"),
                )
        except (httpx.HTTPError, ValueError):
            pass
        return None

    async def _imdb_series_details(self, imdb_id: str) -> MetadataItem | None:
        meta: dict[str, Any] = {}
        try:
            async with httpx.AsyncClient(timeout=self.timeout, follow_redirects=True) as client:
                resp = await client.get(f"{CINEMETA_BASE}/meta/series/{quote(imdb_id)}.json")
                resp.raise_for_status()
                raw_meta = resp.json().get("meta")
                if isinstance(raw_meta, dict):
                    meta = raw_meta
        except (httpx.HTTPError, ValueError):
            meta = {}

        episodes: list[dict[str, Any]] = []
        for ep in meta.get("videos") or []:
            season_num = ep.get("season")
            ep_num = ep.get("episode")
            if season_num is None or ep_num is None:
                continue
            try:
                s_int = int(season_num)
                e_int = int(ep_num)
            except (TypeError, ValueError):
                continue
            if s_int < 1 or e_int < 0:
                continue
            episodes.append(
                {
                    "season_number": s_int,
                    "episode_number": e_int,
                    "title": ep.get("title") or ep.get("name") or "TBA",
                    "overview": ep.get("overview") or "",
                    "air_date": _parse_date(ep.get("released")),
                    "monitored": True,
                }
            )

        # Fallback to TVMaze episode lookup by IMDb ID if Cinemeta has no videos
        if not episodes:
            episodes = await self._tvmaze_episodes_by_imdb(imdb_id)

        if not meta and not episodes:
            return None

        parsed = _cinemeta_row_to_dict(meta, "series") if meta else {}
        episodes.sort(key=lambda e: (e["season_number"], e["episode_number"]))
        return MetadataItem(
            media_type="series",
            imdb_id=parsed.get("imdb_id") or imdb_id,
            title=parsed.get("title") or meta.get("name") or "Untitled Series",
            year=parsed.get("year"),
            overview=parsed.get("overview") or "",
            status=str(meta.get("status") or "continuing").lower(),
            genres=parsed.get("genres") or [],
            poster_url=parsed.get("poster_url") or _imdb_poster_fallback(imdb_id),
            backdrop_url=parsed.get("backdrop_url") or _imdb_poster_fallback(imdb_id),
            released_date=_parse_date(parsed.get("released_date")),
            vote_average=parsed.get("vote_average"),
            episodes=episodes,
        )

    async def _tvmaze_episodes_by_imdb(self, imdb_id: str) -> list[dict[str, Any]]:
        try:
            async with httpx.AsyncClient(timeout=self.timeout) as client:
                lookup = await client.get(f"{TVMAZE_BASE}/lookup/shows", params={"imdb": imdb_id})
                if lookup.status_code != 200:
                    return []
                show_id = lookup.json().get("id")
                if not show_id:
                    return []
                ep_resp = await client.get(f"{TVMAZE_BASE}/shows/{show_id}/episodes")
                ep_resp.raise_for_status()
                rows = ep_resp.json()
        except httpx.HTTPError:
            return []

        episodes: list[dict[str, Any]] = []
        for ep in rows:
            s_num = ep.get("season")
            e_num = ep.get("number")
            if not isinstance(s_num, int) or not isinstance(e_num, int) or s_num < 1:
                continue
            episodes.append(
                {
                    "season_number": s_num,
                    "episode_number": e_num,
                    "title": ep.get("name") or "TBA",
                    "overview": _strip_html(ep.get("summary")),
                    "air_date": _parse_date(ep.get("airdate")),
                    "monitored": True,
                }
            )
        return episodes

    async def _tmdb_search(self, query: str, media_type: str, page: int = 1) -> list[dict[str, Any]]:
        kind = _normalize_media_type(media_type)
        endpoint = "multi" if kind == "all" else ("tv" if kind == "series" else "movie")
        async with httpx.AsyncClient(timeout=self.timeout) as client:
            resp = await client.get(
                f"{TMDB_BASE}/search/{endpoint}",
                params=self._tmdb_params(
                    query=query,
                    include_adult="true" if self.include_adult else "false",
                    page=page,
                ),
            )
            resp.raise_for_status()
            results = resp.json().get("results", [])

        items: list[dict[str, Any]] = []
        for row in results:
            parsed = _tmdb_row_to_dict(row, default_kind=endpoint)
            if parsed is not None:
                items.append(parsed)
        return items

    async def _tmdb_discover(
        self, media_type: str, category: str, page: int = 1, genre: str = ""
    ) -> list[dict[str, Any]]:
        kind = _normalize_media_type(media_type)
        clean_genre = _normalize_genre(genre).lower()
        async with httpx.AsyncClient(timeout=self.timeout) as client:
            if clean_genre:
                m_gid = TMDB_MOVIE_GENRE_IDS.get(clean_genre)
                t_gid = TMDB_TV_GENRE_IDS.get(clean_genre)
                sort_by = "primary_release_date.desc" if category == "new" else "popularity.desc"
                tv_sort = "first_air_date.desc" if category == "new" else "popularity.desc"
                if kind == "all":
                    movies: list[dict[str, Any]] = []
                    series: list[dict[str, Any]] = []
                    if m_gid:
                        m_resp = await client.get(
                            f"{TMDB_BASE}/discover/movie",
                            params=self._tmdb_params(page=page, with_genres=m_gid, sort_by=sort_by),
                        )
                        m_resp.raise_for_status()
                        movies = [
                            parsed
                            for row in m_resp.json().get("results", [])[:12]
                            if (parsed := _tmdb_row_to_dict(row, default_kind="movie")) is not None
                        ]
                    if t_gid:
                        t_resp = await client.get(
                            f"{TMDB_BASE}/discover/tv",
                            params=self._tmdb_params(page=page, with_genres=t_gid, sort_by=tv_sort),
                        )
                        t_resp.raise_for_status()
                        series = [
                            parsed
                            for row in t_resp.json().get("results", [])[:12]
                            if (parsed := _tmdb_row_to_dict(row, default_kind="tv")) is not None
                        ]
                    return _interleave_items(movies, series, limit=24)

                tmdb_kind = "tv" if kind == "series" else "movie"
                gid = t_gid if tmdb_kind == "tv" else m_gid
                if not gid:
                    return []
                resp = await client.get(
                    f"{TMDB_BASE}/discover/{tmdb_kind}",
                    params=self._tmdb_params(
                        page=page,
                        with_genres=gid,
                        sort_by=tv_sort if tmdb_kind == "tv" else sort_by,
                    ),
                )
                resp.raise_for_status()
                results = resp.json().get("results", [])
                return [
                    parsed
                    for row in results[:24]
                    if (parsed := _tmdb_row_to_dict(row, default_kind=tmdb_kind)) is not None
                ]

            if category == "trending":
                tmdb_kind = "all" if kind == "all" else ("tv" if kind == "series" else "movie")
                resp = await client.get(
                    f"{TMDB_BASE}/trending/{tmdb_kind}/week",
                    params=self._tmdb_params(page=page),
                )
                resp.raise_for_status()
                results = resp.json().get("results", [])
                items = [
                    parsed
                    for row in results[:24]
                    if (parsed := _tmdb_row_to_dict(row, default_kind=tmdb_kind)) is not None
                ]
                return items

            if category == "new":
                if kind == "all":
                    m_resp, t_resp = await asyncio.gather(
                        client.get(
                            f"{TMDB_BASE}/movie/now_playing",
                            params=self._tmdb_params(page=page),
                        ),
                        client.get(
                            f"{TMDB_BASE}/tv/on_the_air",
                            params=self._tmdb_params(page=page),
                        ),
                    )
                    m_resp.raise_for_status()
                    t_resp.raise_for_status()
                    movies = [
                        parsed
                        for row in m_resp.json().get("results", [])[:12]
                        if (parsed := _tmdb_row_to_dict(row, default_kind="movie")) is not None
                    ]
                    series = [
                        parsed
                        for row in t_resp.json().get("results", [])[:12]
                        if (parsed := _tmdb_row_to_dict(row, default_kind="tv")) is not None
                    ]
                    return _interleave_items(movies, series, limit=24)

                tmdb_path = "tv/on_the_air" if kind == "series" else "movie/now_playing"
                tmdb_default = "tv" if kind == "series" else "movie"
                resp = await client.get(
                    f"{TMDB_BASE}/{tmdb_path}",
                    params=self._tmdb_params(page=page),
                )
                resp.raise_for_status()
                results = resp.json().get("results", [])
                return [
                    parsed
                    for row in results[:24]
                    if (parsed := _tmdb_row_to_dict(row, default_kind=tmdb_default)) is not None
                ]

            if kind == "all":
                m_resp, t_resp = await asyncio.gather(
                    client.get(
                        f"{TMDB_BASE}/movie/popular",
                        params=self._tmdb_params(page=page),
                    ),
                    client.get(
                        f"{TMDB_BASE}/tv/popular",
                        params=self._tmdb_params(page=page),
                    ),
                )
                m_resp.raise_for_status()
                t_resp.raise_for_status()
                movies = [
                    parsed
                    for row in m_resp.json().get("results", [])[:12]
                    if (parsed := _tmdb_row_to_dict(row, default_kind="movie")) is not None
                ]
                series = [
                    parsed
                    for row in t_resp.json().get("results", [])[:12]
                    if (parsed := _tmdb_row_to_dict(row, default_kind="tv")) is not None
                ]
                return _interleave_items(movies, series, limit=24)

            tmdb_kind = "tv" if kind == "series" else "movie"
            resp = await client.get(
                f"{TMDB_BASE}/{tmdb_kind}/popular",
                params=self._tmdb_params(page=page),
            )
            resp.raise_for_status()
            results = resp.json().get("results", [])
            return [
                parsed
                for row in results[:24]
                if (parsed := _tmdb_row_to_dict(row, default_kind=tmdb_kind)) is not None
            ]

    async def _safe_itunes_movie_search(self, query: str) -> list[dict[str, Any]]:
        try:
            return await self._itunes_movie_search(query)
        except httpx.HTTPError:
            return []

    async def _safe_itunes_movie_discover(self) -> list[dict[str, Any]]:
        try:
            return await self._itunes_movie_discover()
        except httpx.HTTPError:
            return []

    async def _safe_tvmaze_search(self, query: str) -> list[dict[str, Any]]:
        try:
            return await self._tvmaze_search(query)
        except httpx.HTTPError:
            return []

    async def _safe_tvmaze_discover(self, page: int = 1) -> list[dict[str, Any]]:
        try:
            return await self._tvmaze_discover(page=page)
        except httpx.HTTPError:
            return []

    async def _itunes_movie_search(self, query: str) -> list[dict[str, Any]]:
        async with httpx.AsyncClient(timeout=self.timeout) as client:
            resp = await client.get(
                ITUNES_SEARCH_URL,
                params={"term": query, "media": "movie", "entity": "movie", "limit": 20},
            )
            resp.raise_for_status()
            rows = resp.json().get("results", [])

        items: list[dict[str, Any]] = []
        for row in rows:
            title = (row.get("trackName") or "").strip()
            if not title:
                continue
            release_str = row.get("releaseDate")
            poster_url = _upscale_itunes_artwork(row.get("artworkUrl100"))
            runtime_ms = row.get("trackTimeMillis")
            runtime_minutes = (
                round(runtime_ms / 60000)
                if isinstance(runtime_ms, (int, float)) and runtime_ms > 0
                else None
            )
            genre = row.get("primaryGenreName")
            items.append(
                MetadataItem(
                    media_type="movie",
                    title=title,
                    year=_parse_year(release_str),
                    overview=(row.get("longDescription") or row.get("shortDescription") or "").strip(),
                    runtime_minutes=runtime_minutes,
                    genres=[genre] if genre else [],
                    poster_url=poster_url,
                    backdrop_url=poster_url,
                    released_date=_parse_date(release_str),
                ).to_dict()
            )
        return items

    async def _itunes_movie_discover(self) -> list[dict[str, Any]]:
        async with httpx.AsyncClient(timeout=self.timeout) as client:
            resp = await client.get(ITUNES_TOP_MOVIES_URL)
            resp.raise_for_status()
            data = resp.json()

        entries = (data.get("feed") or {}).get("entry") or []
        if isinstance(entries, dict):
            entries = [entries]

        items: list[dict[str, Any]] = []
        for entry in entries[:20]:
            title = ((entry.get("im:name") or {}).get("label") or "").strip()
            if not title:
                continue
            images = entry.get("im:image") or []
            raw_poster = images[-1].get("label") if isinstance(images, list) and images else None
            poster_url = _upscale_itunes_artwork(raw_poster)
            release_str = (entry.get("im:releaseDate") or {}).get("label")
            genre = ((entry.get("category") or {}).get("attributes") or {}).get("term")
            items.append(
                MetadataItem(
                    media_type="movie",
                    title=title,
                    year=_parse_year(release_str),
                    overview=((entry.get("summary") or {}).get("label") or "").strip(),
                    genres=[genre] if genre else [],
                    poster_url=poster_url,
                    backdrop_url=poster_url,
                    released_date=_parse_date(release_str),
                ).to_dict()
            )
        return items

    async def _tvmaze_search(self, query: str) -> list[dict[str, Any]]:
        async with httpx.AsyncClient(timeout=self.timeout) as client:
            resp = await client.get(f"{TVMAZE_BASE}/search/shows", params={"q": query})
            resp.raise_for_status()
            rows = resp.json()

        return [_tvmaze_show_to_dict(entry.get("show") or {}) for entry in rows[:20]]

    async def _tvmaze_discover(self, page: int = 1) -> list[dict[str, Any]]:
        tvmaze_page = max(0, (page - 1) // 10)
        offset = ((page - 1) % 10) * 20
        async with httpx.AsyncClient(timeout=self.timeout) as client:
            resp = await client.get(f"{TVMAZE_BASE}/shows", params={"page": tvmaze_page})
            resp.raise_for_status()
            shows = resp.json()

        shows_sorted = sorted(
            shows,
            key=lambda s: (s.get("rating") or {}).get("average") or 0,
            reverse=True,
        )[offset : offset + 20]

        return [_tvmaze_show_to_dict(show) for show in shows_sorted]
