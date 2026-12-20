"""Integration tests for file importer, library scanner, and subtitle tracking."""

from pathlib import Path

import pytest
from sqlalchemy import select

from rendarr.models import Episode, Movie, RootFolder, Series
from rendarr.services.importer import (
    import_episode_file,
    import_movie_file,
    scan_library,
    scan_sidecar_subtitles,
)
from rendarr.services.metadata import MetadataItem, MetadataService
from rendarr.services.subtitles import list_missing_subtitles


@pytest.mark.asyncio
async def test_import_movie_and_missing_subtitles(app_client):
    app, _, tmp_path = app_client
    downloads = tmp_path / "downloads"
    downloads.mkdir()
    src_dir = downloads / "Arrival.2016.1080p.BluRay.x265-SPARKS"
    src_dir.mkdir()
    video_file = src_dir / "Arrival.2016.1080p.BluRay.x265-SPARKS.mkv"
    video_file.write_bytes(b"video-bytes" * 100)

    async with app.state.db.session_factory() as session:
        movie = Movie(title="Arrival", year=2016, monitored=True)
        session.add(movie)
        await session.commit()
        await session.refresh(movie)

        target = await import_movie_file(session, movie, src_dir)
        assert target is not None
        assert target.exists()
        assert movie.has_file is True
        assert movie.quality == "Bluray-1080p"

        # Before adding .srt, English subtitle should be reported missing
        missing = await list_missing_subtitles(session)
        assert len(missing) == 1
        assert missing[0]["missing_languages"] == ["en"]

        # Write sidecar .en.srt and re-scan library
        srt_path = target.with_name(f"{target.stem}.en.srt")
        srt_path.write_text("1\n00:00:01,000 --> 00:00:02,000\nHello\n", encoding="utf-8")
        assert scan_sidecar_subtitles(target) == ["en"]

        await scan_library(session)
        missing_after = await list_missing_subtitles(session)
        assert missing_after == []


@pytest.mark.asyncio
async def test_import_episode_and_disk_scan(app_client):
    app, _, tmp_path = app_client
    dl_file = tmp_path / "Severance.S01E01.1080p.WEB-DL.x264-NTb.mkv"
    dl_file.write_bytes(b"ep-bytes" * 50)

    async with app.state.db.session_factory() as session:
        series = Series(title="Severance", year=2022, season_folder=True)
        session.add(series)
        await session.flush()
        ep = Episode(series_id=series.id, season_number=1, episode_number=1, title="Good News About Hell")
        session.add(ep)
        await session.commit()

        target = await import_episode_file(session, series, ep, dl_file)
        assert target is not None
        assert "Season 01" in str(target)
        assert ep.has_file is True
        assert ep.quality == "WEBDL-1080p"

        # Verify scan_library preserves valid files and detects root folder
        rf_count = len((await session.execute(RootFolder.__table__.select())).all())
        assert rf_count >= 2
        res = await scan_library(session)
        assert res["movies_updated"] == 0


