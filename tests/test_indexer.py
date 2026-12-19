"""Unit tests for Torznab/Newznab XML parsing and IndexerService."""

import httpx
import pytest

from rendarr.models import Indexer, QualityProfile
from rendarr.services.indexer import IndexerService, parse_torznab_xml

SAMPLE_TORZNAB_XML = """<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0" xmlns:torznab="http://torznab.com/schemas/2015/feed">
  <channel>
    <title>Mock Indexer</title>
    <item>
      <title>Arrival.2016.1080p.BluRay.x265-SPARKS</title>
      <guid>urn:uuid:111</guid>
      <link>http://indexer.local/dl/111</link>
      <enclosure url="http://indexer.local/dl/111.torrent"
                 length="4294967296" type="application/x-bittorrent" />
      <torznab:attr name="size" value="4294967296" />
      <torznab:attr name="seeders" value="42" />
      <torznab:attr name="peers" value="50" />
      <torznab:attr name="infohash" value="abcdef123456" />
      <torznab:attr name="magneturl" value="magnet:?xt=urn:btih:abcdef123456" />
    </item>
    <item>
      <title>Arrival.2016.480p.DVDRip.x264-LOW</title>
      <guid>urn:uuid:222</guid>
      <link>http://indexer.local/dl/222</link>
      <torznab:attr name="size" value="734003200" />
      <torznab:attr name="seeders" value="2" />
    </item>
  </channel>
</rss>
"""


def test_parse_torznab_xml_extracts_attrs_and_scores():
    qp = QualityProfile(
        name="HD-1080p",
        cutoff="1080p",
        allowed_qualities=["1080p", "720p"],
        min_size_mb=200,
        max_size_mb=20000,
    )
    results = parse_torznab_xml(
        SAMPLE_TORZNAB_XML,
        indexer_id=1,
        indexer_name="MockIdx",
        quality_profile=qp,
        min_seeders=5,
    )
    assert len(results) == 2
    best = results[0]
    assert best.title == "Arrival.2016.1080p.BluRay.x265-SPARKS"
    assert best.accepted is True
    assert best.seeders == 42
    assert best.info_hash == "abcdef123456"
    assert best.download_url.startswith("magnet:?")

    rejected = results[1]
    assert rejected.accepted is False
    assert any("Seeders" in r for r in rejected.rejection_reasons)


@pytest.mark.asyncio
async def test_indexer_service_test_and_search(monkeypatch: pytest.MonkeyPatch):
    caps_xml = (
        '<?xml version="1.0"?><caps><server title="Jackett Mock"/>'
        '<categories><category id="2000" name="Movies"/></categories></caps>'
    )

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.params.get("t") == "caps":
            return httpx.Response(200, text=caps_xml)
        return httpx.Response(200, text=SAMPLE_TORZNAB_XML)

    transport = httpx.MockTransport(handler)
    orig_client = httpx.AsyncClient

    def patched_client(*args, **kwargs):
        kwargs["transport"] = transport
        return orig_client(*args, **kwargs)

    monkeypatch.setattr(httpx, "AsyncClient", patched_client)

    idx = Indexer(
        id=1,
        name="MockJackett",
        protocol="torznab",
        base_url="http://mock.local/torznab",
        api_key="secret",
        categories=[2000],
        enabled=True,
        enable_search=True,
        min_seeders=1,
    )
    svc = IndexerService()
    caps = await svc.test_indexer(idx)
    assert caps["ok"] is True
    assert caps["server_title"] == "Jackett Mock"

    releases = await svc.search_all([idx], query="Arrival", search_type="movie")
    assert len(releases) == 2
    assert releases[0].indexer_name == "MockJackett"


