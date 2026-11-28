"""Unit tests for qBittorrent and Transmission download clients."""

import json

import httpx
import pytest

from rentarr.models import DownloadClient
from rentarr.services.download_client import QBittorrentClient, TransmissionClient


@pytest.mark.asyncio
async def test_qbittorrent_client(monkeypatch: pytest.MonkeyPatch):
    calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request.url.path)
        if request.url.path == "/api/v2/auth/login":
            return httpx.Response(200, text="Ok.")
        if request.url.path == "/api/v2/app/version":
            return httpx.Response(200, text="v4.6.5")
        if request.url.path == "/api/v2/torrents/add":
            return httpx.Response(200, text="Ok.")
        if request.url.path == "/api/v2/torrents/info":
            return httpx.Response(
                200,
                json=[
                    {
                        "hash": "abc123",
                        "name": "Arrival.2016.1080p",
                        "state": "downloading",
                        "progress": 0.45,
                        "total_size": 2_000_000_000,
                        "eta": 120,
                        "dlspeed": 5_000_000,
                        "save_path": "/downloads",
                        "category": "rentarr-movies",
                    }
                ],
            )
        return httpx.Response(200, text="Ok.")

    transport = httpx.MockTransport(handler)
    orig_client = httpx.AsyncClient
    monkeypatch.setattr(
        httpx,
        "AsyncClient",
        lambda *a, **kw: orig_client(*a, **{**kw, "transport": transport}),
    )

    cfg = DownloadClient(
        name="qBit",
        client_type="qbittorrent",
        host="localhost",
        port=8080,
        username="admin",
        password="pw",
    )
    client = QBittorrentClient(cfg)
    info = await client.test_connection()
    assert info["version"] == "v4.6.5"

    await client.add_torrent("magnet:?xt=urn:btih:abc123", category="rentarr-movies")
    items = await client.list_torrents()
    assert len(items) == 1
    assert items[0].status == "downloading"
    assert items[0].progress == 45.0
    await client.remove_torrent("abc123")
    assert "/api/v2/torrents/delete" in calls


@pytest.mark.asyncio
async def test_transmission_client_session_handshake(monkeypatch: pytest.MonkeyPatch):
    attempt = {"count": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        attempt["count"] += 1
        if not request.headers.get("X-Transmission-Session-Id"):
            return httpx.Response(409, headers={"X-Transmission-Session-Id": "sess-xyz"})
        body = json.loads(request.content.decode())
        method = body["method"]
        if method == "session-get":
            return httpx.Response(200, json={"result": "success", "arguments": {"version": "4.0.5"}})
        if method == "torrent-add":
            return httpx.Response(
                200,
                json={"result": "success", "arguments": {"torrent-added": {"hashString": "hash999"}}},
            )
        if method == "torrent-get":
            return httpx.Response(
                200,
                json={
                    "result": "success",
                    "arguments": {
                        "torrents": [
                            {
                                "id": 1,
                                "hashString": "hash999",
                                "name": "Severance.S02E01",
                                "status": 6,
                                "percentDone": 1.0,
                                "totalSize": 1_000_000,
                                "eta": -1,
                                "rateDownload": 0,
                                "downloadDir": "/downloads",
                                "labels": ["rentarr-tv"],
                                "error": 0,
                            }
                        ]
                    },
                },
            )
        return httpx.Response(200, json={"result": "success", "arguments": {}})

    transport = httpx.MockTransport(handler)
    orig_client = httpx.AsyncClient
    monkeypatch.setattr(
        httpx,
        "AsyncClient",
        lambda *a, **kw: orig_client(*a, **{**kw, "transport": transport}),
    )

    cfg = DownloadClient(name="Tr", client_type="transmission", host="localhost", port=9091)
    client = TransmissionClient(cfg)
    info = await client.test_connection()
    assert info["version"] == "4.0.5"
    assert attempt["count"] == 2

    added_hash = await client.add_torrent("magnet:?xt=urn:btih:hash999", category="rentarr-tv")
    assert added_hash == "hash999"
    torrents = await client.list_torrents(category="rentarr-tv")
    assert len(torrents) == 1
    assert torrents[0].status == "completed"
