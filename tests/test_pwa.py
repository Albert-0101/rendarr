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
        "/favicon.ico",
        "/static/icons/favicon.ico",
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
    assert '<link rel="icon" href="/favicon.ico"' in page_resp.text
    assert 'navigator.serviceWorker.register("/sw.js"' in page_resp.text
    assert 'id="android-install-banner"' in page_resp.text
    assert 'id="mobile-install-dialog"' in page_resp.text
    assert 'id="sidebar-install-btn"' in page_resp.text

    settings_resp = await client.get("/settings")
    assert settings_resp.status_code == 200
    assert 'id="st-mobile-qr"' in settings_resp.text
    assert 'id="st-mobile-url"' in settings_resp.text


@pytest.mark.asyncio
async def test_mobile_access_endpoint_and_qr_svg(app_client):
    from rendarr.services.qr import render_qr_svg

    svg = render_qr_svg('http://192.168.1.42:7979/?q="test"')
    assert svg.startswith("<svg ")
    assert "&quot;test&quot;" in svg
    assert "<rect " in svg

    # Exercise multi-block QR version (Version 6)
    long_svg = render_qr_svg("https://rendarr.example.com/" + "a" * 90)
    assert long_svg.startswith("<svg ")

    _, client, _ = app_client
    resp = await client.get("/api/system/mobile-access")
    assert resp.status_code == 200
    data = resp.json()
    assert data["recommended_url"].startswith("http")
    assert isinstance(data["lan_urls"], list)
    assert data["qr_svg"].startswith("<svg ")
    assert "localhost_only" in data
