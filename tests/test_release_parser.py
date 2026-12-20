"""Unit tests for release title parsing and quality scoring."""

from rendarr.services.release_parser import parse_release_title, score_release


def test_parse_movie_release():
    parsed = parse_release_title("Dune.Part.Two.2024.2160p.WEB-DL.DDP5.1.Atmos.H.265-FLUX")
    assert parsed.clean_title == "Dune Part Two"
    assert parsed.year == 2024
    assert parsed.resolution == "2160p"
    assert parsed.source == "WEBDL"
    assert parsed.codec == "x265"
    assert parsed.audio == "Atmos"
    assert parsed.release_group == "FLUX"
    assert parsed.quality == "WEBDL-2160p"


def test_parse_episode_release():
    parsed = parse_release_title("Severance.S02E03.1080p.ATVP.WEB-DL.x264-NTb")
    assert parsed.clean_title == "Severance"
    assert parsed.season == 2
    assert parsed.episodes == [3]
    assert parsed.is_season_pack is False
    assert parsed.resolution == "1080p"
    assert parsed.codec == "x264"
    assert parsed.release_group == "NTb"


def test_parse_season_pack_and_multi_ep():
    pack = parse_release_title("The.Bear.S01.1080p.BluRay.x265-GRP")
    assert pack.season == 1
    assert pack.is_season_pack is True
    assert pack.episodes == []

    multi = parse_release_title("Show.Name.S01E01-E02.720p.HDTV.x264-SYNC")
    assert multi.season == 1
    assert multi.episodes == [1, 2]


def test_score_release_filtering():
    hd = parse_release_title("Arrival.2016.1080p.BluRay.x265-SPARKS")
    ok, score, reasons = score_release(
        hd,
        allowed_qualities=["1080p", "720p"],
        cutoff="1080p",
        min_size_mb=500,
        max_size_mb=20000,
        min_seeders=3,
        size_bytes=4 * 1024 * 1024 * 1024,
        seeders=25,
    )
    assert ok is True
    assert reasons == []
    assert score > 300

    low_seeds = parse_release_title("Arrival.2016.480p.HDTV.x264-LOW")
    ok2, _, reasons2 = score_release(
        low_seeds,
        allowed_qualities=["1080p"],
        min_seeders=5,
        seeders=1,
    )
    assert ok2 is False
    assert len(reasons2) == 2


def test_default_scoring_prefers_720p_and_1gb_size():
    rel_720_1gb = parse_release_title("Inception.2010.720p.BluRay.x264-YIFY")
    rel_1080_4gb = parse_release_title("Inception.2010.1080p.BluRay.x264-SPARKS")
    rel_720_4gb = parse_release_title("Inception.2010.720p.BluRay.x264-GROUP")

    ok1, score_720_1gb, _ = score_release(
        rel_720_1gb,
        size_bytes=1024 * 1024 * 1024,
        seeders=20,
    )
    ok2, score_1080_4gb, _ = score_release(
        rel_1080_4gb,
        size_bytes=4 * 1024 * 1024 * 1024,
        seeders=20,
    )
    ok3, score_720_4gb, _ = score_release(
        rel_720_4gb,
        size_bytes=4 * 1024 * 1024 * 1024,
        seeders=20,
    )
    assert ok1 and ok2 and ok3
    assert score_720_1gb > score_1080_4gb
    assert score_720_1gb > score_720_4gb


def test_parse_episode_with_hyphen_separator():
    parsed = parse_release_title("Severance - S01E01 - Good News About Hell")
    assert parsed.clean_title == "Severance"
    assert parsed.season == 1
    assert parsed.episodes == [1]


def test_rejects_executable_and_ranks_hdts_above_cam():
    exe_rel = parse_release_title("Avengers Doomsday (2026) 1080p AMZN WEB-DL-FLUX.exe")
    ok_exe, _, reasons_exe = score_release(exe_rel, allowed_qualities=["1080p"], seeders=50)
    assert ok_exe is False
    assert any("executable" in r.lower() for r in reasons_exe)

    bidi_rel = parse_release_title("Avengers Doomsday 2160p Refl\u202evkm.exe")
    ok_bidi, _, _ = score_release(bidi_rel, allowed_qualities=["2160p"], seeders=10)
    assert ok_bidi is False

    hdts = parse_release_title("Avengers.Doomsday.2026.1080p.HDTS.x264-BOTHD")
    cam = parse_release_title("Avengers.Doomsday.2026.1080p.CAM.EN-OnlyFlix")
    assert hdts.source == "HDTS"
    assert cam.source == "CAM"
    ok_h, score_h, _ = score_release(hdts, allowed_qualities=["1080p"], seeders=100)
    ok_c, score_c, _ = score_release(cam, allowed_qualities=["1080p"], seeders=100)
    assert ok_h and ok_c
    assert score_h > score_c

    cam_movie = parse_release_title("Cam.2018.1080p.WEBRip.x264-GRP")
    assert cam_movie.clean_title == "Cam"
    assert cam_movie.source == "WEBRip"

    for ext in (".exe", ".apk", ".bat", ".sh"):
        bad_rel = parse_release_title(f"Avengers Doomsday 2026 1080p{ext}")
        ok_bad, _, reasons_bad = score_release(bad_rel, allowed_qualities=["1080p"], seeders=50)
        assert ok_bad is False
        assert any("executable" in r.lower() for r in reasons_bad)

    pl_rel = parse_release_title("Arrival.2016.PL.1080p.WEB-DL.x264-GRP")
    ok_pl, _, _ = score_release(pl_rel, allowed_qualities=["1080p"], seeders=20)
    assert ok_pl is True