@pytest.mark.asyncio
async def test_indexer_service_sends_browser_user_agent_and_falls_back_to_mirrors(
    monkeypatch: pytest.MonkeyPatch,
):
    seen_headers: list[str] = []
    seen_hosts: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen_headers.append(request.headers.get("user-agent", ""))
        seen_hosts.append(request.url.host)
        if request.url.host == "yts.mx":
            raise httpx.ConnectError("[Errno 11001] getaddrinfo failed", request=request)
        if request.url.host == "yts.bz":
            return httpx.Response(
                200,
                json={
                    "status": "ok",
                    "data": {
                        "movies": [
                            {
                                "title_long": "Inception (2010)",
                                "torrents": [
                                    {
                                        "hash": "ABCDEF1234567890",
                                        "quality": "1080p",
                                        "type": "bluray",
                                        "size_bytes": 2147483648,
                                        "seeds": 50,
                                        "peers": 10,
                                    }
                                ],
                            }
                        ]
                    },
                },
            )
        return httpx.Response(404)

    transport = httpx.MockTransport(handler)
    orig_client = httpx.AsyncClient

    def patched_client(*args, **kwargs):
        kwargs["transport"] = transport
        return orig_client(*args, **kwargs)

    monkeypatch.setattr(httpx, "AsyncClient", patched_client)

    idx = Indexer(
        id=1,
        name="YTS (Movies)",
        protocol="yts",
        base_url="https://yts.mx/api/v2",
        enabled=True,
        enable_search=True,
        min_seeders=1,
    )
    svc = IndexerService()
    releases = await svc.search_all([idx], query="Inception", search_type="movie")
    assert len(releases) == 1
    assert "yts.mx" in seen_hosts
    assert "yts.bz" in seen_hosts
    assert all("Mozilla/5.0" in ua for ua in seen_headers)
    assert idx.last_error is None


@pytest.mark.asyncio
async def test_search_all_records_exception_type_when_message_is_empty(
    monkeypatch: pytest.MonkeyPatch,
):
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("", request=request)

    transport = httpx.MockTransport(handler)
    orig_client = httpx.AsyncClient

    def patched_client(*args, **kwargs):
        kwargs["transport"] = transport
        return orig_client(*args, **kwargs)

    monkeypatch.setattr(httpx, "AsyncClient", patched_client)

    idx = Indexer(
        id=5,
        name="Nyaa",
        protocol="nyaa",
        base_url="https://nyaa.si/?page=rss",
        enabled=True,
        enable_search=True,
        min_seeders=1,
    )
    results = await IndexerService().search_all([idx], query="Frieren")
    assert results == []
    assert idx.last_error == "ReadTimeout"


@pytest.mark.asyncio
async def test_knaben_and_torrentscsv_protocols(monkeypatch: pytest.MonkeyPatch):
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "api.knaben.org":
            return httpx.Response(
                200,
                json={
                    "hits": [
                        {
                            "id": "k1",
                            "title": "Inception.2010.1080p.BluRay.x264-SPARKS",
                            "hash": "ABCDEF1234567890",
                            "magnetUrl": "magnet:?xt=urn:btih:ABCDEF1234567890",
                            "bytes": 4294967296,
                            "seeders": 120,
                            "peers": 15,
                            "date": "2024-07-21T15:47:06+00:00",
                        }
                    ]
                },
            )
        if request.url.host == "torrents-csv.com":
            return httpx.Response(
                200,
                json={
                    "torrents": [
                        {
                            "infohash": "1234567890ABCDEF",
                            "name": "Breaking.Bad.S01E01.1080p.BluRay.x264-GROUP",
                            "size_bytes": 2147483648,
                            "seeders": 85,
                            "leechers": 12,
                            "created_unix": 1700000000,
                        }
                    ]
                },
            )
        return httpx.Response(404)

    transport = httpx.MockTransport(handler)
    orig_client = httpx.AsyncClient

    def patched_client(*args, **kwargs):
        kwargs["transport"] = transport
        return orig_client(*args, **kwargs)

    monkeypatch.setattr(httpx, "AsyncClient", patched_client)

    knaben = Indexer(
        id=1,
        name="Knaben (Movies & TV)",
        protocol="knaben",
        base_url="https://api.knaben.org/v1",
        enabled=True,
        enable_search=True,
        min_seeders=1,
    )
    tcsv = Indexer(
        id=2,
        name="Torrents-CSV (Movies & TV)",
        protocol="torrentscsv",
        base_url="https://torrents-csv.com/service/search",
        enabled=True,
        enable_search=True,
        min_seeders=1,
    )
    svc = IndexerService()
    assert (await svc.test_indexer(knaben))["ok"] is True
    assert (await svc.test_indexer(tcsv))["ok"] is True

    releases = await svc.search_all([knaben, tcsv], query="Inception", search_type="movie")
    assert len(releases) == 2
    assert {r.indexer_name for r in releases} == {"Knaben (Movies & TV)", "Torrents-CSV (Movies & TV)"}


