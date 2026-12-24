"""Tests for Jellyfin-style library views, clickable metadata modals, /watch, and video streaming."""

from __future__ import annotations

from pathlib import Path

import httpx
import pytest


@pytest.mark.asyncio
async def test_watch_and_streaming_separated_movies_and_series(app_client, tmp_path: Path):
    _, client, _ = app_client

    movie_file = tmp_path / "inception.mp4"
    movie_file.write_bytes(b"0123456789ABCDEF" * 4)

    ep_file = tmp_path / "severance_s01e01.mp4"
    ep_file.write_bytes(b"EPISODE-STREAM-BYTES")

    m_resp = await client.post("/api/movies", json={"title": "Inception", "year": 2010})
    assert m_resp.status_code == 201
    movie_id = m_resp.json()["id"]

    s_resp = await client.post(
        "/api/series",
        json={
            "title": "Severance",
            "year": 2022,
            "episodes": [{"season_number": 1, "episode_number": 1, "title": "Good News About Hell"}],
        },
    )
    assert s_resp.status_code == 201
    ep_id = s_resp.json()["episodes"][0]["id"]

    # Attach active download queue paths to simulate live-download streaming before final import
    await client.post(
        "/api/indexers/grab",
        json={
            "title": "Inception.2010.1080p",
            "download_url": "magnet:?xt=urn:btih:aaaa",
            "media_type": "movie",
            "movie_id": movie_id,
        },
    )
    # Also test direct file_path update via SQLite for episode
    # First attach movie_file via import/queue or direct file via library scan:
    from rendarr.models import Episode, Movie

    app = app_client[0]
    async with app.state.db.session_factory() as session:
        m = await session.get(Movie, movie_id)
        m.has_file = True
        m.file_path = str(movie_file)
        m.file_size_bytes = movie_file.stat().st_size
        ep = await session.get(Episode, ep_id)
        ep.has_file = True
        ep.file_path = str(ep_file)
        ep.file_size_bytes = ep_file.stat().st_size
        await session.commit()

    watch_resp = await client.get("/api/watch")
    assert watch_resp.status_code == 200
    data = watch_resp.json()
    assert len(data["movies"]) == 1
    assert data["movies"][0]["title"] == "Inception"
    assert data["movies"][0]["stream_url"] == f"/api/movies/{movie_id}/stream"
    assert len(data["series"]) == 1
    assert data["series"][0]["title"] == "Severance"
    assert data["series"][0]["playable_episodes"][0]["stream_url"] == f"/api/episodes/{ep_id}/stream"

    # Movies & Series APIs also expose playability & live-download flags directly
    movies_api = (await client.get("/api/movies")).json()
    assert movies_api[0]["playable"] is True
    assert movies_api[0]["stream_url"] == f"/api/movies/{movie_id}/stream"

    series_api = (await client.get("/api/series")).json()
    assert series_api[0]["playable_count"] == 1
    series_detail_api = (await client.get(f"/api/series/{s_resp.json()['id']}")).json()
    assert series_detail_api["episodes"][0]["playable"] is True
    assert series_detail_api["episodes"][0]["stream_url"] == f"/api/episodes/{ep_id}/stream"

    # Full stream and HTTP Range (206) seeking on movie & episode
    full_m = await client.get(f"/api/movies/{movie_id}/stream")
    assert full_m.status_code == 200
    assert full_m.content == b"0123456789ABCDEF" * 4

    range_m = await client.get(f"/api/movies/{movie_id}/stream", headers={"Range": "bytes=0-9"})
    assert range_m.status_code == 206
    assert range_m.headers["content-range"].startswith("bytes 0-9/")
    assert range_m.content == b"0123456789"

    full_e = await client.get(f"/api/episodes/{ep_id}/stream")
    assert full_e.status_code == 200
    assert full_e.content == b"EPISODE-STREAM-BYTES"


