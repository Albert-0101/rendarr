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
        "/library",
        "/library?tab=movies",
        "/library?tab=series",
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

    for legacy, loc in [("/movies", "/library?tab=movies"), ("/series", "/library?tab=series"), ("/watch", "/library?tab=watch")]:
        redir = await client.get(legacy, follow_redirects=False)
        assert redir.status_code == 302
        assert redir.headers["location"] == loc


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
    assert scan_resp.status_code == 200, scan_resp.text
    assert scan_resp.json()["ok"] is True

    scan_alias_resp = await client.post("/api/system/scan")
    assert scan_alias_resp.status_code == 200, scan_alias_resp.text
    assert scan_alias_resp.json()["ok"] is True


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

    library_html = (await client.get("/library")).text
    assert 'data-auto-lib-movie="${m.id}"' in library_html
    assert "Grab</button>" in library_html
    assert "Auto-Grab</button>" not in library_html

    series_detail_html = (await client.get(f"/series/{s_resp.json()['id']}")).text
    assert "/api/episodes/${epId}/search" in series_detail_html


@pytest.mark.asyncio
async def test_quality_profile_reorder_and_preferred_fallback(app_client, monkeypatch) -> None:
    from rendarr.services.indexer import IndexerService, _build_release_result

    _, client, _ = app_client

    # Default top profile is 720p
    qps = (await client.get("/api/system/quality-profiles")).json()
    assert qps[0]["name"] == "HD-720p (~1 GB)"
    assert qps[0]["cutoff"] == "720p"

    # Settings page renders reorderable quality profile controls
    settings_html = (await client.get("/settings")).text
    assert "data-move-qp" in settings_html
    assert "/api/system/quality-profiles/reorder" in settings_html

    # Reorder so Ultra-HD (4K) is at the top (preferred), then HD-720p, then others
    uhd = next(q for q in qps if q["name"] == "Ultra-HD (4K)")
    rest_ids = [q["id"] for q in qps if q["id"] != uhd["id"]]
    reordered = (
        await client.post(
            "/api/system/quality-profiles/reorder",
            json={"profile_ids": [uhd["id"], *rest_ids]},
        )
    )
    assert reordered.status_code == 200
    assert reordered.json()[0]["id"] == uhd["id"]

    # Newly added movie without explicit quality_profile_id uses the new top profile
    m_resp = await client.post("/api/movies", json={"title": "Dune", "year": 2021})
    assert m_resp.status_code == 201
    assert m_resp.json()["quality_profile_id"] == uhd["id"]

    # Restore HD-720p (~1 GB) to the top for fallback search test
    hd720 = next(q for q in qps if q["name"] == "HD-720p (~1 GB)")
    hd1080 = next(q for q in qps if q["name"] == "HD-1080p")
    await client.post(
        "/api/system/quality-profiles/reorder",
        json={"profile_ids": [hd720["id"], hd1080["id"], uhd["id"]]},
    )

    await client.post(
        "/api/indexers",
        json={
            "name": "FallbackIndexer",
            "protocol": "torznab",
            "base_url": "http://localhost:9117/api",
            "api_key": "abc",
        },
    )

    # Case 1: Only a 2160p (8 GB) release exists -> rejected by HD-720p, falls back to Ultra-HD (4K)
    async def fake_search_only_4k(self, indexers, *, query, quality_profile=None, **kwargs):
        return [
            _build_release_result(
                indexer_id=indexers[0].id,
                indexer_name=indexers[0].name,
                protocol="torznab",
                title=f"{query}.2160p.BluRay.x265",
                guid="guid-4k-only",
                download_url="magnet:?xt=urn:btih:1111111111111111111111111111111111111111",
                info_hash="1111111111111111111111111111111111111111",
                size_bytes=8000 * 1024 * 1024,
                seeders=25,
                quality_profile=quality_profile,
            )
        ]

    monkeypatch.setattr(IndexerService, "search_all", fake_search_only_4k)
    m_fallback = await client.post("/api/movies", json={"title": "Arrival", "year": 2016})
    assert m_fallback.json()["quality_profile_id"] == hd720["id"]
    search_res = await client.post(f"/api/movies/{m_fallback.json()['id']}/search")
    assert search_res.status_code == 200
    assert search_res.json()["grabbed"] is True
    q_items = (await client.get("/api/queue")).json()
    assert any(i["movie_id"] == m_fallback.json()["id"] and "2160p" in i["title"] for i in q_items)

    # Case 2: Both 720p (1 GB) and 2160p (8 GB) exist -> preferred 720p is grabbed
    async def fake_search_both(self, indexers, *, query, quality_profile=None, **kwargs):
        return [
            _build_release_result(
                indexer_id=indexers[0].id,
                indexer_name=indexers[0].name,
                protocol="torznab",
                title=f"{query}.2160p.BluRay.x265",
                guid="guid-4k",
                download_url="magnet:?xt=urn:btih:2222222222222222222222222222222222222222",
                info_hash="2222222222222222222222222222222222222222",
                size_bytes=8000 * 1024 * 1024,
                seeders=100,
                quality_profile=quality_profile,
            ),
            _build_release_result(
                indexer_id=indexers[0].id,
                indexer_name=indexers[0].name,
                protocol="torznab",
                title=f"{query}.720p.BluRay.x264",
                guid="guid-720p",
                download_url="magnet:?xt=urn:btih:3333333333333333333333333333333333333333",
                info_hash="3333333333333333333333333333333333333333",
                size_bytes=1024 * 1024 * 1024,
                seeders=15,
                quality_profile=quality_profile,
            ),
        ]

    monkeypatch.setattr(IndexerService, "search_all", fake_search_both)
    m_pref = await client.post("/api/movies", json={"title": "Mad Max", "year": 2015})
    search_pref = await client.post(f"/api/movies/{m_pref.json()['id']}/search")
    assert search_pref.status_code == 200
    assert search_pref.json()["grabbed"] is True
    q_items2 = (await client.get("/api/queue")).json()
    assert any(i["movie_id"] == m_pref.json()["id"] and "720p" in i["title"] for i in q_items2)


