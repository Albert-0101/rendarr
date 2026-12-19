"""Unit and API tests for IMDb/TMDB/fallback metadata discovery, search, episodes, and filtering."""

from __future__ import annotations

import httpx
import pytest

from rendarr.services.metadata import MetadataService


def _patch_mock_transport(monkeypatch: pytest.MonkeyPatch, handler) -> None:
    transport = httpx.MockTransport(handler)
    orig_client = httpx.AsyncClient

    def patched_client(*args, **kwargs):
        kwargs["transport"] = transport
        return orig_client(*args, **kwargs)

    monkeypatch.setattr(httpx, "AsyncClient", patched_client)


def _mock_imdb_and_fallback_handler(request: httpx.Request) -> httpx.Response:
    url = str(request.url)
    if "v3-cinemeta.strem.io/catalog/movie/top.json" in url:
        return httpx.Response(
            200,
            json={
                "metas": [
                    {
                        "id": "tt15239678",
                        "type": "movie",
                        "name": "Dune: Part Two",
                        "releaseInfo": "2024",
                        "poster": "https://images.metahub.space/poster/medium/tt15239678/img",
                        "description": "Paul Atreides unites with Chani and the Fremen.",
                        "imdbRating": "8.5",
                    }
                ]
            },
        )
    if "v3-cinemeta.strem.io/catalog/series/top.json" in url:
        return httpx.Response(
            200,
            json={
                "metas": [
                    {
                        "id": "tt11280740",
                        "type": "series",
                        "name": "Severance",
                        "releaseInfo": "2022–",
                        "poster": "https://images.metahub.space/poster/medium/tt11280740/img",
                        "description": "Employees undergo surgical separation.",
                        "imdbRating": "8.7",
                    }
                ]
            },
        )
    if "v3.sg.media-imdb.com/suggestion/" in url:
        return httpx.Response(
            200,
            json={
                "d": [
                    {
                        "id": "tt1375666",
                        "l": "Inception",
                        "y": 2010,
                        "q": "feature",
                        "s": "Leonardo DiCaprio, Joseph Gordon-Levitt",
                        "i": {"imageUrl": "https://m.media-amazon.com/images/M/inception.jpg"},
                    },
                    {
                        "id": "tt5753856",
                        "l": "Dark",
                        "y": 2017,
                        "q": "TV series",
                        "s": "Louis Hofmann, Karoline Eichhorn",
                        "i": {"imageUrl": "https://m.media-amazon.com/images/M/dark.jpg"},
                    },
                    {
                        "id": "nm0634240",
                        "l": "Christopher Nolan",
                    },
                ]
            },
        )
    if "v3-cinemeta.strem.io/meta/series/tt11280740.json" in url:
        return httpx.Response(
            200,
            json={
                "meta": {
                    "id": "tt11280740",
                    "type": "series",
                    "name": "Severance",
                    "releaseInfo": "2022",
                    "poster": "https://images.metahub.space/poster/medium/tt11280740/img",
                    "background": "https://images.metahub.space/background/medium/tt11280740/img",
                    "description": "Mark leads a team of office workers.",
                    "genres": ["Drama", "Mystery"],
                    "imdbRating": "8.7",
                    "videos": [
                        {
                            "id": "tt11280740:1:1",
                            "season": 1,
                            "episode": 1,
                            "title": "Good News About Hell",
                            "overview": "Mark is promoted to department chief.",
                            "released": "2022-02-18T00:00:00.000Z",
                        },
                        {
                            "id": "tt11280740:1:2",
                            "season": 1,
                            "episode": 2,
                            "title": "Half Loop",
                            "overview": "Helly undergoes orientation.",
                            "released": "2022-02-18T00:00:00.000Z",
                        },
                    ],
                }
            },
        )
    if "v3-cinemeta.strem.io/meta/movie/tt15239678.json" in url:
        return httpx.Response(
            200,
            json={
                "meta": {
                    "id": "tt15239678",
                    "type": "movie",
                    "name": "Dune: Part Two",
                    "releaseInfo": "2024",
                    "poster": "https://images.metahub.space/poster/medium/tt15239678/img",
                    "description": "Paul Atreides unites with Chani.",
                    "runtime": "166 min",
                    "genres": ["Sci-Fi", "Adventure"],
                    "imdbRating": "8.5",
                }
            },
        )
    if "itunes.apple.com/us/rss/topmovies" in url:
        return httpx.Response(
            200,
            json={
                "feed": {
                    "entry": [
                        {
                            "im:name": {"label": "Dune: Part Two"},
                            "im:image": [
                                {"label": "https://is1-ssl.mzstatic.com/image/thumb/a/170x170bb.png"}
                            ],
                            "im:releaseDate": {"label": "2024-03-01T00:00:00-07:00"},
                            "summary": {"label": "Fallback movie."},
                            "category": {"attributes": {"term": "Sci-Fi"}},
                        }
                    ]
                }
            },
        )
    if "api.tvmaze.com/shows" in url:
        return httpx.Response(
            200,
            json=[
                {
                    "name": "Severance",
                    "premiered": "2022-02-18",
                    "summary": "<p>Fallback show.</p>",
                    "status": "Running",
                    "genres": ["Drama"],
                    "rating": {"average": 8.7},
                    "externals": {"thetvdb": 371980, "imdb": "tt11280740"},
                    "network": {"name": "Apple TV+"},
                    "image": {"medium": "https://static.tvmaze.com/uploads/images/medium_portrait/1.jpg"},
                }
            ],
        )
    return httpx.Response(404, json={})


