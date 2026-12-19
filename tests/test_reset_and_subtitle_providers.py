"""Focused tests for additional subtitle providers and full application reset."""

from __future__ import annotations

from io import BytesIO
from zipfile import ZIP_DEFLATED, ZipFile

import httpx
import pytest
from sqlalchemy import func, select

from rendarr.models import (
    AppSetting,
    DownloadClient,
    DownloadQueueItem,
    Episode,
    HistoryEvent,
    Indexer,
    MediaRequest,
    Movie,
    QualityProfile,
    RootFolder,
    Series,
    SubtitleProfile,
)
from rendarr.services.subtitle_providers import download_provider_subtitle
from rendarr.services.subtitles import SubtitleService


@pytest.mark.asyncio
async def test_searches_subdl_podnapisi_and_subdb(
    monkeypatch: pytest.MonkeyPatch, tmp_path
):
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "api.subdl.com":
            assert request.url.params["api_key"] == "subdl-secret"
            return httpx.Response(
                200,
                json={
                    "subtitles": [
                        {
                            "url": "https://dl.subdl.com/subtitle/7.zip",
                            "language": "English",
                            "release_name": "Arrival.2016.1080p",
                            "downloads": 52,
                        }
                    ]
                },
            )
        if request.url.host == "www.podnapisi.net":
            return httpx.Response(
                200,
                text=(
                    '<table><tr data-language="English"><td>Arrival 2016</td>'
                    '<td><a href="/subtitles/abc/download/">Download</a></td></tr></table>'
                ),
            )
        if request.url.host == "api.thesubdb.com":
            if request.url.params["action"] == "search":
                return httpx.Response(200, text="en")
            return httpx.Response(200, content=b"1\n00:00:01,000 --> 00:00:02,000\nHello\n")
        return httpx.Response(404)

    transport = httpx.MockTransport(handler)
    original_client = httpx.AsyncClient
    monkeypatch.setattr(
        httpx,
        "AsyncClient",
        lambda *args, **kwargs: original_client(*args, **{**kwargs, "transport": transport}),
    )

    video_path = tmp_path / "movie.mkv"
    video_path.write_bytes(b"v" * (128 * 1024))
    results = await SubtitleService(subdl_api_key="subdl-secret").search(
        query="Arrival",
        languages=["en"],
        tmdb_id=329865,
        imdb_id="tt2543164",
        video_path=video_path,
    )

    assert {row.provider for row in results} == {"subdl", "podnapisi", "subdb"}
    assert all(row.language == "en" for row in results)
    assert next(row for row in results if row.provider == "subdl").file_id == (
        "subdl:https://dl.subdl.com/subtitle/7.zip"
    )
    assert next(row for row in results if row.provider == "podnapisi").file_id == (
        "podnapisi:https://www.podnapisi.net/subtitles/abc/download/"
    )
    assert next(row for row in results if row.provider == "subdb").file_id.startswith("subdb:")


@pytest.mark.asyncio
async def test_downloads_zipped_subtitle_and_rejects_untrusted_host(monkeypatch: pytest.MonkeyPatch):
    archive = BytesIO()
    with ZipFile(archive, "w", ZIP_DEFLATED) as zipped:
        zipped.writestr("Arrival.en.srt", "1\n00:00:01,000 --> 00:00:02,000\nHello\n")

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=archive.getvalue())

    transport = httpx.MockTransport(handler)
    original_client = httpx.AsyncClient
    monkeypatch.setattr(
        httpx,
        "AsyncClient",
        lambda *args, **kwargs: original_client(*args, **{**kwargs, "transport": transport}),
    )

    content = await download_provider_subtitle(
        file_id="subdl:https://dl.subdl.com/subtitle/7.zip"
    )
    assert b"Hello" in content
    with pytest.raises(ValueError, match="Invalid subdl"):
        await download_provider_subtitle(file_id="subdl:http://127.0.0.1/private")


@pytest.mark.asyncio
async def test_downloads_subdb_subtitle(monkeypatch: pytest.MonkeyPatch, tmp_path):
    subtitle = b"1\n00:00:01,000 --> 00:00:02,000\nHello from SubDB\n"

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.params["action"] == "download"
        assert request.url.params["hash"] == "0123abcdef987654"
        assert request.url.params["language"] == "en"
        return httpx.Response(200, content=subtitle)

    transport = httpx.MockTransport(handler)
    original_client = httpx.AsyncClient
    monkeypatch.setattr(
        httpx,
        "AsyncClient",
        lambda *args, **kwargs: original_client(*args, **{**kwargs, "transport": transport}),
    )

    video_path = tmp_path / "movie.mkv"
    saved = await SubtitleService().download_to_sidecar(
        file_id="subdb:0123abcdef987654",
        video_path=video_path,
        language="en",
    )
    assert saved.read_bytes() == subtitle