@pytest.mark.asyncio
async def test_scan_library_auto_adds_missing_movies_and_series_from_disk(app_client, monkeypatch):
    app, client, _ = app_client

    async def _no_net_search(*args, **kwargs):
        return []

    monkeypatch.setattr(MetadataService, "search", _no_net_search)

    async with app.state.db.session_factory() as session:
        rfs = list((await session.execute(select(RootFolder))).scalars().all())
        movie_root = next(Path(rf.path) for rf in rfs if rf.media_type == "movie")
        series_root = next(Path(rf.path) for rf in rfs if rf.media_type == "series")

        # Movies on disk missing from library
        m1_dir = movie_root / "The Matrix (1999)"
        m1_dir.mkdir(parents=True, exist_ok=True)
        (m1_dir / "The Matrix (1999).mkv").write_bytes(b"matrix-main" * 50)
        (m1_dir / "The Matrix (1999).en.srt").write_text(
            "1\n00:00:01,000 --> 00:00:02,000\nWake up\n", encoding="utf-8"
        )
        (m1_dir / "The.Matrix.1999.sample.mkv").write_bytes(b"sample" * 10)
        (m1_dir / "Behind the Scenes.mkv").write_bytes(b"extra" * 5)

        m2_dir = movie_root / "Inception (2010)"
        m2_dir.mkdir(parents=True, exist_ok=True)
        (m2_dir / "Inception.2010.1080p.BluRay.x264-GROUP.mkv").write_bytes(b"inception" * 50)

        # Series on disk missing from library (various naming conventions)
        bb_dir = series_root / "Breaking Bad" / "Season 01"
        bb_dir.mkdir(parents=True, exist_ok=True)
        (bb_dir / "Breaking Bad - S01E01 - Pilot.mkv").write_bytes(b"bb1" * 20)
        (bb_dir / "S01E02 - Cats in the Bag.mkv").write_bytes(b"bb2" * 20)

        dark_dir = series_root / "Dark (2017)" / "Season 01"
        dark_dir.mkdir(parents=True, exist_ok=True)
        (dark_dir / "01 - Secrets.mkv").write_bytes(b"dark1" * 20)

        bear_dir = series_root / "The Bear"
        bear_dir.mkdir(parents=True, exist_ok=True)
        (bear_dir / "The.Bear.S01E01-E02.1080p.WEB-DL.mkv").write_bytes(b"bear" * 20)

        res = await scan_library(session)
        assert res["movies_added"] == 2
        assert res["series_added"] == 3
        assert res["episodes_updated"] == 5

        movies = list((await session.execute(select(Movie).order_by(Movie.title.asc()))).scalars().all())
        assert [m.title for m in movies] == ["Inception", "The Matrix"]
        assert movies[0].year == 2010
        assert movies[0].quality == "Bluray-1080p"
        assert movies[0].has_file is True
        assert movies[1].year == 1999
        assert movies[1].subtitles_found == ["en"]

        series = list((await session.execute(select(Series).order_by(Series.title.asc()))).scalars().all())
        assert [s.title for s in series] == ["Breaking Bad", "Dark", "The Bear"]
        dark = next(s for s in series if s.title == "Dark")
        assert dark.year == 2017

        episodes = list((await session.execute(select(Episode))).scalars().all())
        assert len(episodes) == 5
        assert all(e.has_file for e in episodes)

        # Re-scanning is idempotent and does not duplicate movies or series
        res_again = await scan_library(session)
        assert res_again["movies_added"] == 0
        assert res_again["series_added"] == 0
        assert res_again["movies_updated"] == 0
        assert res_again["episodes_updated"] == 0

    movies_api = (await client.get("/api/movies")).json()
    assert len(movies_api) == 2
    series_api = (await client.get("/api/series")).json()
    assert len(series_api) == 3


