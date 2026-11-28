"""Tests verifying redesigned Web UI shell, user-friendly helpers, and page markers."""

from __future__ import annotations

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
    for marker in ['id="m-lookup-btn"', 'id="movie-sort"', "data-auto-movie"]:
        assert marker in movies.text

    series = await client.get("/series")
    assert series.status_code == 200
    for marker in ['id="s-lookup-btn"', 'id="series-sort"']:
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
    for marker in ['id="btn-expand-all"', 'id="btn-collapse-all"', "season-block", "btn-delete-series"]:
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
