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
    assert 'id="topbar-settings-btn"' in html
    assert '<span>Settings</span>' in html
    assert 'id="settings-dialog"' in html
    assert 'st-advanced-mode' not in html
    assert 'advanced-only' not in html
    assert "settings-modal-sidebar" in html
    for tab in ("general", "automation", "downloads", "livestream", "appearance", "danger"):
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
        "st-remove-completed",
        "st-density",
        "st-landing-page",
        "st-player-quality",
        "st-autoplay-next",
    ):
        assert f'id="{control_id}"' in html
    assert html.count("function bindLocalPref(") == 1
    assert '"livestream"' in html
    assert "syncFallbackCard" in html

    css_resp = await client.get("/static/css/app.css")
    assert css_resp.status_code == 200
    assert '[aria-label^="Close"]' in css_resp.text
    assert "font-size: 24px;" in css_resp.text
