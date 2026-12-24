"""Tests for extended runtime settings, validation, service wiring, and tabbed settings UI."""

from __future__ import annotations

from pathlib import Path

import pytest

from rendarr.services.importer import transfer_media_file
from rendarr.services.metadata import MetadataService


@pytest.mark.asyncio
async def test_extended_settings_defaults_and_update(app_client):
    _, client, _ = app_client
    resp = await client.get("/api/system/settings")
    assert resp.status_code == 200
    data = resp.json()

    assert data["metadata_language"] == "en-US"
    assert data["metadata_region"] == "US"
    assert data["include_adult"] is False
    assert isinstance(data["enable_scheduler"], bool)
    assert data["rss_sync_minutes"] == 15
    assert data["download_sync_seconds"] == 30
    assert data["subtitle_sync_minutes"] == 30
    assert data["library_scan_minutes"] == 60
    assert data["auto_search_on_add"] is False
    assert data["file_import_mode"] == "hardlink"
    assert data["minimum_seeders"] == 1
    assert data["remove_completed_downloads"] is False
    assert data["seed_ratio_limit"] == 0.0
    assert data["seed_time_limit_minutes"] == 0

    update_payload = {
        "tmdb_api_key": "tmdb-test-key",
        "metadata_language": "fr-FR",
        "metadata_region": "FR",
        "include_adult": True,
        "enable_scheduler": True,
        "rss_sync_minutes": 30,
        "download_sync_seconds": 45,
        "subtitle_sync_minutes": 60,
        "library_scan_minutes": 120,
        "auto_search_on_add": True,
        "file_import_mode": "move",
        "minimum_seeders": 5,
        "remove_completed_downloads": True,
        "seed_ratio_limit": 2.5,
        "seed_time_limit_minutes": 180,
    }
    put_resp = await client.put("/api/system/settings", json=update_payload)
    assert put_resp.status_code == 200
    updated = put_resp.json()
    for key, expected in update_payload.items():
        assert updated[key] == expected

    get_resp = await client.get("/api/system/settings")
    assert get_resp.status_code == 200
    persisted = get_resp.json()
    for key, expected in update_payload.items():
        assert persisted[key] == expected


@pytest.mark.asyncio
async def test_extended_settings_validation(app_client):
    _, client, _ = app_client
    bad_mode = await client.put("/api/system/settings", json={"file_import_mode": "symlink"})
    assert bad_mode.status_code == 422

    bad_rss = await client.put("/api/system/settings", json={"rss_sync_minutes": 0})
    assert bad_rss.status_code == 422

    bad_dl = await client.put("/api/system/settings", json={"download_sync_seconds": 2})
    assert bad_dl.status_code == 422


def test_transfer_media_file_modes(tmp_path: Path):
    src_copy = tmp_path / "src_copy.mkv"
    src_copy.write_bytes(b"copy-data")
    dst_copy = tmp_path / "out" / "copy.mkv"
    transfer_media_file(src_copy, dst_copy, mode="copy")
    assert src_copy.exists()
    assert dst_copy.read_bytes() == b"copy-data"

    src_move = tmp_path / "src_move.mkv"
    src_move.write_bytes(b"move-data")
    dst_move = tmp_path / "out" / "move.mkv"
    transfer_media_file(src_move, dst_move, mode="move")
    assert not src_move.exists()
    assert dst_move.read_bytes() == b"move-data"


def test_metadata_service_from_settings():
    svc = MetadataService.from_settings(
        {
            "tmdb_api_key": "abc123",
            "metadata_language": "ja-JP",
            "metadata_region": "JP",
            "include_adult": True,
        }
    )
    params = svc._tmdb_params(page=2)
    assert params["api_key"] == "abc123"
    assert params["language"] == "ja-JP"
    assert params["region"] == "JP"
    assert params["page"] == 2
    assert svc.include_adult is True