@pytest.mark.asyncio
async def test_discover_zero_key_returns_imdb_movies_and_series_and_filters(monkeypatch: pytest.MonkeyPatch):
    _patch_mock_transport(monkeypatch, _mock_imdb_and_fallback_handler)
    svc = MetadataService(tmdb_api_key="")

    all_items = await svc.discover(media_type="all")
    assert [item["media_type"] for item in all_items] == ["movie", "series"]
    assert all_items[0]["title"] == "Dune: Part Two"
    assert all_items[0]["imdb_id"] == "tt15239678"
    assert all_items[1]["title"] == "Severance"
    assert all_items[1]["imdb_id"] == "tt11280740"

    movie_items = await svc.discover(media_type="movie")
    assert len(movie_items) == 1
    assert movie_items[0]["media_type"] == "movie"

    series_items = await svc.discover(media_type="series")
    assert len(series_items) == 1
    assert series_items[0]["media_type"] == "series"


@pytest.mark.asyncio
async def test_search_zero_key_uses_imdb_suggestion_and_filters(monkeypatch: pytest.MonkeyPatch):
    _patch_mock_transport(monkeypatch, _mock_imdb_and_fallback_handler)
    svc = MetadataService(tmdb_api_key="")

    multi_items = await svc.search("test", media_type="multi")
    assert [item["media_type"] for item in multi_items] == ["movie", "series"]
    assert multi_items[0]["imdb_id"] == "tt1375666"
    assert multi_items[0]["poster_url"].endswith("inception.jpg")
    assert multi_items[1]["imdb_id"] == "tt5753856"
    assert multi_items[1]["poster_url"].endswith("dark.jpg")

    movie_items = await svc.search("inception", media_type="movie")
    assert [i["imdb_id"] for i in movie_items] == ["tt1375666"]

    series_items = await svc.search("dark", media_type="series")
    assert [i["imdb_id"] for i in series_items] == ["tt5753856"]


@pytest.mark.asyncio
async def test_imdb_series_and_movie_details_populate_episodes_and_posters(
    app_client, monkeypatch: pytest.MonkeyPatch
):
    _, client, _ = app_client
    _patch_mock_transport(monkeypatch, _mock_imdb_and_fallback_handler)

    sr_resp = await client.post(
        "/api/series",
        json={"title": "Severance", "imdb_id": "tt11280740"},
    )
    assert sr_resp.status_code == 201
    data = sr_resp.json()
    assert data["imdb_id"] == "tt11280740"
    assert data["poster_url"] == "https://images.metahub.space/poster/medium/tt11280740/img"
    assert data["episode_count"] == 2
    assert [ep["title"] for ep in data["episodes"]] == ["Good News About Hell", "Half Loop"]

    # Disable auto-approve, request via imdb_id, approve -> imports poster & episodes
    await client.put("/api/system/settings", json={"auto_approve_requests": False})
    req = await client.post(
        "/api/requests",
        json={"media_type": "movie", "imdb_id": "tt15239678", "title": "Dune: Part Two"},
    )
    assert req.status_code == 201
    assert req.json()["imdb_id"] == "tt15239678"
    approved = await client.post(f"/api/requests/{req.json()['id']}/action", json={"action": "approve"})
    assert approved.status_code == 200
    movie = (await client.get(f"/api/movies/{approved.json()['movie_id']}")).json()
    assert movie["imdb_id"] == "tt15239678"
    assert movie["poster_url"] == "https://images.metahub.space/poster/medium/tt15239678/img"


