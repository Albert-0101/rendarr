"""Tests for first-start onboarding, skip defaults (3 indexers + built-in downloader), and clients."""

from __future__ import annotations

import httpx
import pytest

from rentarr.models import DownloadClient, Indexer
from rentarr.services.download_client import BuiltinTorrentClient
from rentarr.services.indexer import IndexerService


@pytest.mark.asyncio
async def test_onboarding_skip_adds_three_indexers_and_builtin_downloader(app_client):
    _, client, _ = app_client

    # First app start requires onboarding
    status_resp = await client.get("/api/system/onboarding")
    assert status_resp.status_code == 200
    status_data = status_resp.json()
    assert status_data["needs_onboarding"] is True
    assert status_data["onboarding_completed"] is False
    assert status_data["movie_directory"]
    assert status_data["series_directory"]

    # Skip onboarding -> automatically adds default indexers and built-in torrent downloader
    skip_resp = await client.post("/api/system/onboarding/skip")
    assert skip_resp.status_code == 200
    skip_data = skip_resp.json()
    assert skip_data["ok"] is True
    assert skip_data["onboarding_completed"] is True
    assert len(skip_data["indexers_added"]) == 10
    assert skip_data["download_client_added"] is not None

    # Verify indexers and download client exist in DB via API
    indexers = (await client.get("/api/indexers")).json()
    assert len(indexers) == 10
    assert {ix["protocol"] for ix in indexers} == {
        "yts",
        "eztv",
        "apibay",
        "1337x",
        "nyaa",
        "animetosho",
        "subsplease",
        "solidtorrents",
        "bitsearch",
        "archive",
    }

    clients = (await client.get("/api/download-clients")).json()
    assert len(clients) == 1
    assert clients[0]["client_type"] == "builtin"

    # Subsequent checks should NOT show onboarding again
    after_resp = await client.get("/api/system/onboarding")
    assert after_resp.status_code == 200
    assert after_resp.json()["needs_onboarding"] is False
    assert after_resp.json()["onboarding_completed"] is True

    # Calling skip again is idempotent (does not duplicate)
    skip_again = await client.post("/api/system/onboarding/skip")
    assert skip_again.status_code == 200
    assert skip_again.json()["indexers_added"] == []
    assert skip_again.json()["download_client_added"] is None
    assert len((await client.get("/api/indexers")).json()) == 10
    assert len((await client.get("/api/download-clients")).json()) == 1

    # Built-in client connection test and grab into queue work out of the box
    test_dc = await client.post(f"/api/download-clients/{clients[0]['id']}/test")
    assert test_dc.status_code == 200
    assert test_dc.json()["ok"] is True
    assert test_dc.json()["client_type"] == "builtin"

    grab = await client.post(
        "/api/indexers/grab",
        json={
            "title": "Dune.Part.Two.2024.1080p",
            "download_url": "magnet:?xt=urn:btih:deadbeef1234&dn=Dune+Part+Two",
            "media_type": "movie",
        },
    )
    assert grab.status_code == 201
    assert grab.json()["status"] == "queued"
    assert grab.json()["external_id"] == "deadbeef1234"