@pytest.mark.asyncio
async def test_full_reset_clears_database_and_preserves_media_files(app_client):
    app, client, tmp_path = app_client
    preserved_file = tmp_path / "existing-media.mkv"
    preserved_file.write_bytes(b"keep this file")
    saved_settings = await client.put(
        "/api/system/settings",
        json={
            "tmdb_api_key": "tmdb-secret",
            "opensubtitles_api_key": "opensubtitles-secret",
            "subdl_api_key": "subdl-secret",
        },
    )
    assert saved_settings.status_code == 200
    assert saved_settings.json()["subdl_api_key"] == "subdl-secret"

    async with app.state.db.session_factory() as session:
        quality = QualityProfile(name="Custom", allowed_qualities=["1080p"])
        subtitles = SubtitleProfile(name="Custom subtitles", languages=["fr"])
        root = RootFolder(path=str(tmp_path / "custom-media"), media_type="movie")
        session.add_all([quality, subtitles, root])
        await session.flush()
        movie = Movie(
            title="Custom movie",
            quality_profile_id=quality.id,
            subtitle_profile_id=subtitles.id,
            root_folder_id=root.id,
        )
        series = Series(title="Custom series", root_folder_id=root.id)
        indexer = Indexer(name="Custom indexer", base_url="https://indexer.invalid", api_key="index-secret")
        download_client = DownloadClient(
            name="Custom client",
            client_type="qbittorrent",
            username="user",
            password="client-secret",
        )
        session.add_all([movie, series, indexer, download_client])
        await session.flush()
        episode = Episode(series_id=series.id, season_number=1, episode_number=1)
        request = MediaRequest(media_type="movie", title="Custom movie", movie_id=movie.id)
        queue_item = DownloadQueueItem(
            download_client_id=download_client.id,
            external_id="queue-1",
            title="Custom movie",
            media_type="movie",
            movie_id=movie.id,
            indexer_id=indexer.id,
        )
        history = HistoryEvent(event_type="test", title="Custom movie")
        session.add_all(
            [
                episode,
                request,
                queue_item,
                history,
            ]
        )
        await session.commit()

    response = await client.post("/api/system/reset", json={"confirmation": "RESET"})
    assert response.status_code == 200
    assert response.json()["ok"] is True
    assert preserved_file.read_bytes() == b"keep this file"

    async with app.state.db.session_factory() as session:
        for model in (
            Movie,
            Series,
            Episode,
            Indexer,
            DownloadClient,
            DownloadQueueItem,
            MediaRequest,
            HistoryEvent,
        ):
            count = (await session.execute(select(func.count()).select_from(model))).scalar_one()
            assert count == 0, model.__name__
        assert (await session.execute(select(func.count()).select_from(QualityProfile))).scalar_one() == 4
        assert (await session.execute(select(func.count()).select_from(SubtitleProfile))).scalar_one() == 2
        assert (await session.execute(select(func.count()).select_from(RootFolder))).scalar_one() == 2
        effective = {row.key: row.value for row in (await session.execute(select(AppSetting))).scalars()}
        assert effective["tmdb_api_key"] == ""
        assert effective["opensubtitles_api_key"] == ""
        assert effective["subdl_api_key"] == ""
        assert effective["movie_naming_format"] == "{Movie Title} ({Release Year})"


@pytest.mark.asyncio
async def test_full_reset_rolls_back_on_seed_error(app_client, monkeypatch: pytest.MonkeyPatch):
    app, client, _ = app_client
    movie_response = await client.post("/api/movies", json={"title": "Keep me"})
    assert movie_response.status_code == 201

    async def fail_seed(*args, **kwargs):
        raise RuntimeError("seed failed")

    monkeypatch.setattr("rendarr.services.reset._seed_defaults", fail_seed)
    response = await client.post("/api/system/reset", json={"confirmation": "RESET"})
    assert response.status_code == 500
    assert "rolled back" in response.json()["detail"]
    assert (await client.get("/api/movies")).json()[0]["title"] == "Keep me"


@pytest.mark.asyncio
async def test_full_reset_requires_explicit_confirmation(app_client):
    _, client, _ = app_client
    response = await client.post("/api/system/reset", json={"confirmation": "NO"})
    assert response.status_code == 422