@pytest.mark.asyncio
async def test_settings_page_renders_tabs_and_new_controls(app_client):
    _, client, _ = app_client
    resp = await client.get("/settings")
    assert resp.status_code == 200
    html = resp.text
    assert 'id="topbar-settings-btn"' not in html
    assert '<span>Settings</span>' in html
    assert 'id="settings-dialog"' in html
    assert 'st-advanced-mode' not in html
    assert 'advanced-only' not in html
    assert "settings-modal-sidebar" in html
    for tab in ("general", "automation", "downloads", "livestream", "appearance", "miscellaneous", "danger"):
        assert f'data-settings-tab="{tab}"' in html
        assert f'data-settings-panel="{tab}"' in html
    for control_id in (
        "st-tmdb",
        "st-meta-lang",
        "st-meta-region",
        "st-include-adult",
        "st-enable-scheduler",
        "st-auto-search-add",
        "st-rss-min",
        "st-dl-sec",
        "st-sub-min",
        "st-ls-provider",
        "st-ls-custom-url",
        "st-ls-prefer-library",
        "st-ls-show-on-cards",
        "st-ls-show-switcher",
        "st-scan-min",
        "st-import-mode",
        "st-min-seeders",
        "st-seed-ratio",
        "st-seed-time",
        "st-preferred-size-mb",
        "st-max-storage-gb",
        "st-confirm-large-dl",
        "st-remove-completed",
        "st-theme",
        "st-density",
        "st-sidebar-accordion",
        "st-landing-page",
        "st-player-quality",
        "st-autoplay-next",
        "st-auto-add-scan",
        "st-log-level",
        "st-history-days",
        "st-default-req-user",
    ):
        assert f'id="{control_id}"' in html
    assert html.count("function bindLocalPref(") == 1
    assert '"livestream"' in html
    assert "syncFallbackCard" in html
    assert 'value="classic-windows"' in html
    assert (
        html.index('data-settings-panel="automation"')
        < html.index('id="st-auto-add-scan"')
        < html.index('data-settings-panel="downloads"')
    )
    for lang_code in ("uk", "pl", "ru", "tr", "sv", "bn", "fa"):
        assert f'data-sp-chip="{lang_code}"' in html

    css_resp = await client.get("/static/css/app.css")
    assert css_resp.status_code == 200
    assert '[aria-label^="Close"]' in css_resp.text
    assert "font-size: 24px;" in css_resp.text
    assert "themeCircleReveal" in css_resp.text
    assert ':root[data-density="compact"] .topbar' in css_resp.text
    assert ':root[data-theme="classic-windows"]' in css_resp.text


@pytest.mark.asyncio
async def test_download_size_guard_and_misc_settings(app_client, monkeypatch):
    from rendarr.schemas import ReleaseResult
    from rendarr.services.indexer import IndexerService

    _, client, _ = app_client

    upd = await client.put(
        "/api/system/settings",
        json={
            "preferred_size_mb": 1000,
            "max_storage_gb": 10.0,
            "confirm_large_downloads": True,
            "auto_add_on_scan": False,
            "log_level": "debug",
            "history_retention_days": 30,
            "default_request_user": "family",
        },
    )
    assert upd.status_code == 200, upd.text
    cfg = upd.json()
    assert cfg["preferred_size_mb"] == 1000
    assert cfg["max_storage_gb"] == 10.0
    assert cfg["auto_add_on_scan"] is False
    assert cfg["log_level"] == "debug"
    assert cfg["history_retention_days"] == 30
    assert cfg["default_request_user"] == "family"

    # Below both thresholds (1 GB < 2 GB preferred*2, < 5 GB storage*0.5)
    g_ok = (await client.get("/api/system/download-guard?size_bytes=1073741824&media_type=movie")).json()
    assert g_ok["needs_confirmation"] is False

    # 2.5 GB >= 2x preferred (2000 MB) -> triggers confirmation
    g_pref = (await client.get("/api/system/download-guard?size_bytes=2684354560&media_type=movie")).json()
    assert g_pref["needs_confirmation"] is True
    assert any("preferred size" in r for r in g_pref["reasons"])

    # 6 GB >= 50% of 10 GB max storage -> triggers confirmation
    g_stor = (await client.get("/api/system/download-guard?size_bytes=6442450944&media_type=movie")).json()
    assert g_stor["needs_confirmation"] is True
    assert any("max storage" in r for r in g_stor["reasons"])

    # Auto-search with check_size=true returns candidate for confirmation instead of grabbing
    await client.post(
        "/api/indexers",
        json={"name": "GuardIdx", "protocol": "torznab", "base_url": "http://localhost:9117/api"},
    )
    movie = (await client.post("/api/movies", json={"title": "Huge Movie", "year": 2024})).json()

    async def _mock_search_all(self, indexers, **kwargs):
        return [
            ReleaseResult(
                indexer_id=1,
                indexer_name="GuardIdx",
                protocol="torznab",
                title="Huge.Movie.2024.2160p.REMUX.mkv",
                guid="huge-1",
                download_url="magnet:?xt=urn:btih:huge1",
                info_hash="aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
                size_bytes=6 * 1024 * 1024 * 1024,
                seeders=25,
                score=500,
                accepted=True,
            ),
            ReleaseResult(
                indexer_id=1,
                indexer_name="GuardIdx",
                protocol="torznab",
                title="Huge.Movie.2024.720p.WEB-DL.x265.mkv",
                guid="small-2",
                download_url="magnet:?xt=urn:btih:small2",
                info_hash="bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb",
                size_bytes=1 * 1024 * 1024 * 1024,
                seeders=18,
                score=400,
                accepted=True,
            ),
        ]

    async def _always_safe(info_hash):
        return True

    monkeypatch.setattr("rendarr.services.requests_service._is_torrent_payload_safe", _always_safe)
    monkeypatch.setattr(IndexerService, "search_all", _mock_search_all)
    search_res = (await client.post(f"/api/movies/{movie['id']}/search?check_size=true")).json()
    assert search_res["grabbed"] is False
    assert search_res["confirmation_required"] is True
    assert search_res["candidate"]["title"] == "Huge.Movie.2024.2160p.REMUX.mkv"
    assert [c["title"] for c in search_res["next_candidates"]] == [
        "Huge.Movie.2024.720p.WEB-DL.x265.mkv"
    ]

    home_html = (await client.get("/")).text
    assert 'id="confirm-alt-btn"' in home_html
    app_js = (await client.get("/static/js/app.js")).text
    assert "Grab Next Best" in app_js