@pytest.mark.asyncio
async def test_onboarding_complete_custom_setup(app_client, tmp_path):
    _, client, _ = app_client
    custom_movies = tmp_path / "custom_movies"
    custom_tv = tmp_path / "custom_tv"

    resp = await client.post(
        "/api/system/onboarding/complete",
        json={
            "movie_directory": str(custom_movies),
            "series_directory": str(custom_tv),
            "add_default_indexers": False,
            "indexer": {
                "name": "MyProwlarr",
                "protocol": "torznab",
                "base_url": "http://localhost:9696/1/api",
                "api_key": "abc123",
            },
            "download_client": {
                "name": "MyQbit",
                "client_type": "qbittorrent",
                "host": "localhost",
                "port": 8080,
            },
        },
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["ok"] is True
    assert custom_movies.exists()
    assert custom_tv.exists()
    assert data["indexers_added"] == ["MyProwlarr"]
    assert data["download_client_added"] == "MyQbit"

    roots = (await client.get("/api/system/root-folders")).json()
    paths = {r["media_type"]: r["path"] for r in roots}
    assert paths["movie"] == str(custom_movies.resolve())
    assert paths["series"] == str(custom_tv.resolve())

    after = (await client.get("/api/system/onboarding")).json()
    assert after["needs_onboarding"] is False

    # Base template renders the onboarding dialog and Skip button
    home = await client.get("/")
    assert home.status_code == 200
    assert 'id="onboarding-dialog"' in home.text
    assert 'id="ob-skip-btn"' in home.text


@pytest.mark.asyncio
async def test_builtin_torrent_client_lifecycle(tmp_path):
    cfg = DownloadClient(name="Built-in", client_type="builtin", host="localhost", port=6881)
    client = BuiltinTorrentClient(cfg, data_dir=tmp_path)

    conn = await client.test_connection()
    assert conn["ok"] is True
    assert conn["client_type"] == "builtin"

    ext_id = await client.add_torrent(
        "magnet:?xt=urn:btih:0123456789abcdef&dn=Arrival.2016.1080p",
        category="rentarr-movies",
    )
    assert ext_id == "0123456789abcdef"

    torrents = await client.list_torrents(category="rentarr-movies")
    assert len(torrents) == 1
    assert torrents[0].title == "Arrival.2016.1080p"
    assert torrents[0].status == "queued"

    await client.remove_torrent(ext_id)
    assert await client.list_torrents() == []


@pytest.mark.asyncio
async def test_public_indexer_protocols_yts_eztv_apibay(monkeypatch: pytest.MonkeyPatch):
    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if "yts.mx" in url:
            return httpx.Response(
                200,
                json={
                    "status": "ok",
                    "data": {
                        "movies": [
                            {
                                "title_long": "Arrival (2016)",
                                "torrents": [
                                    {
                                        "hash": "yts111",
                                        "quality": "1080p",
                                        "type": "bluray",
                                        "seeds": 25,
                                        "peers": 4,
                                        "size_bytes": 1_800_000_000,
                                    }
                                ],
                            }
                        ]
                    },
                },
            )
        if "eztv.re" in url:
            return httpx.Response(
                200,
                json={
                    "torrents": [
                        {
                            "id": 1,
                            "hash": "eztv222",
                            "title": "Severance S01E01 1080p WEB-DL",
                            "magnet_url": "magnet:?xt=urn:btih:eztv222",
                            "size_bytes": "1500000000",
                            "seeds": 30,
                            "peers": 5,
                        }
                    ]
                },
            )
        if "apibay.org" in url:
            return httpx.Response(
                200,
                json=[
                    {
                        "id": "99",
                        "name": "Inception.2010.1080p.BluRay.x265",
                        "info_hash": "abc123def456",
                        "size": "2200000000",
                        "seeders": "40",
                        "leechers": "10",
                    }
                ],
            )
        return httpx.Response(404)

    transport = httpx.MockTransport(handler)
    orig_client = httpx.AsyncClient
    monkeypatch.setattr(
        httpx,
        "AsyncClient",
        lambda *a, **kw: orig_client(*a, **{**kw, "transport": transport}),
    )

    svc = IndexerService()
    yts = Indexer(id=1, name="YTS", protocol="yts", base_url="https://yts.mx/api/v2", min_seeders=1)
    eztv = Indexer(id=2, name="EZTV", protocol="eztv", base_url="https://eztv.re/api", min_seeders=1)
    apibay = Indexer(id=3, name="APIBay", protocol="apibay", base_url="https://apibay.org", min_seeders=1)

    assert (await svc.test_indexer(yts))["ok"] is True
    assert (await svc.test_indexer(eztv))["ok"] is True
    assert (await svc.test_indexer(apibay))["ok"] is True

    yts_res = await svc.search_indexer(yts, query="Arrival", search_type="movie")
    assert len(yts_res) == 1
    assert yts_res[0].info_hash == "yts111"

    eztv_res = await svc.search_indexer(eztv, query="Severance", search_type="tvsearch")
    assert len(eztv_res) == 1
    assert eztv_res[0].info_hash == "eztv222"

    apibay_res = await svc.search_indexer(apibay, query="Inception", search_type="search")
    assert len(apibay_res) == 1
    assert apibay_res[0].info_hash == "abc123def456"


@pytest.mark.asyncio
async def test_1337x_indexer_html_parsing_and_anti_bot_block(monkeypatch: pytest.MonkeyPatch):
    def ok_handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path in {"/trending", "/category-search/Dune/Movies/1/"}:
            return httpx.Response(
                200,
                text="""
                <table class="table-list">
                  <tbody>
                    <tr>
                      <td class="coll-1 name">
                        <a href="/sub/42/0/" class="icon">icon</a>
                        <a href="/torrent/12345/Dune-Part-Two-2024-1080p-BluRay/"
                          >Dune.Part.Two.2024.1080p.BluRay.x265</a>
                      </td>
                      <td class="coll-2 seeds">64</td>
                      <td class="coll-3 leeches">8</td>
                      <td class="coll-4 size">2.4 GB<span class="seeds">64</span></td>
                    </tr>
                  </tbody>
                </table>
                """,
            )
        if path == "/torrent/12345/Dune-Part-Two-2024-1080p-BluRay/":
            return httpx.Response(
                200,
                text='<a href="magnet:?xt=urn:btih:1337hash999&dn=Dune.Part.Two">Magnet</a>',
            )
        return httpx.Response(404)

    transport = httpx.MockTransport(ok_handler)
    orig_client = httpx.AsyncClient
    monkeypatch.setattr(
        httpx,
        "AsyncClient",
        lambda *a, **kw: orig_client(*a, **{**kw, "transport": transport}),
    )

    svc = IndexerService()
    x1337 = Indexer(id=4, name="1337x", protocol="1337x", base_url="https://1337x.to", min_seeders=1)
    assert (await svc.test_indexer(x1337))["ok"] is True

    releases = await svc.search_indexer(x1337, query="Dune", search_type="movie")
    assert len(releases) == 1
    assert releases[0].info_hash == "1337hash999"
    assert releases[0].seeders == 64
    assert releases[0].size_bytes == int(2.4 * 1024**3)

    # Anti-bot challenge (403/503) raises a clear error without bypassing
    blocked_transport = httpx.MockTransport(
        lambda req: httpx.Response(403, text="<html><title>Just a moment...</title></html>")
    )
    monkeypatch.setattr(
        httpx,
        "AsyncClient",
        lambda *a, **kw: orig_client(*a, **{**kw, "transport": blocked_transport}),
    )
    with pytest.raises(ValueError, match="anti-bot challenge"):
        await svc.test_indexer(x1337)


@pytest.mark.asyncio
async def test_additional_reputable_indexers_nyaa_animetosho_subsplease_solid_bitsearch_archive(
    monkeypatch: pytest.MonkeyPatch,
):
    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if "nyaa.si" in url or "subsplease.org" in url:
            return httpx.Response(
                200,
                text="""<?xml version="1.0" encoding="UTF-8"?>
                <rss version="2.0" xmlns:nyaa="https://nyaa.si/xmlns/nyaa">
                  <channel>
                    <item>
                      <title>[SubsPlease] Frieren - 01 (1080p) [ABCDEF01].mkv</title>
                      <link>https://nyaa.si/view/1</link>
                      <nyaa:seeders>120</nyaa:seeders>
                      <nyaa:leechers>10</nyaa:leechers>
                      <nyaa:infoHash>aaaabbbbccccddddeeee11112222333344445555</nyaa:infoHash>
                      <nyaa:size>1.4 GB</nyaa:size>
                    </item>
                  </channel>
                </rss>""",
            )
        if "feed.animetosho.org" in url:
            return httpx.Response(
                200,
                json=[
                    {
                        "id": 10,
                        "title": "Frieren.S01E01.1080p.WEB-DL",
                        "info_hash": "bbbbccccddddeeee111122223333444455556666",
                        "total_size": 1_200_000_000,
                        "seeders": 35,
                        "leechers": 4,
                    }
                ],
            )
        if "solidtorrents.to" in url:
            return httpx.Response(
                200,
                json={
                    "results": [
                        {
                            "title": "Dune.2021.1080p.BluRay",
                            "infohash": "ccccddddeeee1111222233334444555566667777",
                            "size": 2_000_000_000,
                            "swarm": {"seeders": 50, "leechers": 5},
                        }
                    ]
                },
            )
        if "bitsearch.to" in url:
            return httpx.Response(
                200,
                json={
                    "data": {
                        "torrents": [
                            {
                                "id": 5,
                                "name": "Arrival.2016.1080p.WEB-DL",
                                "hash": "ddddeeee11112222333344445555666677778888",
                                "size": 1_800_000_000,
                                "seeders": 44,
                                "leechers": 6,
                            }
                        ]
                    }
                },
            )
        if "archive.org" in url:
            return httpx.Response(
                200,
                json={
                    "response": {
                        "docs": [
                            {
                                "identifier": "night_of_the_living_dead",
                                "title": "Night of the Living Dead (1968) 1080p",
                                "item_size": 1_500_000_000,
                                "downloads": 9000,
                            }
                        ]
                    }
                },
            )
        return httpx.Response(404)

    transport = httpx.MockTransport(handler)
    orig_client = httpx.AsyncClient
    monkeypatch.setattr(
        httpx,
        "AsyncClient",
        lambda *a, **kw: orig_client(*a, **{**kw, "transport": transport}),
    )

    svc = IndexerService()
    nyaa = Indexer(id=5, name="Nyaa", protocol="nyaa", base_url="https://nyaa.si/?page=rss", min_seeders=1)
    tosho = Indexer(
        id=6,
        name="AnimeTosho",
        protocol="animetosho",
        base_url="https://feed.animetosho.org/json",
        min_seeders=1,
    )
    subs = Indexer(
        id=7,
        name="SubsPlease",
        protocol="subsplease",
        base_url="https://subsplease.org/rss/?r=1080",
        min_seeders=1,
    )
    solid = Indexer(
        id=8,
        name="SolidTorrents",
        protocol="solidtorrents",
        base_url="https://solidtorrents.to/api/v1",
        min_seeders=1,
    )
    bit = Indexer(
        id=9, name="Bitsearch", protocol="bitsearch", base_url="https://bitsearch.to/api/v1", min_seeders=1
    )
    arch = Indexer(
        id=10,
        name="Archive",
        protocol="archive",
        base_url="https://archive.org/advancedsearch.php",
        min_seeders=0,
    )

    for ix in [nyaa, tosho, subs, solid, bit, arch]:
        assert (await svc.test_indexer(ix))["ok"] is True

    assert len(await svc.search_indexer(nyaa, query="Frieren")) == 1
    assert len(await svc.search_indexer(tosho, query="Frieren")) == 1
    assert len(await svc.search_indexer(subs, query="Frieren")) == 1
    assert len(await svc.search_indexer(solid, query="Dune")) == 1
    assert len(await svc.search_indexer(bit, query="Arrival")) == 1
    arch_res = await svc.search_indexer(arch, query="Night")
    assert len(arch_res) == 1
    assert arch_res[0].download_url.endswith("_archive.torrent")