@pytest.mark.asyncio
async def test_auto_search_skips_zero_peer_and_falls_back_on_grab_error(
    app_client, monkeypatch: pytest.MonkeyPatch
):
    from sqlalchemy import select

    from rendarr.models import DownloadClient, DownloadQueueItem, Movie
    from rendarr.schemas import ReleaseResult
    from rendarr.services import requests_service

    app, _, _ = app_client
    releases = [
        ReleaseResult(
            indexer_id=1,
            indexer_name="Mock",
            protocol="yts",
            title="Inception.2010.720p.ZeroPeers",
            guid="g0",
            download_url="magnet:?xt=urn:btih:0000000000000000000000000000000000000000",
            info_hash="0000000000000000000000000000000000000000",
            size_bytes=1024**3,
            seeders=0,
            peers=0,
            score=500,
            accepted=True,
        ),
        ReleaseResult(
            indexer_id=1,
            indexer_name="Mock",
            protocol="yts",
            title="Inception.2010.720p.BrokenMagnet",
            guid="g1",
            download_url="magnet:?xt=urn:btih:1111111111111111111111111111111111111111",
            info_hash="1111111111111111111111111111111111111111",
            size_bytes=1024**3,
            seeders=50,
            peers=10,
            score=450,
            accepted=True,
        ),
        ReleaseResult(
            indexer_id=1,
            indexer_name="Mock",
            protocol="yts",
            title="Inception.2010.720p.Working",
            guid="g2",
            download_url="magnet:?xt=urn:btih:2222222222222222222222222222222222222222",
            info_hash="2222222222222222222222222222222222222222",
            size_bytes=1024**3,
            seeders=30,
            peers=5,
            score=400,
            accepted=True,
        ),
    ]

    async def fake_search_all(self, *args, **kwargs):
        return releases

    class FakeClient:
        async def add_torrent(self, url: str, category: str = "") -> str:
            if "1111111111111111111111111111111111111111" in url:
                raise RuntimeError("Invalid torrent")
            return "ext-working"

    monkeypatch.setattr(IndexerService, "search_all", fake_search_all)
    monkeypatch.setattr(requests_service, "get_download_client", lambda cfg: FakeClient())

    async with app.state.db.session_factory() as session:
        session.add(Indexer(name="Mock", protocol="yts", base_url="https://yts.bz/api/v2", enabled=True))
        session.add(DownloadClient(name="Fake", client_type="qbittorrent", enabled=True))
        movie = Movie(title="Inception", year=2010)
        session.add(movie)
        await session.commit()
        await session.refresh(movie)

        ok = await requests_service.auto_search_and_grab_movie(session, movie)
        assert ok is True

        items = list(
            (await session.execute(select(DownloadQueueItem).order_by(DownloadQueueItem.id)))
            .scalars()
            .all()
        )
        assert [i.title for i in items] == [
            "Inception.2010.720p.BrokenMagnet",
            "Inception.2010.720p.Working",
        ]
        assert items[0].status == "failed"
        assert items[1].status == "queued"