@pytest.mark.asyncio
async def test_live_download_playability_in_movies_and_series_endpoints(app_client, tmp_path: Path):
    _, client, _ = app_client

    live_movie = tmp_path / "live_movie.mp4"
    live_movie.write_bytes(b"LIVE-MOVIE-BYTES")
    live_ep = tmp_path / "live_ep.mp4"
    live_ep.write_bytes(b"LIVE-EPISODE-BYTES")

    m_resp = await client.post("/api/movies", json={"title": "Dune", "year": 2021})
    movie_id = m_resp.json()["id"]
    s_resp = await client.post(
        "/api/series",
        json={
            "title": "Andor",
            "year": 2022,
            "episodes": [{"season_number": 1, "episode_number": 1, "title": "Kassa"}],
        },
    )
    series_id = s_resp.json()["id"]
    ep_id = s_resp.json()["episodes"][0]["id"]

    await client.post(
        "/api/indexers/grab",
        json={
            "title": "Dune.2021.1080p",
            "download_url": "magnet:?xt=urn:btih:bbbb",
            "media_type": "movie",
            "movie_id": movie_id,
        },
    )
    await client.post(
        "/api/indexers/grab",
        json={
            "title": "Andor.S01E01.1080p",
            "download_url": "magnet:?xt=urn:btih:cccc",
            "media_type": "episode",
            "episode_id": ep_id,
        },
    )

    from sqlalchemy import select

    from rendarr.models import DownloadQueueItem

    app = app_client[0]
    async with app.state.db.session_factory() as session:
        qm = (
            await session.execute(select(DownloadQueueItem).where(DownloadQueueItem.movie_id == movie_id))
        ).scalar_one()
        qm.save_path = str(live_movie)
        qe = (
            await session.execute(select(DownloadQueueItem).where(DownloadQueueItem.episode_id == ep_id))
        ).scalar_one()
        qe.save_path = str(live_ep)
        await session.commit()

    movies = (await client.get("/api/movies")).json()
    assert movies[0]["has_file"] is False
    assert movies[0]["playable"] is True
    assert movies[0]["is_live_download"] is True

    series = (await client.get("/api/series")).json()
    assert series[0]["playable_count"] == 1
    assert series[0]["live_download_count"] == 1

    detail = (await client.get(f"/api/series/{series_id}")).json()
    assert detail["episodes"][0]["playable"] is True
    assert detail["episodes"][0]["is_live_download"] is True

    assert (await client.get(f"/api/movies/{movie_id}/stream")).content == b"LIVE-MOVIE-BYTES"
    assert (await client.get(f"/api/episodes/{ep_id}/stream")).content == b"LIVE-EPISODE-BYTES"


@pytest.mark.asyncio
async def test_ui_jellyfin_cards_clickable_metadata_and_live_watch_moved_into_movies_and_series(
    app_client, monkeypatch: pytest.MonkeyPatch
):
    _, client, _ = app_client

    for route, expected in [
        (
            "/library",
            [
                "jf-card",
                "data-open-lib-movie",
                "lib-movie-detail-dialog",
                'data-lib-tab="watch"',
                "openPlayerModal",
            ],
        ),
        ("/discover", ["jf-card", "data-detail-idx", "discover-detail-dialog"]),
    ]:
        resp = await client.get(route)
        assert resp.status_code == 200
        assert "Live Watch</a>" not in resp.text
        assert 'href="/watch"' not in resp.text
        for marker in expected:
            assert marker in resp.text

    for legacy, expected_loc in [
        ("/watch", "/library?tab=watch"),
        ("/movies", "/library?tab=movies"),
        ("/series", "/library?tab=series"),
    ]:
        redir = await client.get(legacy, follow_redirects=False)
        assert redir.status_code == 302
        assert redir.headers["location"] == expected_loc

    def handler(request: httpx.Request) -> httpx.Response:
        if "v3-cinemeta.strem.io/meta/movie/tt1375666.json" in str(request.url):
            return httpx.Response(
                200,
                json={
                    "meta": {
                        "id": "tt1375666",
                        "type": "movie",
                        "name": "Inception",
                        "releaseInfo": "2010",
                        "runtime": "148 min",
                        "genres": ["Action", "Sci-Fi"],
                        "description": "A thief steals corporate secrets.",
                    }
                },
            )
        return httpx.Response(404, json={})

    transport = httpx.MockTransport(handler)
    orig_client = httpx.AsyncClient
    monkeypatch.setattr(
        httpx, "AsyncClient", lambda *a, **kw: orig_client(*a, **{**kw, "transport": transport})
    )

    detail = await client.get("/api/discover/details?media_type=movie&imdb_id=tt1375666&title=Inception")
    assert detail.status_code == 200
    assert detail.json()["item"]["runtime_minutes"] == 148
    assert detail.json()["item"]["genres"] == ["Action", "Sci-Fi"]
