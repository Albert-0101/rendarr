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


@pytest.mark.asyncio
async def test_additional_download_clients_and_api_creation(app_client, monkeypatch: pytest.MonkeyPatch):
    from rendarr.services.download_client import (
        Aria2Client,
        DelugeClient,
        NzbgetClient,
        RTorrentClient,
        SabnzbdClient,
        get_download_client,
    )

    _, app_http, _ = app_client

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == "/json":
            body = json.loads(request.content.decode())
            m = body["method"]
            if m == "auth.login":
                return httpx.Response(200, json={"result": True, "error": None})
            if m == "daemon.info":
                return httpx.Response(200, json={"result": "2.1.1", "error": None})
            if m == "core.add_torrent_magnet":
                return httpx.Response(200, json={"result": "deluge-hash-1", "error": None})
            if m == "web.update_ui":
                return httpx.Response(
                    200,
                    json={
                        "result": {
                            "torrents": {
                                "deluge-hash-1": {
                                    "name": "Dune.2021",
                                    "state": "Downloading",
                                    "progress": 50.0,
                                    "total_size": 2_000_000_000,
                                    "eta": 60,
                                    "download_payload_rate": 1_000_000,
                                    "save_path": "/dl",
                                    "label": "rendarr-movies",
                                }
                            }
                        },
                        "error": None,
                    },
                )
            return httpx.Response(200, json={"result": None, "error": None})

        if path == "/jsonrpc":
            body = json.loads(request.content.decode())
            m = body["method"]
            if m == "aria2.getVersion":
                return httpx.Response(200, json={"result": {"version": "1.37.0"}})
            if m == "aria2.addUri":
                return httpx.Response(200, json={"result": "gid-1"})
            if m == "version":
                return httpx.Response(200, json={"result": "21.1"})
            return httpx.Response(200, json={"result": []})

        if path == "/RPC2":
            return httpx.Response(
                200,
                text=(
                    '<?xml version="1.0"?><methodResponse><params>'
                    "<param><value><string>0.9.8</string></value></param>"
                    "</params></methodResponse>"
                ),
            )

        if path == "/api":
            mode = request.url.params.get("mode")
            if mode == "version":
                return httpx.Response(200, json={"version": "4.2.1"})
            if mode == "addurl":
                return httpx.Response(200, json={"status": True, "nzo_ids": ["SABnzbd_nzo_1"]})
            return httpx.Response(200, json={"queue": {"slots": []}, "history": {"slots": []}})

        return httpx.Response(200, json={})

    transport = httpx.MockTransport(handler)
    orig_client = httpx.AsyncClient
    monkeypatch.setattr(
        httpx,
        "AsyncClient",
        lambda *a, **kw: orig_client(*a, **{**kw, "transport": transport}),
    )

    deluge = get_download_client(
        DownloadClient(name="Deluge", client_type="deluge", host="localhost", port=8112, password="pw")
    )
    assert isinstance(deluge, DelugeClient)
    assert (await deluge.test_connection())["version"] == "2.1.1"
    assert await deluge.add_torrent("magnet:?xt=urn:btih:deluge-hash-1", "rendarr-movies") == "deluge-hash-1"
    assert (await deluge.list_torrents("rendarr-movies"))[0].status == "downloading"

    aria2 = get_download_client(
        DownloadClient(name="Aria2", client_type="aria2", host="localhost", port=6800, password="tok")
    )
    assert isinstance(aria2, Aria2Client)
    assert (await aria2.test_connection())["version"] == "1.37.0"
    assert await aria2.add_torrent("magnet:?xt=urn:btih:abc") == "gid-1"

    rt = get_download_client(
        DownloadClient(name="rTorrent", client_type="rtorrent", host="localhost", port=8080)
    )
    assert isinstance(rt, RTorrentClient)
    assert (await rt.test_connection())["version"] == "0.9.8"

    sab = get_download_client(
        DownloadClient(name="SABnzbd", client_type="sabnzbd", host="localhost", port=8080, password="key")
    )
    assert isinstance(sab, SabnzbdClient)
    assert (await sab.test_connection())["version"] == "4.2.1"
    assert await sab.add_torrent("https://nzb.example/1.nzb", "movies") == "SABnzbd_nzo_1"

    nzb = get_download_client(
        DownloadClient(name="NZBGet", client_type="nzbget", host="localhost", port=6789)
    )
    assert isinstance(nzb, NzbgetClient)
    assert (await nzb.test_connection())["version"] == "21.1"

    # Verify API accepts all new client types and /downloads page renders them
    client_ports = [
        ("deluge", 8112),
        ("aria2", 6800),
        ("rtorrent", 8080),
        ("sabnzbd", 8080),
        ("nzbget", 6789),
    ]
    for c_type, port in client_ports:
        resp = await app_http.post(
            "/api/download-clients",
            json={"name": f"Test-{c_type}", "client_type": c_type, "host": "localhost", "port": port},
        )
        assert resp.status_code == 201, resp.text

    dl_html = (await app_http.get("/downloads")).text
    for c_type in ("deluge", "aria2", "rtorrent", "sabnzbd", "nzbget"):
        assert f'value="{c_type}"' in dl_html