@pytest.mark.asyncio
async def test_discover_falls_back_when_imdb_and_movie_provider_fail(monkeypatch: pytest.MonkeyPatch):
    def flaky_handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if "v3-cinemeta.strem.io" in url or "itunes.apple.com" in url:
            return httpx.Response(503, text="Service Unavailable")
        return _mock_imdb_and_fallback_handler(request)

    _patch_mock_transport(monkeypatch, flaky_handler)
    svc = MetadataService(tmdb_api_key="")

    assert await svc.discover(media_type="movie") == []
    all_items = await svc.discover(media_type="all")
    assert [item["media_type"] for item in all_items] == ["series"]


@pytest.mark.asyncio
async def test_discover_api_endpoints_filter_correctly(app_client, monkeypatch: pytest.MonkeyPatch):
    _, client, _ = app_client
    _patch_mock_transport(monkeypatch, _mock_imdb_and_fallback_handler)

    r_all = await client.get("/api/discover?media_type=all")
    assert r_all.status_code == 200
    assert r_all.json()["source"] == "imdb"
    assert [i["media_type"] for i in r_all.json()["results"]] == ["movie", "series"]

    r_movie = await client.get("/api/discover?media_type=movie")
    assert r_movie.status_code == 200
    assert r_movie.json()["source"] == "imdb"
    assert [i["media_type"] for i in r_movie.json()["results"]] == ["movie"]

    r_series = await client.get("/api/discover?media_type=series")
    assert r_series.status_code == 200
    assert [i["media_type"] for i in r_series.json()["results"]] == ["series"]

    r_search_movie = await client.get("/api/discover/search?q=inception&media_type=movie")
    assert r_search_movie.status_code == 200
    assert [i["media_type"] for i in r_search_movie.json()["results"]] == ["movie"]

    r_search_series = await client.get("/api/discover/search?q=dark&media_type=series")
    assert r_search_series.status_code == 200
    assert [i["media_type"] for i in r_search_series.json()["results"]] == ["series"]

    page = await client.get("/discover")
    assert page.status_code == 200
    assert 'addEventListener("change"' in page.text
    assert "discover-type" in page.text


@pytest.mark.asyncio
async def test_tmdb_discover_and_search_respect_media_type(monkeypatch: pytest.MonkeyPatch):
    seen_paths: list[str] = []

    def tmdb_handler(request: httpx.Request) -> httpx.Response:
        seen_paths.append(request.url.path)
        if request.url.path == "/3/trending/all/week":
            return httpx.Response(
                200,
                json={
                    "results": [
                        {"id": 1, "media_type": "movie", "title": "TMDB Movie", "release_date": "2024-01-01"},
                        {"id": 2, "media_type": "tv", "name": "TMDB Show", "first_air_date": "2024-02-01"},
                        {"id": 3, "media_type": "person", "name": "Ignored Person"},
                    ]
                },
            )
        if request.url.path == "/3/trending/movie/week":
            return httpx.Response(
                200,
                json={"results": [{"id": 1, "title": "TMDB Movie", "release_date": "2024-01-01"}]},
            )
        if request.url.path == "/3/search/multi":
            return httpx.Response(
                200,
                json={
                    "results": [
                        {"id": 10, "media_type": "movie", "title": "Search Movie"},
                        {"id": 20, "media_type": "tv", "name": "Search Show"},
                    ]
                },
            )
        if request.url.path == "/3/search/tv":
            return httpx.Response(200, json={"results": [{"id": 20, "name": "Search Show"}]})
        return httpx.Response(404, json={})

    _patch_mock_transport(monkeypatch, tmdb_handler)
    svc = MetadataService(tmdb_api_key="test-key")

    all_discover = await svc.discover(media_type="multi")
    assert [i["media_type"] for i in all_discover] == ["movie", "series"]

    movie_discover = await svc.discover(media_type="movie")
    assert [i["media_type"] for i in movie_discover] == ["movie"]

    all_search = await svc.search("test", media_type="all")
    assert [i["media_type"] for i in all_search] == ["movie", "series"]

    tv_search = await svc.search("test", media_type="series")
    assert [i["media_type"] for i in tv_search] == ["series"]
    assert "/3/trending/all/week" in seen_paths
    assert "/3/search/multi" in seen_paths
    assert "/3/search/tv" in seen_paths


