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
        'id="dash-storage"',
        'id="dash-status-line"',
        'id="btn-dash-scan"',
        'class="modal-header modal-header-player"',
    ]:
        assert marker in home.text
    sp_header = home.text.split('class="modal-header modal-header-player"', 1)[1].split(
        '</div>\n    <div class="modal-body"', 1
    )[0]
    assert sp_header.index('id="sp-close"') < sp_header.index('class="player-sub-bar"')

    movies_redir = await client.get("/movies", follow_redirects=False)
    assert movies_redir.status_code == 302
    assert movies_redir.headers["location"] == "/library?tab=movies"

    movies_q_redir = await client.get("/movies?q=Arrival", follow_redirects=False)
    assert movies_q_redir.status_code == 302
    assert "tab=movies" in movies_q_redir.headers["location"]
    assert "q=Arrival" in movies_q_redir.headers["location"]

    lib = await client.get("/library")
    assert lib.status_code == 200
    for marker in [
        'id="tab-lib-all"',
        'id="tab-lib-movies"',
        'id="tab-lib-series"',
        'id="tab-lib-watch"',
        'id="lib-filter"',
        'id="btn-lib-search-all"',
        'value="size_desc"',
        'value="progress"',
        'id="lib-movie-releases-dialog"',
        'id="lm-overview"',
        'id="ls-overview"',
        'id="ls-season-folder"',
        "renderReleasesExplorer",
        "grabReleaseWithGuard",
        "data-search-lib-movie",
        "data-toggle-lib-movie",
        "data-toggle-lib-series",
        "jf-hero-backdrop",
        "file_size_bytes",
        "subtitles_found",
    ]:
        assert marker in lib.text
    assert 'id="lib-rel-sort-select"' not in lib.text
    assert "inline-actions-more" not in lib.text
    assert 'id="topbar-settings-btn"' not in lib.text

    disc = await client.get("/discover")
    assert disc.status_code == 200
    assert 'id="discover-sentinel"' in disc.text
    assert 'id="discover-genre"' in disc.text
    assert 'value="Comedy"' in disc.text
    assert 'value="Action"' in disc.text
    assert 'data-discover-cat="new"' in disc.text
    assert "item.genres" in disc.text
    assert '.join("/")' in disc.text
    assert "skeleton-card" in disc.text
    assert "renderSkeletonCards" in disc.text

    settings_page = await client.get("/settings")
    assert settings_page.status_code == 200
    for marker in [
        'id="lm-lookup-btn"',
        'id="ls-lookup-btn"',
        'id="lib-sort"',
        "data-auto-lib-movie",
        "poster-card",
        "poster-hover-info",
        "poster-floating-actions",
        'id="sp-sub-select"',
    ]:
        assert marker in lib.text

    series_redir = await client.get("/series", follow_redirects=False)
    assert series_redir.status_code == 302
    assert series_redir.headers["location"] == "/library?tab=series"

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
        'id="sp-sub-select"',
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
    assert 'id="idx-sort"' not in indexers.text
    assert "renderReleasesExplorer" in indexers.text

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
    assert 'id="st-theme"' in settings.text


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

    from rendarr.models import Episode, Movie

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