@pytest.mark.asyncio
async def test_danger_zone_granular_endpoints_and_ui(app_client):
    app, client, _ = app_client
    async with app.state.db.session_factory() as session:
        movie = Movie(title="Arrival")
        series = Series(title="Severance")
        session.add_all([movie, series])
        await session.flush()
        session.add_all(
            [
                Episode(series_id=series.id, season_number=1, episode_number=1),
                MediaRequest(media_type="movie", title="Arrival", movie_id=movie.id),
                HistoryEvent(event_type="grab", title="Arrival"),
            ]
        )
        await session.commit()

    hist_resp = await client.delete("/api/system/history")
    assert hist_resp.status_code == 200
    assert hist_resp.json()["deleted"] == 1
    assert (await client.get("/api/system/history")).json() == []

    lib_resp = await client.delete("/api/system/library")
    assert lib_resp.status_code == 200
    assert lib_resp.json()["ok"] is True
    assert (await client.get("/api/movies")).json() == []
    assert (await client.get("/api/series")).json() == []

    page = await client.get("/settings")
    assert page.status_code == 200
    html = page.text
    order = [
        html.index('id="btn-dz-clear-queue"'),
        html.index('id="btn-dz-clear-history"'),
        html.index('id="btn-dz-clear-library"'),
        html.index('id="btn-full-reset"'),
        html.index('id="btn-dz-reset-browser"'),
    ]
    assert order == sorted(order)


@pytest.mark.asyncio
async def test_default_opensubtitles_api_key_used_without_user_config(
    app_client, monkeypatch: pytest.MonkeyPatch
):
    from rendarr.config import DEFAULT_OPENSUBTITLES_API_KEY, Settings, settings
    from rendarr.services.settings_store import get_effective_settings

    assert Settings(opensubtitles_api_key="").opensubtitles_api_key == DEFAULT_OPENSUBTITLES_API_KEY
    monkeypatch.setattr(settings, "opensubtitles_api_key", DEFAULT_OPENSUBTITLES_API_KEY)

    app, client, _ = app_client
    status_res = await client.get("/api/system/status")
    assert status_res.status_code == 200
    assert status_res.json()["integrations"]["opensubtitles_configured"] is True

    # The built-in key must not be exposed via /api/system/settings.
    settings_res = await client.get("/api/system/settings")
    assert settings_res.status_code == 200
    assert settings_res.json()["opensubtitles_api_key"] == ""

    async with app.state.db.session_factory() as session:
        effective = await get_effective_settings(session)
        assert effective["opensubtitles_api_key"] == DEFAULT_OPENSUBTITLES_API_KEY

    # Saving an empty string in Settings falls back to the built-in key internally while staying hidden.
    clear_res = await client.put("/api/system/settings", json={"opensubtitles_api_key": ""})
    assert clear_res.status_code == 200
    assert clear_res.json()["opensubtitles_api_key"] == ""
    async with app.state.db.session_factory() as session:
        effective = await get_effective_settings(session)
        assert effective["opensubtitles_api_key"] == DEFAULT_OPENSUBTITLES_API_KEY

    # Saving a custom key overrides the built-in key.
    custom_res = await client.put("/api/system/settings", json={"opensubtitles_api_key": "custom-os-key"})
    assert custom_res.status_code == 200
    assert custom_res.json()["opensubtitles_api_key"] == "custom-os-key"

    # Settings UI places the OpenSubtitles override under Advanced options and never embeds the default key.
    page = await client.get("/settings")
    assert page.status_code == 200
    assert DEFAULT_OPENSUBTITLES_API_KEY not in page.text
    assert 'class="field"' in page.text
    assert '<label for="st-os">' in page.text
    assert 'id="btn-dz-delete-media-files"' in page.text


@pytest.mark.asyncio
async def test_delete_all_media_files_from_disk(app_client, tmp_path):
    app, client, _ = app_client

    movies_root = tmp_path / "movies_root"
    movie_dir = movies_root / "Arrival (2016)"
    movie_dir.mkdir(parents=True)
    video_file = movie_dir / "Arrival (2016).mkv"
    video_file.write_bytes(b"video-bytes")
    sub_file = movie_dir / "Arrival (2016).en.srt"
    sub_file.write_text("1\n00:00:01,000 --> 00:00:02,000\nHi\n", encoding="utf-8")
    keep_note = movies_root / "notes.txt"
    keep_note.write_text("keep non-media", encoding="utf-8")

    rf_resp = await client.post(
        "/api/system/root-folders",
        json={"path": str(movies_root), "media_type": "movie", "is_default": True},
    )
    assert rf_resp.status_code == 201

    m_resp = await client.post("/api/movies", json={"title": "Arrival", "year": 2016})
    assert m_resp.status_code == 201
    movie_id = m_resp.json()["id"]

    await client.post("/api/system/scan")

    # Wrong confirmation fails with 422 and leaves files untouched
    bad_resp = await client.post("/api/system/media-files/delete", json={"confirmation": "WRONG"})
    assert bad_resp.status_code == 422
    assert video_file.exists()
    assert sub_file.exists()

    # Valid confirmation deletes all media & subtitle files while preserving root folder and non-media files
    ok_resp = await client.post("/api/system/media-files/delete", json={"confirmation": "DELETE MEDIA"})
    assert ok_resp.status_code == 200
    payload = ok_resp.json()
    assert payload["ok"] is True
    assert payload["files_deleted"] >= 2
    assert payload["bytes_freed"] >= len(b"video-bytes")
    assert not video_file.exists()
    assert not sub_file.exists()
    assert movies_root.is_dir()
    assert keep_note.exists()

    movie_after = (await client.get(f"/api/movies/{movie_id}")).json()
    assert movie_after["has_file"] is False
    assert movie_after["file_path"] is None