@pytest.mark.asyncio
async def test_discover_movies_pagination_without_tmdb_or_itunes(monkeypatch: pytest.MonkeyPatch):
    def handler(request: httpx.Request) -> httpx.Response:
        if "v3-cinemeta.strem.io" in str(request.url):
            if "search=" in str(request.url):
                return httpx.Response(
                    200,
                    json={"metas": [{"id": "tt999", "name": "Action Fallback", "year": "2024"}]},
                )
            metas = [{"id": f"tt{i:04d}", "name": f"Top Movie {i}", "year": "2024"} for i in range(1, 26)]
            return httpx.Response(200, json={"metas": metas})
        return httpx.Response(503, json={})

    _patch_mock_transport(monkeypatch, handler)
    svc = MetadataService(tmdb_api_key="")

    p1 = await svc.discover(media_type="movie", page=1)
    assert len(p1) == 20
    assert p1[0]["title"] == "Top Movie 1"

    p2 = await svc.discover(media_type="movie", page=2)
    assert len(p2) == 5
    assert p2[0]["title"] == "Top Movie 21"

    p3 = await svc.discover(media_type="movie", page=3)
    assert len(p3) == 1
    assert p3[0]["title"] == "Action Fallback"


@pytest.mark.asyncio
async def test_imdb_is_primary_and_tmdb_is_only_fallback_and_ui_does_not_ask_for_tmdb_key(
    app_client, monkeypatch: pytest.MonkeyPatch
):
    seen_urls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen_urls.append(str(request.url))
        if "api.themoviedb.org" in str(request.url):
            return httpx.Response(
                200,
                json={"results": [{"id": 99, "media_type": "movie", "title": "TMDB Fallback"}]},
            )
        return _mock_imdb_and_fallback_handler(request)

    _patch_mock_transport(monkeypatch, handler)
    svc = MetadataService(tmdb_api_key="configured-key")

    discover_items = await svc.discover(media_type="movie")
    assert discover_items[0]["title"] == "Dune: Part Two"
    search_items = await svc.search("Inception", media_type="movie")
    assert search_items[0]["title"] == "Inception"
    assert not any("api.themoviedb.org" in u for u in seen_urls)

    _, client, _ = app_client
    settings_page = await client.get("/settings")
    assert settings_page.status_code == 200
    assert "TMDb API Key (Optional)" in settings_page.text

    discover_page = await client.get("/discover")
    assert discover_page.status_code == 200
    assert "Add TMDB key" not in discover_page.text
    assert "TMDB API key" not in discover_page.text


@pytest.mark.asyncio
async def test_discover_trending_and_popular_use_distinct_catalogs(
    app_client, monkeypatch: pytest.MonkeyPatch
):
    seen_paths: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen_paths.append(request.url.path)
        if request.url.path == "/catalog/movie/imdbRating.json":
            return httpx.Response(
                200,
                json={"metas": [{"id": "tt1001", "type": "movie", "name": "Trending Movie", "year": "2026"}]},
            )
        if request.url.path == "/catalog/series/imdbRating.json":
            return httpx.Response(
                200,
                json={"metas": [{"id": "tt2001", "type": "series", "name": "Trending Show", "year": "2026"}]},
            )
        if request.url.path == "/catalog/movie/top.json":
            return httpx.Response(
                200,
                json={"metas": [{"id": "tt3001", "type": "movie", "name": "Popular Movie", "year": "2024"}]},
            )
        if request.url.path == "/catalog/series/top.json":
            return httpx.Response(
                200,
                json={"metas": [{"id": "tt4001", "type": "series", "name": "Popular Show", "year": "2024"}]},
            )
        if request.url.path == "/catalog/movie/year.json":
            return httpx.Response(
                200,
                json={"metas": [{"id": "tt5001", "type": "movie", "name": "New Movie", "year": "2026"}]},
            )
        if request.url.path == "/catalog/series/year.json":
            return httpx.Response(
                200,
                json={"metas": [{"id": "tt6001", "type": "series", "name": "New Show", "year": "2026"}]},
            )
        return httpx.Response(404, json={})

    _patch_mock_transport(monkeypatch, handler)
    _, client, _ = app_client

    trending = await client.get("/api/discover?media_type=all&category=trending&page=1")
    assert trending.status_code == 200
    assert [i["title"] for i in trending.json()["results"]] == ["Trending Movie", "Trending Show"]

    popular = await client.get("/api/discover?media_type=all&category=popular&page=1")
    assert popular.status_code == 200
    assert [i["title"] for i in popular.json()["results"]] == ["Popular Movie", "Popular Show"]

    new_rel = await client.get("/api/discover?media_type=all&category=new&page=1")
    assert new_rel.status_code == 200
    assert [i["title"] for i in new_rel.json()["results"]] == ["New Movie", "New Show"]

    assert "/catalog/movie/imdbRating.json" in seen_paths
    assert "/catalog/movie/top.json" in seen_paths
    assert "/catalog/movie/year.json" in seen_paths