@pytest.mark.asyncio
async def test_torrent_folder_subtitles_and_sync_offset_endpoints(app_client, tmp_path: Path):
    app, client, _ = app_client

    torrent_dir = tmp_path / "Arrival.2016.1080p.BluRay-SPARKS"
    subs_dir = torrent_dir / "Subs"
    subs_dir.mkdir(parents=True)
    video_file = torrent_dir / "Arrival.2016.1080p.BluRay-SPARKS.mkv"
    video_file.write_bytes(b"VIDEO" * 40)
    (subs_dir / "2_English.srt").write_text(
        "1\n00:00:01,000 --> 00:00:03,000\nFirst line.\n",
        encoding="utf-8",
    )

    m_resp = await client.post("/api/movies", json={"title": "Arrival", "year": 2016})
    assert m_resp.status_code == 201
    movie_id = m_resp.json()["id"]

    # Simulate active torrent download in queue pointing to torrent_dir
    await client.post(
        "/api/indexers/grab",
        json={
            "title": "Arrival.2016.1080p.BluRay-SPARKS",
            "download_url": "magnet:?xt=urn:btih:1234",
            "media_type": "movie",
            "movie_id": movie_id,
        },
    )
    from sqlalchemy import select

    from rendarr.models import DownloadQueueItem, Movie
    from rendarr.services.importer import import_movie_file

    async with app.state.db.session_factory() as session:
        stmt = select(DownloadQueueItem).where(DownloadQueueItem.movie_id == movie_id)
        q = (await session.execute(stmt)).scalar_one()
        q.save_path = str(torrent_dir)
        await session.commit()

    # Live-download auto endpoint finds the torrent-folder subtitle without going online
    auto_live = await client.post(f"/api/movies/{movie_id}/subtitles/auto")
    assert auto_live.status_code == 200
    assert auto_live.json()["source"] == "local"
    assert auto_live.json()["tracks"][0]["language"] == "en"

    # Import movie -> copies subtitle into library alongside video
    async with app.state.db.session_factory() as session:
        movie = await session.get(Movie, movie_id)
        target = await import_movie_file(session, movie, torrent_dir)
        assert target is not None
        assert "en" in movie.subtitles_found

    # Offset sync preview + persist
    track_url = auto_live.json()["tracks"][0]["url"]
    shifted_vtt = await client.get(f"{track_url}?offset_ms=1500")
    assert shifted_vtt.status_code == 200
    assert "00:00:02.500 --> 00:00:04.500" in shifted_vtt.text

    sync_res = await client.post(f"{track_url}/sync", json={"offset_ms": 1500})
    assert sync_res.status_code == 200
    persisted_vtt = await client.get(track_url)
    assert "00:00:02.500 --> 00:00:04.500" in persisted_vtt.text


