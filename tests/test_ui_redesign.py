"""Tests verifying redesigned Web UI shell, user-friendly helpers, and page markers."""

from __future__ import annotations

from pathlib import Path

import pytest


@pytest.mark.asyncio
async def test_redesigned_ui_shell_and_pages(app_client):
    _, client, _ = app_client

    home = await client.get("/")
    assert home.status_code == 200
    for marker in [
        'id="theme-toggle-btn"',
        'id="confirm-dialog"',
        'id="sidebar-backdrop"',
        'id="nav-badge-requests"',
        'id="nav-badge-downloads"',
        'id="dash-ready-section"',
        'id="btn-dash-scan"',
    ]:
        assert marker in home.text

    movies = await client.get("/movies")
    assert movies.status_code == 200
    for marker in [
        'id="m-lookup-btn"',
        'id="movie-sort"',
        "data-auto-movie",
        "poster-card",
        "poster-hover-info",
        "poster-floating-actions",
        'id="movie-watch-sub-select"',
        'id="mp-sub-select"',
    ]:
        assert marker in movies.text

    series = await client.get("/series")
    assert series.status_code == 200
    for marker in [
        'id="s-lookup-btn"',
        'id="series-sort"',
        "poster-card",
        "poster-hover-info",
        "poster-floating-actions",
        'id="series-watch-sub-select"',
    ]:
        assert marker in series.text

    created = await client.post(
        "/api/series",
        json={
            "title": "Andor",
            "year": 2022,
            "episodes": [{"season_number": 1, "episode_number": 1, "title": "Kassa"}],
        },
    )
    assert created.status_code == 201
    sid = created.json()["id"]
    detail = await client.get(f"/series/{sid}")
    assert detail.status_code == 200
    for marker in [
        'id="btn-expand-all"',
        'id="btn-collapse-all"',
        "season-block",
        "btn-delete-series",
        'id="ep-player-sub-select"',
    ]:
        assert marker in detail.text

    discover = await client.get("/discover")
    assert discover.status_code == 200
    assert 'id="discover-cat-tabs"' in discover.text
    assert 'id="discover-type"' in discover.text
    assert "discover-card" in discover.text
    assert "discover-hover-info" in discover.text
    assert "discover-floating-actions" in discover.text
    assert 'addEventListener("input"' in discover.text

    requests_page = await client.get("/requests")
    assert requests_page.status_code == 200
    assert 'id="req-status-tabs"' in requests_page.text
    assert 'id="req-search"' in requests_page.text

    indexers = await client.get("/indexers")
    assert indexers.status_code == 200
    assert 'id="idx-metrics"' in indexers.text
    assert 'id="idx-sort"' in indexers.text

    downloads = await client.get("/downloads")
    assert downloads.status_code == 200
    assert 'id="dl-metrics"' in downloads.text

    subtitles = await client.get("/subtitles")
    assert subtitles.status_code == 200
    assert 'id="subs-key-notice"' in subtitles.text
    assert 'id="subs-filter"' in subtitles.text

    calendar = await client.get("/calendar")
    assert calendar.status_code == 200
    assert 'id="cal-status"' in calendar.text

    settings = await client.get("/settings")
    assert settings.status_code == 200
    assert "data-toggle-secret" in settings.text
    assert "data-set-theme" in settings.text


@pytest.mark.asyncio
async def test_live_player_subtitle_tracks_and_webvtt_conversion(app_client, tmp_path: Path):
    app, client, _ = app_client

    movie_file = tmp_path / "Arrival.2016.mp4"
    movie_file.write_bytes(b"MOVIE-BYTES")
    (tmp_path / "Arrival.2016.en.srt").write_text(
        "1\n00:00:01,000 --> 00:00:03,500\nLanguage is the first weapon.\n",
        encoding="utf-8",
    )

    ep_file = tmp_path / "Severance.S01E01.mp4"
    ep_file.write_bytes(b"EP-BYTES")
    (tmp_path / "Severance.S01E01.es.vtt").write_text(
        "WEBVTT\n\n00:00:02.000 --> 00:00:04.000\nHola.\n",
        encoding="utf-8",
    )

    m_resp = await client.post("/api/movies", json={"title": "Arrival", "year": 2016})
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

    from rentarr.models import Episode, Movie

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

    m_subs = await client.get(f"/api/movies/{movie_id}/subtitles")
    assert m_subs.status_code == 200
    m_data = m_subs.json()
    assert m_data["preferred_languages"] == ["en"]
    assert len(m_data["tracks"]) == 1
    assert m_data["tracks"][0]["language"] == "en"
    assert m_data["tracks"][0]["label"] == "English"

    vtt_resp = await client.get(m_data["tracks"][0]["url"])
    assert vtt_resp.status_code == 200
    assert vtt_resp.headers["content-type"].startswith("text/vtt")
    assert "WEBVTT" in vtt_resp.text
    assert "00:00:01.000 --> 00:00:03.500" in vtt_resp.text

    ep_subs = await client.get(f"/api/episodes/{ep_id}/subtitles")
    assert ep_subs.status_code == 200
    ep_data = ep_subs.json()
    assert len(ep_data["tracks"]) == 1
    assert ep_data["tracks"][0]["language"] == "es"
    ep_vtt = await client.get(ep_data["tracks"][0]["url"])
    assert ep_vtt.status_code == 200
    assert "Hola." in ep_vtt.text