@pytest.mark.asyncio
async def test_disk_scan_api_enriches_metadata_and_adds_missing_episode_to_existing_series(
    app_client, monkeypatch
):
    app, client, _ = app_client

    async def _mock_search(self, query: str, media_type: str = "multi", page: int = 1):
        if "arrival" in query.lower() and media_type == "movie":
            return [
                {
                    "media_type": "movie",
                    "imdb_id": "tt2543164",
                    "title": "Arrival",
                    "year": 2016,
                    "poster_url": "https://img.example/arrival.jpg",
                }
            ]
        if "severance" in query.lower() and media_type == "series":
            return [
                {
                    "media_type": "series",
                    "imdb_id": "tt11280740",
                    "title": "Severance",
                    "year": 2022,
                    "poster_url": "https://img.example/severance.jpg",
                }
            ]
        return []

    async def _mock_movie_details(self, tmdb_id=None, *, imdb_id=None, title=None):
        if imdb_id == "tt2543164":
            return MetadataItem(
                media_type="movie",
                imdb_id="tt2543164",
                title="Arrival",
                year=2016,
                overview="Linguist communicates with aliens.",
                genres=["Sci-Fi", "Drama"],
                poster_url="https://img.example/arrival.jpg",
            )
        return None

    async def _mock_series_details(self, tmdb_id=None, *, imdb_id=None, title=None):
        if imdb_id == "tt11280740":
            return MetadataItem(
                media_type="series",
                imdb_id="tt11280740",
                title="Severance",
                year=2022,
                overview="Work-life balance taken literally.",
                genres=["Thriller", "Sci-Fi"],
                poster_url="https://img.example/severance.jpg",
                episodes=[
                    {
                        "season_number": 1,
                        "episode_number": 1,
                        "title": "Good News About Hell",
                        "overview": "",
                        "air_date": None,
                        "monitored": True,
                    },
                    {
                        "season_number": 1,
                        "episode_number": 2,
                        "title": "Half Loop",
                        "overview": "",
                        "air_date": None,
                        "monitored": True,
                    },
                ],
            )
        return None

    monkeypatch.setattr(MetadataService, "search", _mock_search)
    monkeypatch.setattr(MetadataService, "get_movie_details", _mock_movie_details)
    monkeypatch.setattr(MetadataService, "get_series_details", _mock_series_details)

    async with app.state.db.session_factory() as session:
        rfs = list((await session.execute(select(RootFolder))).scalars().all())
        movie_root = next(Path(rf.path) for rf in rfs if rf.media_type == "movie")
        series_root = next(Path(rf.path) for rf in rfs if rf.media_type == "series")

        # Existing series without episodes seeded yet -> disk scan should create Episode row
        existing_series = Series(title="Existing Show", year=2020)
        session.add(existing_series)
        await session.commit()

        existing_ep_dir = series_root / "Existing Show" / "Season 01"
        existing_ep_dir.mkdir(parents=True, exist_ok=True)
        (existing_ep_dir / "Existing.Show.S01E03.1080p.mkv").write_bytes(b"existing-ep" * 20)

        # Missing movie and missing series on disk
        arrival_dir = movie_root / "Arrival (2016)"
        arrival_dir.mkdir(parents=True, exist_ok=True)
        (arrival_dir / "Arrival (2016).mkv").write_bytes(b"arrival" * 40)

        sev_dir = series_root / "Severance" / "Season 01"
        sev_dir.mkdir(parents=True, exist_ok=True)
        (sev_dir / "Severance - S01E01 - Good News About Hell.mkv").write_bytes(b"sev1" * 40)

    resp = await client.post("/api/system/tasks/library_scan/run")
    assert resp.status_code == 200, resp.text
    result = resp.json()["result"]
    assert result["movies_added"] == 1
    assert result["series_added"] == 1
    assert result["episodes_updated"] == 2
    assert result["movies_searched"] == 0

    movies = (await client.get("/api/movies")).json()
    assert len(movies) == 1
    assert movies[0]["title"] == "Arrival"
    assert movies[0]["imdb_id"] == "tt2543164"
    assert movies[0]["poster_url"] == "https://img.example/arrival.jpg"
    assert movies[0]["has_file"] is True

    series = (await client.get("/api/series")).json()
    sev = next(s for s in series if s["title"] == "Severance")
    assert sev["imdb_id"] == "tt11280740"
    assert sev["episode_count"] == 2
    assert sev["episode_file_count"] == 1

    existing = next(s for s in series if s["title"] == "Existing Show")
    assert existing["episode_count"] == 1
    assert existing["episode_file_count"] == 1