@pytest.mark.asyncio
async def test_download_sync_retries_next_best_release_when_no_peers(
    app_client, monkeypatch: pytest.MonkeyPatch
):
    from sqlalchemy import select

    from rendarr.models import DownloadClient, DownloadQueueItem, Movie
    from rendarr.schemas import ReleaseResult
    from rendarr.services import requests_service
    from rendarr.services import scheduler as sched_mod
    from rendarr.services.download_client import RemoteTorrent

    app, _, _ = app_client
    releases = [
        ReleaseResult(
            indexer_id=1,
            indexer_name="Mock",
            protocol="yts",
            title="Inception.2010.720p.Stalled",
            guid="g1",
            download_url="magnet:?xt=urn:btih:aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
            info_hash="aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
            size_bytes=1024**3,
            seeders=10,
            peers=2,
            score=450,
            accepted=True,
        ),
        ReleaseResult(
            indexer_id=1,
            indexer_name="Mock",
            protocol="yts",
            title="Inception.2010.720p.Healthy",
            guid="g2",
            download_url="magnet:?xt=urn:btih:bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb",
            info_hash="bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb",
            size_bytes=1024**3,
            seeders=25,
            peers=5,
            score=400,
            accepted=True,
        ),
    ]

    deleted: list[str] = []

    class FakeClient:
        async def list_torrents(self):
            return [
                RemoteTorrent(
                    external_id="aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
                    title="Inception.2010.720p.Stalled",
                    status="downloading",
                    progress=0.0,
                    size_bytes=1024**3,
                    eta_seconds=None,
                    download_speed=0,
                    save_path=None,
                    error_message="No peers found from public trackers or DHT",
                )
            ]

        async def remove_torrent(self, external_id: str, delete_files: bool = False):
            deleted.append(external_id)

        async def add_torrent(self, url: str, category: str = "") -> str:
            return "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"

    async def fake_search_all(self, *args, **kwargs):
        return releases

    monkeypatch.setattr(IndexerService, "search_all", fake_search_all)
    monkeypatch.setattr(sched_mod, "get_download_client", lambda cfg: FakeClient())
    monkeypatch.setattr(requests_service, "get_download_client", lambda cfg: FakeClient())

    async with app.state.db.session_factory() as session:
        idx = Indexer(name="Mock", protocol="yts", base_url="https://yts.bz/api/v2", enabled=True)
        dc = DownloadClient(name="Fake", client_type="builtin", enabled=True)
        movie = Movie(title="Inception", year=2010)
        session.add_all([idx, dc, movie])
        await session.flush()
        session.add(
            DownloadQueueItem(
                download_client_id=dc.id,
                external_id="aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
                title="Inception.2010.720p.Stalled",
                media_type="movie",
                movie_id=movie.id,
                indexer_id=idx.id,
                info_hash="aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
                status="downloading",
            )
        )
        await session.commit()

    res = await app.state.scheduler.run_download_sync()
    assert res["retried"] == 1
    assert deleted == ["aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"]

    async with app.state.db.session_factory() as session:
        items = list(
            (await session.execute(select(DownloadQueueItem).order_by(DownloadQueueItem.id)))
            .scalars()
            .all()
        )
        assert len(items) == 2
        assert items[0].status == "failed"
        assert items[1].title == "Inception.2010.720p.Healthy"
        assert items[1].status == "queued"


