"""Tests for Progressive Web App (PWA) manifest, service worker, icons, and meta tags."""

from __future__ import annotations

import pytest


@pytest.mark.asyncio
async def test_pwa_manifest_and_service_worker(app_client):
    _, client, _ = app_client

    manifest_resp = await client.get("/manifest.webmanifest")
    assert manifest_resp.status_code == 200
    assert "application/manifest+json" in manifest_resp.headers["content-type"]
    manifest = manifest_resp.json()
    assert manifest["name"] == "Rendarr — Projection Archive"
    assert manifest["short_name"] == "Rendarr"
    assert manifest["display"] == "standalone"
    assert manifest["start_url"] == "/"
    assert any(icon["sizes"] == "192x192" for icon in manifest["icons"])
    assert any(icon["sizes"] == "512x512" for icon in manifest["icons"])

    sw_resp = await client.get("/sw.js")
    assert sw_resp.status_code == 200
    assert "javascript" in sw_resp.headers["content-type"]
    assert sw_resp.headers.get("service-worker-allowed") == "/"
    assert "rendarr-pwa-v1" in sw_resp.text

    for icon_path in (
        "/static/icons/icon.svg",
        "/static/icons/icon-180.png",
        "/static/icons/icon-192.png",
        "/static/icons/icon-512.png",
        "/static/icons/icon-maskable-512.png",
    ):
        icon_resp = await client.get(icon_path)
        assert icon_resp.status_code == 200
        assert len(icon_resp.content) > 0

    page_resp = await client.get("/")
    assert page_resp.status_code == 200
    assert '<link rel="manifest" href="/manifest.webmanifest">' in page_resp.text
    assert 'navigator.serviceWorker.register("/sw.js"' in page_resp.text