@pytest.mark.asyncio
async def test_stale_root_folder_relinks_file_backfills_poster_and_create_movie_links_disk(
    app_client, monkeypatch
):
    app, client, tmp_path = app_client

    async def _mock_search(self, query: str, media_type: str = "multi", page: int = 1):
        if "tropic thunder" in query.lower():
            return [
                {
                    "media_type": "movie",
                    "imdb_id": "tt0942385",
                    "title": "Tropic Thunder",
                    "year": 2008,
                    "poster_url": "https://img.example/tropic.jpg",
                }
            ]
        if "odyssey" in query.lower():
            return [
                {
                    "media_type": "movie",
                    "imdb_id": "tt33764258",
                    "title": "The Odyssey",
                    "year": 2026,
                    "poster_url": "https://img.example/odyssey.jpg",
                }
            ]
        return []

    async def _mock_movie_details(self, tmdb_id=None, *, imdb_id=None, title=None):
        if imdb_id == "tt0942385":
            return MetadataItem(
                media_type="movie",
                imdb_id="tt0942385",
                title="Tropic Thunder",
                year=2008,
                overview="Actors in a war film.",
                poster_url="https://img.example/tropic.jpg",
            )
        if imdb_id == "tt33764258":
            return MetadataItem(
                media_type="movie",
                imdb_id="tt33764258",
                title="The Odyssey",
                year=2026,
                overview="Odysseus returns home.",
                poster_url="https://img.example/odyssey.jpg",
            )
        return None

    monkeypatch.setattr(MetadataService, "search", _mock_search)
    monkeypatch.setattr(MetadataService, "get_movie_details", _mock_movie_details)

    async with app.state.db.session_factory() as session:
        rfs = list((await session.execute(select(RootFolder))).scalars().all())
        movie_rf = next(rf for rf in rfs if rf.media_type == "movie")
        actual_movie_root = Path(movie_rf.path)

        # Put both movies on disk under data_dir/media/movies
        tt_dir = actual_movie_root / "Tropic Thunder (2008)"
        tt_dir.mkdir(parents=True, exist_ok=True)
        (tt_dir / "Tropic Thunder (2008).mp4").write_bytes(b"tropic-video" * 30)

        od_dir = actual_movie_root / "The Odyssey (2026) (2026)"
        od_dir.mkdir(parents=True, exist_ok=True)
        (od_dir / "The Odyssey (2026) (2026).mp4").write_bytes(b"odyssey-video" * 30)

        # Simulate stale root folder path & stale movie file path without poster
        movie_rf.path = str(tmp_path / "old_dir" / "media" / "movies")
        stale_path = (
            tmp_path
            / "old_dir"
            / "media"
            / "movies"
            / "Tropic Thunder (2008)"
            / "Tropic Thunder (2008).mp4"
        )
        stale_movie = Movie(
            title="Tropic Thunder",
            year=2008,
            has_file=False,
            file_path=str(stale_path),
            quality="Bluray-720p",
            poster_url=None,
        )
        session.add(stale_movie)
        await session.commit()

        res = await scan_library(session)
        assert res["movies_updated"] == 1
        assert res["movies_added"] == 1

    movies = (await client.get("/api/movies")).json()
    tt = next(m for m in movies if m["title"] == "Tropic Thunder")
    assert tt["has_file"] is True
    assert tt["playable"] is True
    assert tt["quality"] == "Bluray-720p"
    assert tt["poster_url"] == "https://img.example/tropic.jpg"

    od = next(m for m in movies if m["title"] == "The Odyssey")
    assert od["has_file"] is True
    assert od["playable"] is True
    assert od["poster_url"] == "https://img.example/odyssey.jpg"

    # Also verify POST /api/movies links existing disk file & fetches poster immediately
    async with app.state.db.session_factory() as session:
        await session.delete(await session.get(Movie, od["id"]))
        await session.commit()

    created = await client.post("/api/movies", json={"title": "The Odyssey", "year": 2026})
    assert created.status_code == 201, created.text
    created_data = created.json()
    assert created_data["has_file"] is True
    assert created_data["playable"] is True
    assert created_data["poster_url"] == "https://img.example/odyssey.jpg"