@pytest.mark.asyncio
async def test_search_all_missing_library(app_client, monkeypatch) -> None:
    from datetime import date, timedelta

    from rendarr.models import Episode, Movie
    from rendarr.schemas import ReleaseResult
    from rendarr.services.indexer import IndexerService

    app, client, _ = app_client

    await client.post(
        "/api/indexers",
        json={
            "name": "MissingSearchIdx",
            "protocol": "torznab",
            "base_url": "http://localhost:9117/api",
            "api_key": "abc",
        },
    )

    searched_queries: list[str] = []

    async def fake_search_all(self, indexers, *, query, **kwargs):
        searched_queries.append(query)
        return [
            ReleaseResult(
                indexer_id=indexers[0].id,
                indexer_name=indexers[0].name,
                protocol="torznab",
                guid=f"guid-{query}",
                title=f"{query}.1080p.WEB-DL",
                download_url=f"magnet:?xt=urn:btih:{len(searched_queries):040x}",
                size_bytes=1_000_000_000,
                seeders=20,
                quality="1080p",
                score=90,
                accepted=True,
            )
        ]

    monkeypatch.setattr(IndexerService, "search_all", fake_search_all)

    # 1. Monitored missing movie (should be searched)
    m_missing = (await client.post("/api/movies", json={"title": "Wanted Movie", "year": 2023})).json()
    # 2. Unmonitored missing movie (should NOT be searched)
    await client.post("/api/movies", json={"title": "Paused Movie", "year": 2022, "monitored": False})
    # 3. Monitored movie that already has a file (should NOT be searched)
    m_ready = (await client.post("/api/movies", json={"title": "Ready Movie", "year": 2021})).json()

    # 4. Series with mixed episodes
    tomorrow = (date.today() + timedelta(days=1)).isoformat()
    yesterday = (date.today() - timedelta(days=1)).isoformat()
    sr = (
        await client.post(
            "/api/series",
            json={
                "title": "Test Show",
                "year": 2024,
                "episodes": [
                    {
                        "season_number": 1,
                        "episode_number": 1,
                        "title": "Aired Missing",
                        "air_date": yesterday,
                    },
                    {"season_number": 1, "episode_number": 2, "title": "Unaired", "air_date": tomorrow},
                    {"season_number": 1, "episode_number": 3, "title": "Unmonitored", "monitored": False},
                    {"season_number": 1, "episode_number": 4, "title": "Already Ready"},
                ],
            },
        )
    ).json()
    ready_ep_id = next(e["id"] for e in sr["episodes"] if e["episode_number"] == 4)

    async with app.state.db.session_factory() as session:
        m_row = await session.get(Movie, m_ready["id"])
        m_row.has_file = True
        e_row = await session.get(Episode, ready_ep_id)
        e_row.has_file = True
        await session.commit()

    resp = await client.post("/api/library/search-missing")
    assert resp.status_code == 200
    data = resp.json()
    assert data == {
        "movies_searched": 1,
        "movies_grabbed": 1,
        "episodes_searched": 1,
        "episodes_grabbed": 1,
        "total_searched": 2,
        "total_grabbed": 2,
    }
    assert searched_queries == ["Wanted Movie 2023", "Test Show S01E01"]

    # Second run skips items already in active download queue
    resp2 = await client.post("/api/library/search-missing")
    assert resp2.status_code == 200
    assert resp2.json()["total_searched"] == 0
    assert resp2.json()["total_grabbed"] == 0
    assert m_missing["id"] is not None