@pytest.mark.asyncio
async def test_discover_genre_filtering_across_categories(
    app_client, monkeypatch: pytest.MonkeyPatch
):
    seen_paths: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen_paths.append(request.url.path)
        if request.url.path == "/catalog/movie/top/genre=Comedy.json":
            return httpx.Response(
                200,
                json={
                    "metas": [
                        {
                            "id": "tt7001",
                            "type": "movie",
                            "name": "Funny Movie",
                            "year": "2025",
                            "genres": ["Comedy"],
                        }
                    ]
                },
            )
        if request.url.path == "/catalog/movie/imdbRating/genre=Action.json":
            return httpx.Response(
                200,
                json={
                    "metas": [
                        {
                            "id": "tt7002",
                            "type": "movie",
                            "name": "Action Hit",
                            "year": "2026",
                            "genres": ["Action"],
                        }
                    ]
                },
            )
        if request.url.path == "/catalog/movie/year.json":
            return httpx.Response(
                200,
                json={
                    "metas": [
                        {
                            "id": "tt7003",
                            "type": "movie",
                            "name": "New Drama",
                            "year": "2026",
                            "genres": ["Drama"],
                        },
                        {
                            "id": "tt7004",
                            "type": "movie",
                            "name": "New Comedy",
                            "year": "2026",
                            "genres": ["Comedy"],
                        },
                    ]
                },
            )
        return httpx.Response(404, json={})

    _patch_mock_transport(monkeypatch, handler)
    _, client, _ = app_client

    pop_comedy = await client.get("/api/discover?media_type=movie&category=popular&genre=Comedy")
    assert pop_comedy.status_code == 200
    assert [i["title"] for i in pop_comedy.json()["results"]] == ["Funny Movie"]

    trend_action = await client.get("/api/discover?media_type=movie&category=trending&genre=Action")
    assert trend_action.status_code == 200
    assert [i["title"] for i in trend_action.json()["results"]] == ["Action Hit"]

    new_comedy = await client.get("/api/discover?media_type=movie&category=new&genre=Comedy")
    assert new_comedy.status_code == 200
    assert [i["title"] for i in new_comedy.json()["results"]] == ["New Comedy"]

    assert "/catalog/movie/top/genre=Comedy.json" in seen_paths
    assert "/catalog/movie/imdbRating/genre=Action.json" in seen_paths


@pytest.mark.asyncio
async def test_search_enriches_series_genres_from_cinemeta_meta(
    app_client, monkeypatch: pytest.MonkeyPatch
):
    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if "v3.sg.media-imdb.com/suggestion/" in url:
            return httpx.Response(
                200,
                json={
                    "d": [
                        {
                            "id": "tt1196946",
                            "l": "The Mentalist",
                            "y": 2008,
                            "q": "TV series",
                            "s": "Simon Baker, Robin Tunney",
                        }
                    ]
                },
            )
        if "v3-cinemeta.strem.io/meta/series/tt1196946.json" in url:
            return httpx.Response(
                200,
                json={
                    "meta": {
                        "id": "tt1196946",
                        "type": "series",
                        "name": "The Mentalist",
                        "genres": ["Crime", "Drama", "Mystery"],
                    }
                },
            )
        return httpx.Response(404, json={})

    _patch_mock_transport(monkeypatch, handler)
    _, client, _ = app_client

    res = await client.get("/api/discover/search?q=The%20Mentalist&media_type=multi")
    assert res.status_code == 200
    items = res.json()["results"]
    assert len(items) == 1
    assert items[0]["title"] == "The Mentalist"
    assert items[0]["media_type"] == "series"
    assert items[0]["genres"] == ["Crime", "Drama", "Mystery"]