@pytest.mark.asyncio
async def test_tv_series_separated_by_folder_in_library_folder(app_client, monkeypatch):
    app, client, _ = app_client

    async def _no_net_search(*args, **kwargs):
        return []

    monkeypatch.setattr(MetadataService, "search", _no_net_search)

    async with app.state.db.session_factory() as session:
        rfs = list((await session.execute(select(RootFolder))).scalars().all())
        series_root = next(Path(rf.path) for rf in rfs if rf.media_type == "series")

        # 1. Loose files + sidecar subtitle directly in TV library root
        loose_silo = series_root / "Silo.S01E01.1080p.WEB-DL.mkv"
        loose_silo.write_bytes(b"silo-ep1" * 20)
        loose_silo_sub = series_root / "Silo.S01E01.1080p.WEB-DL.en.srt"
        loose_silo_sub.write_text("1\n00:00:01,000 --> 00:00:02,000\nWool\n", encoding="utf-8")

        # 2. Season folder directly in TV root (missing series folder)
        season_only_dir = series_root / "Season 02"
        season_only_dir.mkdir(parents=True, exist_ok=True)
        season_only_file = season_only_dir / "Dark.Matter.2024.S02E01.720p.WEB-DL.mkv"
        season_only_file.write_bytes(b"dm-ep1" * 20)

        # 3. Per-episode release subfolder directly in TV root
        rel_dir = series_root / "Lanterns.S01E01.720p.WEB-DL-NTb"
        rel_dir.mkdir(parents=True, exist_ok=True)
        rel_file = rel_dir / "Lanterns.S01E01.720p.WEB-DL-NTb.mkv"
        rel_file.write_bytes(b"lanterns-ep1" * 20)
        subs_dir = rel_dir / "Subs"
        subs_dir.mkdir(parents=True, exist_ok=True)
        (subs_dir / "English.srt").write_text("1\n00:00:01,000 --> 00:00:02,000\nRing\n", encoding="utf-8")

        # 4. Already-tracked multi-episode file sitting loose in TV root
        tracked_series = Series(title="Tracked Show", year=2023, season_folder=False)
        session.add(tracked_series)
        await session.flush()
        tracked_loose = series_root / "Tracked.Show.S01E01-E02.1080p.mkv"
        tracked_loose.write_bytes(b"tracked-multi" * 20)
        ep1 = Episode(
            series_id=tracked_series.id,
            season_number=1,
            episode_number=1,
            title="Ep 1",
            has_file=True,
            file_path=str(tracked_loose),
        )
        ep2 = Episode(
            series_id=tracked_series.id,
            season_number=1,
            episode_number=2,
            title="Ep 2",
            has_file=True,
            file_path=str(tracked_loose),
        )
        session.add_all([ep1, ep2])
        await session.commit()

        res = await scan_library(session)
        assert res["series_added"] == 3
        assert res["episodes_updated"] == 5

        expected_silo = series_root / "Silo" / "Season 01" / loose_silo.name
        expected_silo_sub = series_root / "Silo" / "Season 01" / loose_silo_sub.name
        expected_dm = series_root / "Dark Matter" / "Season 02" / season_only_file.name
        expected_lanterns = series_root / "Lanterns" / "Season 01" / rel_file.name
        expected_lanterns_sub = (
            series_root / "Lanterns" / "Season 01" / f"{rel_file.stem}.en.srt"
        )
        expected_tracked = series_root / "Tracked Show" / tracked_loose.name

        assert expected_silo.is_file()
        assert expected_silo_sub.is_file()
        assert expected_dm.is_file()
        assert expected_lanterns.is_file()
        assert expected_lanterns_sub.is_file()
        assert expected_tracked.is_file()

        assert not loose_silo.exists()
        assert not loose_silo_sub.exists()
        assert not season_only_dir.exists()
        assert not rel_dir.exists()
        assert not tracked_loose.exists()

        await session.refresh(ep1)
        await session.refresh(ep2)
        assert ep1.file_path == str(expected_tracked)
        assert ep2.file_path == str(expected_tracked)

        # Re-scan is idempotent
        res_again = await scan_library(session)
        assert res_again["series_added"] == 0
        assert res_again["episodes_updated"] == 0

    # 5. Creating a new TV series creates its folder in library root immediately & moves any loose files
    async with app.state.db.session_factory() as session:
        rfs = list((await session.execute(select(RootFolder))).scalars().all())
        series_root = next(Path(rf.path) for rf in rfs if rf.media_type == "series")
        loose_andor = series_root / "Andor.S01E01.1080p.mkv"
        loose_andor.write_bytes(b"andor-ep1" * 20)

    created_series = await client.post("/api/series", json={"title": "Andor", "year": 2022})
    assert created_series.status_code == 201, created_series.text
    assert (series_root / "Andor").is_dir()
    assert (series_root / "Andor" / "Season 01" / "Andor.S01E01.1080p.mkv").is_file()
    assert not (series_root / "Andor.S01E01.1080p.mkv").exists()

    empty_series = await client.post("/api/series", json={"title": "Foundation", "year": 2021})
    assert empty_series.status_code == 201, empty_series.text
    assert (series_root / "Foundation").is_dir()