@pytest.mark.asyncio
async def test_library_scan_automatically_searches_missing_movie_files(app_client, monkeypatch) -> None:
    from rendarr.models import Movie
    from rendarr.schemas import ReleaseResult
    from rendarr.services.indexer import IndexerService

    app, client, tmp_path = app_client

    await client.post(
        "/api/indexers",
        json={
            "name": "AutoScanIndexer",
            "protocol": "torznab",
            "base_url": "http://localhost:9117/api",
            "api_key": "abc",
            "enabled": True,
            "enable_search": True,
        },
    )

    searched_queries: list[str] = []

    async def fake_search_all(self, indexers, *, query="", **kwargs):
        searched_queries.append(query)
        slug = query.replace(" ", ".")
        return [
            ReleaseResult(
                indexer_id=indexers[0].id,
                indexer_name=indexers[0].name,
                protocol="torznab",
                guid=f"guid-{query}",
                title=f"{slug}.1080p.BluRay.x264-GRP",
                download_url=f"magnet:?xt=urn:btih:{len(searched_queries):040x}",
                info_hash=f"{len(searched_queries):040x}",
                size_bytes=2_000_000_000,
                seeders=25,
                peers=30,
                quality="Bluray-1080p",
                accepted=True,
                score=100,
            )
        ]

    monkeypatch.setattr(IndexerService, "search_all", fake_search_all)

    # Movie 1: had a file on disk, then the file went missing
    m_deleted = (await client.post("/api/movies", json={"title": "Deleted File Movie", "year": 2020})).json()
    deleted_path = tmp_path / "Deleted.File.Movie.2020.mkv"

    # Movie 2: monitored movie with no file yet
    await client.post("/api/movies", json={"title": "No File Movie", "year": 2021})

    # Movie 3: unmonitored movie with no file (should not be searched)
    await client.post("/api/movies", json={"title": "Unmonitored Movie", "year": 2022, "monitored": False})

    # Movie 4: file exists on disk (should not be searched)
    m_present = (await client.post("/api/movies", json={"title": "Present Movie", "year": 2023})).json()
    present_path = tmp_path / "Present.Movie.2023.mkv"
    present_path.write_bytes(b"movie-data")

    async with app.state.db.session_factory() as session:
        row_deleted = await session.get(Movie, m_deleted["id"])
        row_deleted.has_file = True
        row_deleted.file_path = str(deleted_path)  # does not exist on disk

        row_present = await session.get(Movie, m_present["id"])
        row_present.has_file = True
        row_present.file_path = str(present_path)
        await session.commit()

    scan_resp = await client.post("/api/system/tasks/library_scan/run")
    assert scan_resp.status_code == 200, scan_resp.text
    result = scan_resp.json()["result"]
    assert result["movies_updated"] == 1
    assert result["movies_searched"] == 2
    assert result["movies_grabbed"] == 2
    assert searched_queries == ["Deleted File Movie 2020", "No File Movie 2021"]

    # Verify deleted movie was marked has_file=False and both missing movies are in queue
    m_deleted_after = (await client.get(f"/api/movies/{m_deleted['id']}")).json()
    assert m_deleted_after["has_file"] is False
    queue = (await client.get("/api/queue")).json()
    assert len(queue) == 2

    # Subsequent scan skips movies already in active download queue
    scan_resp2 = await client.post("/api/system/tasks/library_scan/run")
    assert scan_resp2.status_code == 200
    assert scan_resp2.json()["result"]["movies_searched"] == 0
    assert scan_resp2.json()["result"]["movies_grabbed"] == 0


