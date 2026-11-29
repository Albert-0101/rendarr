"""End-to-end API and Web UI smoke tests for Rendarr."""

import pytest


@pytest.mark.asyncio
async def test_health_and_web_pages(app_client):
    _, client, _ = app_client
    r = await client.get("/health")
    assert r.status_code == 200
    assert r.json()["status"] == "ok"

    routes = [
        "/",
        "/movies",
        "/series",
        "/discover",
        "/requests",
        "/indexers",
        "/downloads",
        "/subtitles",
        "/calendar",
        "/settings",
    ]
    for route in routes:
        resp = await client.get(route)
        assert resp.status_code == 200, f"Route {route} failed"
        assert "Rendarr" in resp.text


@pytest.mark.asyncio
async def test_movies_series_indexers_requests_lifecycle(app_client):
    _, client, _ = app_client

    # 1. Settings update: disable auto-approve to test pending -> approve flow
    s_resp = await client.put("/api/system/settings", json={"auto_approve_requests": False})
    assert s_resp.status_code == 200
    assert s_resp.json()["auto_approve_requests"] is False

    # 2. Add Movie
    m_resp = await client.post("/api/movies", json={"title": "Interstellar", "year": 2014, "tmdb_id": 157336})
    assert m_resp.status_code == 201
    movie_id = m_resp.json()["id"]

    # Duplicate TMDB ID returns 409
    dup_resp = await client.post(
        "/api/movies", json={"title": "Interstellar", "year": 2014, "tmdb_id": 157336}
    )
    assert dup_resp.status_code == 409

    # 3. Add Series with Episodes & Calendar check
    sr_resp = await client.post(
        "/api/series",
        json={
            "title": "Andor",
            "year": 2022,
            "episodes": [
                {"season_number": 1, "episode_number": 1, "title": "Kassa"},
                {"season_number": 1, "episode_number": 2, "title": "That Would Be Me"},
            ],
        },
    )
    assert sr_resp.status_code == 201
    series_id = sr_resp.json()["id"]
    assert sr_resp.json()["episode_count"] == 2

    detail_page = await client.get(f"/series/{series_id}")
    assert detail_page.status_code == 200

    # 4. Add Indexer & Download Client
    ix_resp = await client.post(
        "/api/indexers",
        json={
            "name": "TestTorznab",
            "protocol": "torznab",
            "base_url": "http://localhost:9117/api",
            "api_key": "abc",
        },
    )
    assert ix_resp.status_code == 201

    dc_resp = await client.post(
        "/api/download-clients",
        json={"name": "LocalQbit", "client_type": "qbittorrent", "host": "localhost", "port": 8080},
    )
    assert dc_resp.status_code == 201

    # 5. Create Media Request -> Approve -> Auto-creates movie in library
    req_resp = await client.post(
        "/api/requests",
        json={"media_type": "movie", "title": "Blade Runner 2049", "year": 2017, "requested_by": "alice"},
    )
    assert req_resp.status_code == 201
    req_id = req_resp.json()["id"]
    assert req_resp.json()["status"] == "pending"

    act_resp = await client.post(f"/api/requests/{req_id}/action", json={"action": "approve"})
    assert act_resp.status_code == 200
    assert act_resp.json()["status"] == "processing"
    assert act_resp.json()["movie_id"] is not None

    # 6. Grab release directly into queue
    grab_resp = await client.post(
        "/api/indexers/grab",
        json={
            "title": "Interstellar.2014.1080p.BluRay.x265-GRP",
            "download_url": "magnet:?xt=urn:btih:deadbeef",
            "media_type": "movie",
            "movie_id": movie_id,
        },
    )
    assert grab_resp.status_code == 201
    assert len((await client.get("/api/queue")).json()) == 1

    # 7. System status & library scan task
    status_resp = await client.get("/api/system/status")
    assert status_resp.status_code == 200
    assert status_resp.json()["counts"]["movies_total"] == 2
    assert status_resp.json()["counts"]["series_total"] == 1

    scan_resp = await client.post("/api/system/tasks/library_scan/run")
    assert scan_resp.status_code == 200
    assert scan_resp.json()["ok"] is True


@pytest.mark.asyncio
async def test_auto_grab_on_discover_add_and_library_search(app_client, monkeypatch) -> None:
    from rendarr.schemas import ReleaseResult
    from rendarr.services.indexer import IndexerService

    _, client, _ = app_client

    await client.post(
        "/api/indexers",
        json={
            "name": "TestIndexer",
            "protocol": "torznab",
            "base_url": "http://localhost:9117/api",
            "api_key": "abc",
        },
    )

    async def fake_search_all(self, indexers, *, query, **kwargs):
        return [
            ReleaseResult(
                indexer_id=indexers[0].id,
                indexer_name=indexers[0].name,
                protocol="torznab",
                guid=f"guid-{query}",
                title=f"{query}.1080p.WEB-DL",
                download_url="magnet:?xt=urn:btih:0123456789abcdef0123456789abcdef01234567",
                size_bytes=1_000_000_000,
                seeders=42,
                quality="1080p",
                score=90,
                accepted=True,
            )
        ]

    monkeypatch.setattr(IndexerService, "search_all", fake_search_all)

    # Series created with search_on_add=True automatically grabs best release
    s_resp = await client.post(
        "/api/series",
        json={
            "title": "Severance",
            "year": 2022,
            "search_on_add": True,
            "episodes": [
                {"season_number": 1, "episode_number": 1, "title": "Good News About Hell", "monitored": True},
            ],
        },
    )
    assert s_resp.status_code == 201
    ep_id = s_resp.json()["episodes"][0]["id"]
    q_items = (await client.get("/api/queue")).json()
    assert any(item["episode_id"] == ep_id for item in q_items)

    # Episode search endpoint automatically grabs best release
    ep_search = await client.post(f"/api/episodes/{ep_id}/search")
    assert ep_search.status_code == 200
    assert ep_search.json()["grabbed"] is True

    # UI templates wire Discover Add -> search_on_add: true and Library Search -> auto-grab
    discover_html = (await client.get("/discover")).text
    assert "search_on_add: true" in discover_html

    movies_html = (await client.get("/movies")).text
    assert 'data-auto-movie="${m.id}">Search</button>' in movies_html

    series_detail_html = (await client.get(f"/series/{s_resp.json()['id']}")).text
    assert "/api/episodes/${epId}/search" in series_detail_html
