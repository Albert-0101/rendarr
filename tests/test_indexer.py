"""Unit tests for Torznab/Newznab XML parsing and IndexerService."""

import httpx
import pytest

from rentarr.models import Indexer, QualityProfile
from rentarr.services.indexer import IndexerService, parse_torznab_xml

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