@pytest.mark.asyncio
async def test_edit_profiles_root_folders_and_download_clients(app_client, tmp_path: Path) -> None:
    _, client, _ = app_client

    qp = (await client.get("/api/system/quality-profiles")).json()[0]
    qp_upd = await client.put(
        f"/api/system/quality-profiles/{qp['id']}",
        json={
            "name": f"{qp['name']} Edited",
            "cutoff": "1080p",
            "allowed_qualities": ["2160p", "1080p"],
            "upgrade_allowed": False,
            "min_size_mb": 200,
            "max_size_mb": 25000,
        },
    )
    assert qp_upd.status_code == 200
    assert qp_upd.json()["name"].endswith("Edited")
    assert qp_upd.json()["upgrade_allowed"] is False

    sp = (await client.get("/api/system/subtitle-profiles")).json()[0]
    sp_upd = await client.put(
        f"/api/system/subtitle-profiles/{sp['id']}",
        json={"name": f"{sp['name']} Edited", "languages": ["en", "es"]},
    )
    assert sp_upd.status_code == 200
    assert sp_upd.json()["languages"] == ["en", "es"]

    new_dir = tmp_path / "edited_movies"
    rf = (
        await client.post("/api/system/root-folders", json={"path": str(tmp_path / "orig_movies"), "media_type": "movie"})
    ).json()
    rf_upd = await client.put(
        f"/api/system/root-folders/{rf['id']}",
        json={"path": str(new_dir), "media_type": "series", "is_default": True},
    )
    assert rf_upd.status_code == 200
    assert rf_upd.json()["media_type"] == "series"
    assert new_dir.exists()

    dc = (
        await client.post(
            "/api/download-clients",
            json={
                "name": "qBit Test",
                "client_type": "qbittorrent",
                "host": "localhost",
                "port": 8080,
                "password": "secret-pass",
            },
        )
    ).json()
    dc_upd = await client.put(
        f"/api/download-clients/{dc['id']}",
        json={
            "name": "qBit Updated",
            "client_type": "qbittorrent",
            "host": "127.0.0.1",
            "port": 8085,
            "password": "",
            "category_movies": "rendarr-movies",
            "category_tv": "rendarr-tv",
        },
    )
    assert dc_upd.status_code == 200
    assert dc_upd.json()["port"] == 8085
    assert dc_upd.json()["name"] == "qBit Updated"
