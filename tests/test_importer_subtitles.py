"""Integration tests for file importer, library scanner, and subtitle tracking."""

import pytest

from rendarr.models import Episode, Movie, RootFolder, Series
from rendarr.services.importer import (
    import_episode_file,
    import_movie_file,
    scan_library,
    scan_sidecar_subtitles,
)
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