@pytest.mark.asyncio
async def test_cancel_all_downloads_and_series_auto_search(app_client, monkeypatch) -> None:
    from rendarr.schemas import ReleaseResult
    from rendarr.services.indexer import IndexerService

    _, client, _ = app_client

    # Verify UI buttons exist on /downloads and /library
    dl_page = await client.get("/downloads")
    assert dl_page.status_code == 200
    assert "btn-cancel-all" in dl_page.text

    lib_page = await client.get("/library")
    assert lib_page.status_code == 200
    assert "data-auto-lib-series" in lib_page.text
    assert "global-loading-overlay" in lib_page.text
    assert "search_on_add" in lib_page.text
    assert "search_now" not in lib_page.text

    app_js = await client.get("/static/js/app.js")
    assert app_js.status_code == 200
    assert "TOAST_ICONS" in app_js.text
    assert "showLoading" in app_js.text

    # Setup indexer and series with missing episode
    await client.post(
        "/api/indexers",
        json={
            "name": "SeriesSearchIdx",
            "protocol": "torznab",
            "base_url": "http://localhost:9117/api",
            "api_key": "abc",
        },
    )
    sr = (
        await client.post(
            "/api/series",
            json={
                "title": "Fallout",
                "year": 2024,
                "episodes": [{"season_number": 1, "episode_number": 1, "title": "The End"}],
            },
        )
    ).json()

    async def fake_search_all(self, indexers, *, query="", **kwargs):
        return [
            ReleaseResult(
                indexer_id=indexers[0].id,
                indexer_name=indexers[0].name,
                protocol="torznab",
                guid=f"guid-{query}",
                title=f"{query}.1080p.WEB-DL",
                download_url="magnet:?xt=urn:btih:0000000000000000000000000000000000000001",
                size_bytes=1_500_000_000,
                seeders=40,
                quality="1080p",
                score=95,
                accepted=True,
            )
        ]

    monkeypatch.setattr(IndexerService, "search_all", fake_search_all)

    # Auto-search series grabs best release for missing episode
    s_search = await client.post(f"/api/series/{sr['id']}/search")
    assert s_search.status_code == 200
    assert s_search.json() == {"series_id": sr["id"], "grabbed": True}

    # Add a second item to queue, then cancel all
    await client.post(
        "/api/indexers/grab",
        json={
            "title": "Extra.Release.1080p",
            "download_url": "magnet:?xt=urn:btih:0000000000000000000000000000000000000002",
            "media_type": "movie",
        },
    )
    assert len((await client.get("/api/queue")).json()) == 2

    cancel_resp = await client.delete("/api/queue")
    assert cancel_resp.status_code == 200
    assert cancel_resp.json()["deleted"] == 2
    assert (await client.get("/api/queue")).json() == []


@pytest.mark.asyncio
async def test_episode_level_request_and_x_close_buttons(app_client) -> None:
    _, client, _ = app_client

    # Add series with two unmonitored episodes
    sr = (
        await client.post(
            "/api/series",
            json={
                "title": "Severance",
                "imdb_id": "tt11280740",
                "episodes": [
                    {"season_number": 1, "episode_number": 1, "title": "Ep 1", "monitored": False},
                    {"season_number": 1, "episode_number": 2, "title": "Ep 2", "monitored": False},
                ],
            },
        )
    ).json()

    # Request only S01E02
    req = await client.post(
        "/api/requests",
        json={
            "media_type": "series",
            "imdb_id": "tt11280740",
            "title": "Severance",
            "seasons": [1],
            "episodes": [{"season_number": 1, "episode_number": 2}],
            "notes": "Episode S01E02",
        },
    )
    assert req.status_code == 201
    data = req.json()
    assert data["episodes"] == [{"season_number": 1, "episode_number": 2}]
    assert data["series_id"] == sr["id"]

    # Only S01E02 should be monitored now
    detail = (await client.get(f"/api/series/{sr['id']}")).json()
    ep_map = {(e["season_number"], e["episode_number"]): e["monitored"] for e in detail["episodes"]}
    assert ep_map[(1, 1)] is False
    assert ep_map[(1, 2)] is True

    # UI checks: per-episode request buttons and X close buttons
    discover_html = (await client.get("/discover")).text
    assert "data-req-ep-idx" in discover_html
    assert 'aria-label="Close">&times;</button>' in discover_html

    series_detail_html = (await client.get(f"/series/{sr['id']}")).text
    assert "data-ep-request" in series_detail_html
    assert 'aria-label="Close">&times;</button>' in series_detail_html
