"""Unit tests for qBittorrent and Transmission download clients."""

import json

import httpx
import pytest

from rendarr.models import DownloadClient
from rendarr.services.download_client import QBittorrentClient, TransmissionClient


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
                        "category": "rendarr-movies",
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

    await client.add_torrent("magnet:?xt=urn:btih:abc123", category="rendarr-movies")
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
                                "labels": ["rendarr-tv"],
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

    added_hash = await client.add_torrent("magnet:?xt=urn:btih:hash999", category="rendarr-tv")
    assert added_hash == "hash999"
    torrents = await client.list_torrents(category="rendarr-tv")
    assert len(torrents) == 1
    assert torrents[0].status == "completed"


@pytest.mark.asyncio
async def test_queue_detail_endpoint_and_modal_markup(app_client, monkeypatch: pytest.MonkeyPatch):
    from rendarr.api import downloads as downloads_api
    from rendarr.models import DownloadQueueItem
    from rendarr.services.download_client import RemoteTorrent

    app, client, _ = app_client

    class FakeClient:
        async def list_torrents(self, category=None):
            return [
                RemoteTorrent(
                    external_id="hash-detail-1",
                    title="Inception.2010.720p.BluRay",
                    status="downloading",
                    progress=42.5,
                    size_bytes=1073741824,
                    eta_seconds=180,
                    download_speed=2097152,
                    save_path="/tmp/inception.mp4",
                    category="rendarr-movies",
                    seeders=14,
                    leechers=6,
                    availability=100.0,
                    downloaded_bytes=456340275,
                    pieces_completed=425,
                    pieces_total=1000,
                )
            ]

    monkeypatch.setattr(downloads_api, "get_download_client", lambda cfg: FakeClient())

    async with app.state.db.session_factory() as session:
        dc = DownloadClient(name="Built-in", client_type="builtin", enabled=True)
        session.add(dc)
        await session.flush()
        q = DownloadQueueItem(
            download_client_id=dc.id,
            external_id="hash-detail-1",
            title="Inception.2010.720p.BluRay",
            media_type="movie",
            status="downloading",
            progress=40.0,
            size_bytes=1073741824,
            info_hash="hash-detail-1",
        )
        session.add(q)
        await session.commit()
        q_id = q.id

    resp = await client.get(f"/api/queue/{q_id}")
    assert resp.status_code == 200
    data = resp.json()
    assert data["seeders"] == 14
    assert data["leechers"] == 6
    assert data["eta_seconds"] == 180
    assert data["availability"] == 100.0
    assert data["pieces_completed"] == 425
    assert data["pieces_total"] == 1000
    assert data["client_name"] == "Built-in"

    page = await client.get("/downloads")
    assert page.status_code == 200
    assert "queue-detail-dialog" in page.text
    assert "qd-seeders" in page.text
    assert "qd-leechers" in page.text
    assert "qd-availability" in page.text


async def test_queue_pause_and_resume_endpoints(app_client, monkeypatch):
    app, client, _ = app_client
    from rendarr.api import downloads as downloads_api
    from rendarr.models import DownloadClient, DownloadQueueItem

    calls: list[tuple[str, str]] = []

    class FakeClient:
        async def pause_torrent(self, external_id: str) -> None:
            calls.append(("pause", external_id))

        async def resume_torrent(self, external_id: str) -> None:
            calls.append(("resume", external_id))

    monkeypatch.setattr(downloads_api, "get_download_client", lambda cfg: FakeClient())

    async with app.state.db.session_factory() as session:
        dc = DownloadClient(name="Built-in", client_type="builtin", enabled=True)
        session.add(dc)
        await session.flush()
        q = DownloadQueueItem(
            download_client_id=dc.id,
            external_id="hash-pause-1",
            title="Dune.2021.1080p",
            media_type="movie",
            status="downloading",
            progress=25.0,
            download_speed=1024000,
            eta_seconds=90,
            info_hash="hash-pause-1",
        )
        session.add(q)
        await session.commit()
        q_id = q.id

    pause_resp = await client.post(f"/api/queue/{q_id}/pause")
    assert pause_resp.status_code == 200
    paused = pause_resp.json()
    assert paused["status"] == "paused"
    assert paused["download_speed"] == 0
    assert paused["eta_seconds"] is None

    resume_resp = await client.post(f"/api/queue/{q_id}/resume")
    assert resume_resp.status_code == 200
    resumed = resume_resp.json()
    assert resumed["status"] == "queued"

    assert calls == [("pause", "hash-pause-1"), ("resume", "hash-pause-1")]