@pytest.mark.asyncio
async def test_subtitle_fetch_handles_301_redirects_provider_errors_and_fallbacks(
    app_client, tmp_path, monkeypatch: pytest.MonkeyPatch
):
    app, client, _ = app_client

    video_file = tmp_path / "Inception.2010.1080p.WEB-DL.mkv"
    video_file.write_bytes(b"v" * (128 * 1024))

    m_resp = await client.post("/api/movies", json={"title": "Inception", "year": 2010})
    assert m_resp.status_code == 201
    movie_id = m_resp.json()["id"]

    await client.put("/api/system/settings", json={"opensubtitles_api_key": "test-os-key"})

    async with app.state.db.session_factory() as session:
        m = await session.get(Movie, movie_id)
        m.has_file = True
        m.file_path = str(video_file)
        m.file_size_bytes = video_file.stat().st_size
        await session.commit()

    # 1. Provider failures (e.g. Podnapisi ConnectError + SubDB 404 + OpenSubtitles 503) must NOT 500
    def fail_handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "www.podnapisi.net":
            raise httpx.ConnectError("connection reset", request=request)
        if request.url.host == "api.thesubdb.com":
            return httpx.Response(404)
        return httpx.Response(503)

    orig_client = httpx.AsyncClient
    fail_transport = httpx.MockTransport(fail_handler)
    monkeypatch.setattr(
        httpx,
        "AsyncClient",
        lambda *args, **kwargs: orig_client(*args, **{**kwargs, "transport": fail_transport}),
    )

    auto_none = await client.post(f"/api/movies/{movie_id}/subtitles/auto")
    assert auto_none.status_code == 200
    assert auto_none.json()["source"] == "none"

    dl_none = await client.post(
        "/api/subtitles/download",
        json={"media_type": "movie", "media_id": movie_id, "language": "en"},
    )
    assert dl_none.status_code == 404

    # 2. OpenSubtitles 301 redirect + fallback from failing candidate #1 to working candidate #2
    def redirect_and_fallback_handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if request.url.host == "api.opensubtitles.com" and "/api/v1/subtitles" in url:
            if request.url.params.get("query") == "Inception":
                return httpx.Response(
                    301,
                    headers={"Location": "/api/v1/subtitles?languages=en&query=inception"},
                )
            return httpx.Response(
                200,
                json={
                    "data": [
                        {
                            "attributes": {
                                "language": "en",
                                "release": "Inception.2010.1080p.WEB-DL",
                                "download_count": 900,
                                "files": [{"file_id": 111, "file_name": "bad.srt"}],
                            }
                        },
                        {
                            "attributes": {
                                "language": "en",
                                "release": "Inception.2010.1080p.BluRay",
                                "download_count": 400,
                                "files": [{"file_id": 222, "file_name": "good.srt"}],
                            }
                        },
                    ]
                },
            )
        if request.url.host == "api.opensubtitles.com" and "/api/v1/download" in url:
            if b"111" in request.content:
                return httpx.Response(406, json={"message": "quota"})
            return httpx.Response(200, json={"link": "https://cdn.opensubtitles.com/sub/222.srt"})
        if request.url.host == "cdn.opensubtitles.com":
            return httpx.Response(
                200,
                content=b"1\n00:00:01,000 --> 00:00:03,000\nDream within a dream.\n",
            )
        if request.url.host == "www.podnapisi.net":
            raise httpx.ConnectError("connection reset", request=request)
        return httpx.Response(404)

    ok_transport = httpx.MockTransport(redirect_and_fallback_handler)
    monkeypatch.setattr(
        httpx,
        "AsyncClient",
        lambda *args, **kwargs: orig_client(*args, **{**kwargs, "transport": ok_transport}),
    )

    auto_ok = await client.post(f"/api/movies/{movie_id}/subtitles/auto")
    assert auto_ok.status_code == 200
    assert auto_ok.json()["source"] == "online"
    assert auto_ok.json()["provider"] == "opensubtitles"
    assert len(auto_ok.json()["tracks"]) == 1

    # Also verify /api/subtitles/download succeeds with the fallback candidate
    dl_ok = await client.post(
        "/api/subtitles/download",
        json={"media_type": "movie", "media_id": movie_id, "language": "en"},
    )
    assert dl_ok.status_code == 200
    assert dl_ok.json()["ok"] is True