@pytest.mark.asyncio
async def test_knaben_live_seeders_bitsearch_filtering_and_info_urls(monkeypatch: pytest.MonkeyPatch):
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "api.knaben.org":
            return httpx.Response(
                200,
                json={
                    "hits": [
                        {
                            "id": "k-hdts",
                            "title": (
                                "Avengers.Doomsday.2026.V2.1080p.NEW.SOURCE.HDTS."
                                "CLEAN.English.Mic.Audio.x264-BOTHD"
                            ),
                            "hash": "F2D7C59ED9EFFB3AD2747D8E2E1EBEC15B464230",
                            "magnetUrl": "magnet:?xt=urn:btih:F2D7C59ED9EFFB3AD2747D8E2E1EBEC15B464230",
                            "details": "https://1337x.to/torrent/6780581/Avengers-Doomsday/",
                            "bytes": 4500000000,
                            "seeders": 0,
                            "liveSeeders": 3168,
                            "peers": 0,
                            "livePeers": 2548,
                        }
                    ]
                },
            )
        if request.url.host == "bitsearch.to":
            return httpx.Response(
                200,
                json={
                    "data": {
                        "torrents": [
                            {
                                "id": "6b1ea77cbb8335be8b8c7c08",
                                "infohash": "4FC9188B2D47FB60855CB8FEF837D88C76ECDE0E",
                                "title": "Avengers Doomsday (2026) 1080p AMZN WEB-DL-FLUX",
                                "size": 1559913040,
                                "subCategory": 5,
                                "seeders": 140,
                                "leechers": 218,
                            },
                            {
                                "id": "6b23d22fbb8335be8b90054d",
                                "infohash": "F265A7E3B7A077E425583D6B94145D6865746821",
                                "title": "Avengers Doomsday (2026) 720p HDCAM-OnlyFlix",
                                "size": 1200000000,
                                "subCategory": 2,
                                "seeders": 69,
                                "leechers": 12,
                            },
                        ]
                    }
                },
            )
        if request.url.host == "apibay.org":
            return httpx.Response(
                200,
                json=[
                    {
                        "id": "85379248",
                        "name": "Avengers.Doomsday.2026.1080p.CAM.EN-OnlyFlix",
                        "info_hash": "5BC7D61F5B885FAA4EE301FDD65DDD06819061F1",
                        "seeders": "831",
                        "leechers": "865",
                        "size": "5506573320",
                    }
                ],
            )
        return httpx.Response(404)

    transport = httpx.MockTransport(handler)
    orig_client = httpx.AsyncClient
    monkeypatch.setattr(
        httpx, "AsyncClient", lambda *a, **kw: orig_client(*a, **{**kw, "transport": transport})
    )

    knaben = Indexer(
        id=1,
        name="Knaben",
        protocol="knaben",
        base_url="https://api.knaben.org/v1",
        enabled=True,
        enable_search=True,
        min_seeders=1,
    )
    bitsearch = Indexer(
        id=2,
        name="Bitsearch",
        protocol="bitsearch",
        base_url="https://bitsearch.to/api/v1",
        enabled=True,
        enable_search=True,
        min_seeders=1,
    )
    apibay = Indexer(
        id=3,
        name="APIBay",
        protocol="apibay",
        base_url="https://apibay.org",
        enabled=True,
        enable_search=True,
        min_seeders=1,
    )

    releases = await IndexerService().search_all(
        [knaben, bitsearch, apibay], query="Avengers: Doomsday 2026", search_type="movie"
    )
    assert len(releases) == 3
    by_idx = {r.indexer_name: r for r in releases}
    assert by_idx["Knaben"].seeders == 3168
    assert by_idx["Knaben"].info_url == "https://1337x.to/torrent/6780581/Avengers-Doomsday/"
    assert by_idx["Bitsearch"].title == "Avengers Doomsday (2026) 720p HDCAM-OnlyFlix"
    assert by_idx["Bitsearch"].info_url == "https://bitsearch.to/torrent/6b23d22fbb8335be8b90054d"
    assert by_idx["APIBay"].info_url == "https://thepiratebay.org/description.php?id=85379248"