@pytest.mark.asyncio
async def test_online_addic7ed_fallback_prefers_release_synced_subtitle(
    app_client, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    import httpx

    app, client, _ = app_client

    ep_file = tmp_path / "Severance.S01E01.1080p.WEB-DL-NTb.mkv"
    ep_file.write_bytes(b"EP-DATA")

    s_resp = await client.post(
        "/api/series",
        json={
            "title": "Severance",
            "year": 2022,
            "episodes": [{"season_number": 1, "episode_number": 1, "title": "Good News About Hell"}],
        },
    )
    ep_id = s_resp.json()["episodes"][0]["id"]

    from rendarr.models import Episode

    async with app.state.db.session_factory() as session:
        ep = await session.get(Episode, ep_id)
        ep.has_file = True
        ep.file_path = str(ep_file)
        ep.file_size_bytes = ep_file.stat().st_size
        await session.commit()

    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if "addic7ed.com/srch.php" in url:
            return httpx.Response(
                200,
                text="""
                <html><body>
                  <table class="tabel95">
                    <tr><td colspan="2">Version HDTV-LOL, 0.00 MBs</td></tr>
                    <tr><td class="language">English</td><td>5000 Downloads</td>
                    <td><a class="buttonDownload" href="/updated/1/999/0">Download</a></td></tr>
                  </table>
                  <table class="tabel95">
                    <tr><td colspan="2">Version NTb 1080p WEB-DL, 0.00 MBs</td></tr>
                    <tr><td class="language">English</td><td>120 Downloads</td>
                    <td><a class="buttonDownload" href="/updated/1/777/0">Download</a></td></tr>
                  </table>
                </body></html>
                """,
            )
        if "addic7ed.com/updated/1/777/0" in url:
            return httpx.Response(
                200,
                text="1\n00:00:04,000 --> 00:00:06,000\nSynced to NTb.\n",
                headers={"Content-Type": "application/x-srt"},
            )
        return httpx.Response(404)

    transport = httpx.MockTransport(handler)
    orig_client = httpx.AsyncClient
    monkeypatch.setattr(
        httpx, "AsyncClient", lambda *a, **kw: orig_client(*a, **{**kw, "transport": transport})
    )

    res = await client.post(f"/api/episodes/{ep_id}/subtitles/auto")
    assert res.status_code == 200
    body = res.json()
    assert body["source"] == "online"
    assert body["provider"] == "addic7ed"
    assert body["sync_matched"] is True
    assert len(body["tracks"]) == 1
    assert ep_file.with_name("Severance.S01E01.1080p.WEB-DL-NTb.en.srt").exists()
    vtt = await client.get(body["tracks"][0]["url"])
    assert vtt.status_code == 200
    assert "Synced to NTb." in vtt.text


@pytest.mark.asyncio
async def test_nested_subfolders_and_season_pack_subtitles(tmp_path: Path):
    from rendarr.services.importer import find_sidecar_subtitle_files

    # 1. Arbitrary nested subfolder inside a single-movie torrent folder
    movie_dir = tmp_path / "Dune.2024"
    deep_sub = movie_dir / "Bonus" / "Spanish" / "forced"
    deep_sub.mkdir(parents=True)
    m_video = movie_dir / "Dune.2024.1080p.WEB-DL.mkv"
    m_video.write_bytes(b"MOVIE")
    (movie_dir / "Dune.2024.en.srt").write_text("1\n00:00:01,000 --> 00:00:02,000\nHello\n", encoding="utf-8")
    (movie_dir / "sample.srt").write_text("1\n00:00:01,000 --> 00:00:02,000\nSample\n", encoding="utf-8")
    (deep_sub / "track01.srt").write_text("1\n00:00:01,000 --> 00:00:02,000\nHola\n", encoding="utf-8")

    m_tracks = find_sidecar_subtitle_files(m_video, search_root=movie_dir)
    assert sorted(t["language"] for t in m_tracks) == ["en", "es"]

    # 2. Multi-episode season-pack folder with per-episode subfolders under Subs/ and same-folder subtitles
    pack_dir = tmp_path / "Severance.S01"
    ep1 = pack_dir / "Severance.S01E01.1080p.mkv"
    ep2 = pack_dir / "Severance.S01E02.1080p.mkv"
    pack_dir.mkdir(parents=True)
    ep1.write_bytes(b"EP1")
    ep2.write_bytes(b"EP2")
    (pack_dir / "Severance.S01E01.de.srt").write_text(
        "1\n00:00:01,000 --> 00:00:02,000\nHallo\n", encoding="utf-8"
    )

    s1_dir = pack_dir / "Subs" / "Severance.S01E01"
    s2_dir = pack_dir / "Subs" / "Severance.S01E02"
    s1_dir.mkdir(parents=True)
    s2_dir.mkdir(parents=True)
    (s1_dir / "2_English.srt").write_text("1\n00:00:01,000 --> 00:00:02,000\nEp1\n", encoding="utf-8")
    (s2_dir / "3_French.srt").write_text("1\n00:00:01,000 --> 00:00:02,000\nEp2\n", encoding="utf-8")

    ep1_tracks = find_sidecar_subtitle_files(ep1, search_root=pack_dir)
    assert sorted(t["language"] for t in ep1_tracks) == ["de", "en"]

    ep2_tracks = find_sidecar_subtitle_files(ep2, search_root=pack_dir)
    assert [t["language"] for t in ep2_tracks] == ["fr"]


@pytest.mark.asyncio
async def test_ui_hardening_semantics_and_edge_cases(app_client):
    _, client, _ = app_client

    base = await client.get("/")
    assert base.status_code == 200
    assert 'aria-expanded="false"' in base.text
    assert 'aria-controls="sidebar"' in base.text
    assert 'aria-keyshortcuts="/"' in base.text
    assert 'data-nav-group="library"' in base.text
    assert 'data-nav-group="discovery"' in base.text
    assert 'data-nav-group="system"' in base.text

    css_resp = await client.get("/static/css/app.css")
    assert css_resp.status_code == 200
    assert "@media (hover: hover) and (pointer: fine)" in css_resp.text
    assert "@media (hover: none), (max-width: 920px)" in css_resp.text
    assert "@media (prefers-reduced-motion: reduce)" in css_resp.text
    assert ".poster-stage" in css_resp.text
    assert '[data-sidebar-accordion="true"]' in css_resp.text
    assert "@view-transition" in css_resp.text
    assert "uiModalReveal" in css_resp.text
    assert "uiFadeIn" in css_resp.text
    assert ".releases-table .release-title-cell" in css_resp.text
    assert ".releases-table td.release-actions-cell" in css_resp.text

    js_resp = await client.get("/static/js/app.js")
    assert js_resp.status_code == 200
    assert "bindVideoErrorHandler" in js_resp.text
    assert "applySidebarAccordion" in js_resp.text
    assert "theme-view-transition" in js_resp.text
    assert 'aria-live", "polite"' in js_resp.text
    assert 'Dismiss notification' in js_resp.text
    for marker in [
        "renderReleasesExplorer",
        'class="releases-table"',
        'class="mono release-title-cell"',
        'class="release-actions-cell"',
        'class="rel-filters-sidebar"',
        'data-rel-sort="score"',
        "data-rel-ext",
        "data-rel-quality",
        "data-rel-indexer",
        "data-rel-seed-preset",
        "data-rel-seed-custom-val",
        "data-rel-size-preset",
        "data-rel-size-min",
        "data-rel-size-max",
        "data-rel-hide-unrelated",
        "Hide unrelated",
    ]:
        assert marker in js_resp.text

    lib_resp = await client.get("/library")
    assert lib_resp.status_code == 200
    assert 'aria-label="Filter library"' in lib_resp.text
    assert 'aria-label="Sort releases"' not in lib_resp.text
    assert "renderReleasesExplorer" in lib_resp.text
    assert "poster-trigger" in lib_resp.text
    assert "tile-body" in lib_resp.text
    assert "lib-add-movie-form" in lib_resp.text
    assert "lib-add-series-form" in lib_resp.text
    assert ".reset()" in lib_resp.text
    assert "openPlayerModal" in lib_resp.text
    # Delete button stays in table view/detail page rather than floating poster card actions
    floating_block = lib_resp.text.split('poster-floating-actions">', 1)[1].split("</div>", 1)[0]
    assert "data-del-lib-series" not in floating_block
    assert not Path("src/rendarr/web/templates/movies.html").exists()
    assert not Path("src/rendarr/web/templates/series.html").exists()

    discover_resp = await client.get("/discover")
    assert discover_resp.status_code == 200
    assert 'aria-label="Search movies and TV shows"' in discover_resp.text
    assert "poster-trigger" in discover_resp.text
    assert "tile-title-btn" in discover_resp.text

    idx_resp = await client.get("/indexers")
    assert idx_resp.status_code == 200
    assert 'aria-label="Search releases across indexers"' in idx_resp.text
    assert "ix.api_key || \"\"" in idx_resp.text
    assert "idx-err-text" in idx_resp.text

    req_resp = await client.get("/requests")
    assert req_resp.status_code == 200
    assert 'aria-label="Filter requests by title or user"' in req_resp.text

    subs_resp = await client.get("/subtitles")
    assert subs_resp.status_code == 200
    assert 'aria-label="Filter missing subtitles by title"' in subs_resp.text

    s_create = await client.post("/api/series", json={"title": "Severance", "year": 2022})
    assert s_create.status_code in (200, 201)
    sid = s_create.json()["id"]
    detail_resp = await client.get(f"/series/{sid}")
    assert detail_resp.status_code == 200
    assert "openPlayerModal" in detail_resp.text

    watch_redirect = await client.get("/watch", follow_redirects=False)
    assert watch_redirect.status_code in (302, 307)
    assert not Path("src/rendarr/web/templates/watch.html").exists()

    dl_resp = await client.get("/downloads")
    assert dl_resp.status_code == 200
    assert "Watch Live" in dl_resp.text
    assert "openPlayerModal" in dl_resp.text
    assert "status-ledger" in dl_resp.text
    assert "INITIAL_QUEUE" in dl_resp.text
    assert "INITIAL_CLIENTS" in dl_resp.text
    assert 'id="btn-clear-finished"' in dl_resp.text
    dl_main = dl_resp.text.split('<main class="content">', 1)[1].split("</main>", 1)[0]
    assert "skeleton-row" not in dl_main

    assert "btn-search-series" in detail_resp.text

    assert "shared-player-dialog" in base.text
    assert "status-ledger" in base.text
    assert "initTabGroup" in js_resp.text
    assert "openPlayerModal" in js_resp.text
    assert "Watch Live" in idx_resp.text or "data-edit-idx" in idx_resp.text
    assert "openPlayerModal" in base.text or "shared-player-dialog" in base.text
    actions_block = discover_resp.text.split("const actions = st.actions || `", 1)[1].split("`;", 1)[0]
    assert 'data-add-idx="${idx}"' in actions_block
    add_pos = actions_block.index('data-add-idx="${idx}"')
    stream_pos = actions_block.index('data-stream-idx="${idx}"')
    assert add_pos < stream_pos
    assert "st-mfmt-preview" in (await client.get("/settings")).text
    assert "season-actions" in detail_resp.text


@pytest.mark.asyncio
async def test_indexers_page_uses_indexer_selector_for_adding(app_client):
    _, client, _ = app_client

    resp = await client.get("/indexers")
    assert resp.status_code == 200
    html = resp.text
    for marker in [
        'id="ix-proto"',
        'id="ix-selector-section"',
        'id="ix-catalog-search"',
        'id="ix-filter-pills"',
        'id="ix-catalog-list"',
        'id="ix-custom-fields" hidden',
        "NZBgeek",
        "TorrentLeech",
        "1337x",
        "Prowlarr",
        "renderCatalogList",
        "syncIndexerFormMode",
    ]:
        assert marker in html


@pytest.mark.asyncio
async def test_indexers_page_uses_off_on_switch_and_downloads_updates_1s(app_client):
    _, client, _ = app_client

    idx_resp = await client.get("/indexers")
    assert idx_resp.status_code == 200
    assert 'role="switch"' in idx_resp.text
    assert 'class="ix-switch' in idx_resp.text
    assert 'ix.enabled ? "On" : "Off"' in idx_resp.text
    assert 'ix.enabled ? "Disable" : "Enable"' not in idx_resp.text

    dl_resp = await client.get("/downloads")
    assert dl_resp.status_code == 200
    assert "Auto-syncs every 1s" in dl_resp.text
    assert "setTimeout(refreshDetailModal, 1000)" in dl_resp.text
    assert "4000" not in dl_resp.text
    assert "setTimeout(refreshDetailModal, 2000)" not in dl_resp.text

    dash_resp = await client.get("/")
    assert dash_resp.status_code == 200
    assert "setTimeout(pollQueueSpeed, 1000)" in dash_resp.text


@pytest.mark.asyncio
async def test_indexers_multiselect_switch_alignment_and_compact_footer(app_client):
    _, client, _ = app_client

    idx_resp = await client.get("/indexers")
    assert idx_resp.status_code == 200
    for marker in [
        'id="idx-configured-head"',
        'id="idx-bulk-bar"',
        'id="idx-select-all"',
        "data-select-idx=",
        'id="btn-bulk-test-idx"',
        'id="btn-bulk-enable-idx"',
        'id="btn-bulk-disable-idx"',
        'id="btn-bulk-delete-idx"',
        "renderIndexersTable",
    ]:
        assert marker in idx_resp.text

    css_resp = await client.get("/static/css/app.css")
    assert css_resp.status_code == 200
    assert "td.btn-row > .ix-switch" in css_resp.text
    assert ':root[data-density="compact"] .sidebar-footer' in css_resp.text
    assert "font-size: 10.5px;" in css_resp.text
    assert "@keyframes progress-shimmer" in css_resp.text
    assert "@keyframes progress-indeterminate" in css_resp.text
    assert ".progress-track.is-indeterminate::after" in css_resp.text
    assert "#indexers-container.is-selecting .idx-select-cell" in css_resp.text
    assert ".idx-bulk-wrap" in css_resp.text
    ix_switch_block = (
        css_resp.text.split("/* Indexer On/Off Switch */", 1)[1]
        .split("/* Indexers Multi-Select Mode */", 1)[0]
    )
    assert "border: none;" in ix_switch_block
    assert "background: transparent;" in ix_switch_block


@pytest.mark.asyncio
async def test_live_embed_tv_series_next_episode_button_and_title_progression(app_client):
    _, client, _ = app_client

    home_resp = await client.get("/")
    assert home_resp.status_code == 200
    assert 'id="sp-embed-next"' in home_resp.text
    assert 'id="sp-next-ep-btn"' in home_resp.text
    assert '/static/js/app.js?v=31' in home_resp.text
    assert '/static/css/app.css?v=38' in home_resp.text

    js_resp = await client.get("/static/js/app.js")
    assert js_resp.status_code == 200
    for marker in [
        "formatEmbedEpTag",
        "getNextEmbedEpisode",
        "showEmbedEndedBanner",
        "advanceEmbedEpisode",
        "updateEmbedSeriesTitleAndSubtitle",
        "isEventFromEmbedFrame",
        "buildEmbedSources",
        "sp-next-ep-btn",
        "sp-embed-next",
    ]:
        assert marker in js_resp.text

    disc_resp = await client.get("/discover")
    assert disc_resp.status_code == 200
    for marker in [
        "openSeriesEmbedPlayer",
        "embedSeries",
        "buildSources",
        "ensureEpisodes",
        ">Add</button>",
        ">External Embed</button>",
    ]:
        assert marker in disc_resp.text
    assert "Add &amp; Search" not in disc_resp.text
    assert "External Embed (No Local Subtitles)" not in disc_resp.text

    lib_resp = await client.get("/library")
    assert lib_resp.status_code == 200
    assert "data-embed-lib-movie=" in lib_resp.text
    assert "buildEmbedSources" in lib_resp.text
    assert "Auto-Grab" not in lib_resp.text

    css_resp = await client.get("/static/css/app.css")
    assert css_resp.status_code == 200
    assert ".player-status-banner.next-up" in css_resp.text
    assert "#sp-embed-next" in css_resp.text
    assert "margin-left: auto;" in css_resp.text