@pytest.mark.asyncio
async def test_auto_search_skips_malware_trailers_and_wrong_movie_for_doomsday(
    app_client, monkeypatch: pytest.MonkeyPatch
):
    from sqlalchemy import select

    from rendarr.models import DownloadClient, DownloadQueueItem, Movie
    from rendarr.schemas import ReleaseResult
    from rendarr.services import requests_service

    app, _, _ = app_client
    releases = [
        ReleaseResult(
            indexer_id=1,
            indexer_name="Knaben",
            protocol="knaben",
            title="Avengers Doomsday (2026) 1080p AMZN WEB-DL DDP5 1 H 264-FLUX",
            guid="k-flux",
            download_url="magnet:?xt=urn:btih:4FC9188B2D47FB60855CB8FEF837D88C76ECDE0E",
            info_hash="4FC9188B2D47FB60855CB8FEF837D88C76ECDE0E",
            size_bytes=1559913040,
            seeders=140,
            peers=218,
            quality="WEBDL-1080p",
            resolution="1080p",
            source="WEBDL",
            score=500,
            accepted=True,
        ),
        ReleaseResult(
            indexer_id=1,
            indexer_name="Knaben",
            protocol="knaben",
            title="Avengers.Endgame.(2019).[1080p].{Hindi+Eng}.~{DOOMSDAY}~",
            guid="k-endgame",
            download_url="magnet:?xt=urn:btih:AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
            info_hash="AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
            size_bytes=1400 * 1024 * 1024,
            seeders=50,
            peers=10,
            quality="1080p",
            resolution="1080p",
            score=490,
            accepted=True,
        ),
        ReleaseResult(
            indexer_id=1,
            indexer_name="Bitsearch",
            protocol="bitsearch",
            title="Avengers Doomsday Official Trailer 1080p.mp4",
            guid="b-trailer",
            download_url="magnet:?xt=urn:btih:BBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBB",
            info_hash="BBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBB",
            size_bytes=300 * 1024 * 1024,
            seeders=90,
            peers=20,
            quality="1080p",
            resolution="1080p",
            score=450,
            accepted=True,
        ),
        ReleaseResult(
            indexer_id=1,
            indexer_name="Knaben",
            protocol="knaben",
            title="Avengers.Doomsday.2026.V2.1080p.NEW.SOURCE.HDTS.CLEAN.English.Mic.Audio.x264-BOTHD",
            guid="k-bothd",
            download_url="magnet:?xt=urn:btih:F2D7C59ED9EFFB3AD2747D8E2E1EBEC15B464230",
            info_hash="F2D7C59ED9EFFB3AD2747D8E2E1EBEC15B464230",
            size_bytes=4500 * 1024 * 1024,
            seeders=3168,
            peers=2548,
            quality="HDTS-1080p",
            resolution="1080p",
            source="HDTS",
            score=405,
            accepted=False,
            rejection_reasons=["Size 4500 MB exceeds maximum 2000 MB"],
        ),
    ]

    async def fake_search_all(self, *args, **kwargs):
        return releases

    async def fake_payload_safe(info_hash: str | None) -> bool:
        return (info_hash or "").upper() != "4FC9188B2D47FB60855CB8FEF837D88C76ECDE0E"

    class FakeClient:
        async def add_torrent(self, url: str, category: str = "") -> str:
            return "F2D7C59ED9EFFB3AD2747D8E2E1EBEC15B464230"

    monkeypatch.setattr(IndexerService, "search_all", fake_search_all)
    monkeypatch.setattr(requests_service, "_is_torrent_payload_safe", fake_payload_safe)
    monkeypatch.setattr(requests_service, "get_download_client", lambda cfg: FakeClient())

    async with app.state.db.session_factory() as session:
        session.add(
            Indexer(name="Knaben", protocol="knaben", base_url="https://api.knaben.org/v1", enabled=True)
        )
        session.add(DownloadClient(name="Fake", client_type="builtin", enabled=True))
        movie = Movie(title="Avengers: Doomsday", year=2026)
        session.add(movie)
        await session.commit()
        await session.refresh(movie)

        ok = await requests_service.auto_search_and_grab_movie(session, movie)
        assert ok is True

        items = list((await session.execute(select(DownloadQueueItem))).scalars().all())
        assert len(items) == 1
        assert "BOTHD" in items[0].title
