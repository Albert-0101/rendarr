"""Tests for expanded Quality Profile choices and Tdarr-style Transcode tab & API."""

from __future__ import annotations

from pathlib import Path
import zipfile

import pytest

from rendarr.services.release_parser import parse_release_title, score_release
from rendarr.services.transcoder import TRANSCODE_PRESETS, build_ffmpeg_args, extract_ffmpeg_archive


def test_source_specific_quality_cutoff_scoring():
    remux = parse_release_title("Dune.2021.2160p.Remux.HEVC-GRP")
    webdl = parse_release_title("Dune.2021.2160p.WEB-DL.x265-GRP")

    ok_remux, score_remux, _ = score_release(
        remux,
        allowed_qualities=["Remux-2160p", "WEBDL-2160p"],
        cutoff="Remux-2160p",
    )
    ok_webdl, score_webdl, _ = score_release(
        webdl,
        allowed_qualities=["Remux-2160p", "WEBDL-2160p"],
        cutoff="Remux-2160p",
    )
    assert ok_remux is True
    assert ok_webdl is True
    assert score_remux > score_webdl


def test_build_ffmpeg_args_presets():
    args_hevc = build_ffmpeg_args(
        ffmpeg_path="ffmpeg",
        src_path=Path("/media/movie.mp4"),
        tmp_out=Path("/media/.tmp.mkv"),
        preset_cfg=TRANSCODE_PRESETS["hevc_1080p"],
        config={"hw_accel": "cpu", "crf": 23},
    )
    assert "libx265" in args_hevc
    assert "scale=-2:'min(1080,ih)'" in args_hevc

    args_mp4 = build_ffmpeg_args(
        ffmpeg_path="ffmpeg",
        src_path=Path("/media/movie.mkv"),
        tmp_out=Path("/media/.tmp.mp4"),
        preset_cfg=TRANSCODE_PRESETS["h264_mp4"],
        config={"hw_accel": "nvenc", "crf": 20},
    )
    assert "h264_nvenc" in args_mp4
    assert "+faststart" in args_mp4


@pytest.mark.asyncio
async def test_expanded_quality_choices_and_transcode_workflow(app_client, tmp_path: Path):
    _, client, _ = app_client

    # 1. Verify expanded Quality Profile choices on /settings
    settings_page = await client.get("/settings")
    assert settings_page.status_code == 200
    for marker in (
        'value="Remux-2160p"',
        'value="Bluray-1080p"',
        'value="WEBDL-1080p"',
        'data-qp-chip="Remux-2160p"',
        'data-qp-chip="HDTV-1080p"',
        'data-qp-chip="WEBDL-480p"',
        'id="qp-min-size"',
        'id="qp-max-size"',
        'id="qp-upgrade"',
    ):
        assert marker in settings_page.text

    # 2. Verify /transcode page and default disabled state
    tc_page = await client.get("/transcode")
    assert tc_page.status_code == 200
    assert 'id="tc-ledger"' in tc_page.text
    assert 'id="tc-config-form"' in tc_page.text
    assert 'id="tc-disabled-notice"' in tc_page.text
    assert 'id="tc-enabled"' in tc_page.text
    assert 'href="/transcode"' in tc_page.text

    default_cfg = await client.get("/api/transcode/config")
    assert default_cfg.status_code == 200
    assert default_cfg.json()["enabled"] is False

    # 3. Create a movie with a real local .mp4 x264 file on disk
    movies_dir = tmp_path / "movies"
    movies_dir.mkdir()
    folder_movie = movies_dir / "Arrival (2016)"
    folder_movie.mkdir()
    placed = folder_movie / "Arrival.2016.1080p.WEB-DL.x264.mp4"
    placed.write_bytes(b"\x00" * (2 * 1024 * 1024))

    rf_resp = await client.post(
        "/api/system/root-folders",
        json={"path": str(movies_dir), "media_type": "movie", "is_default": True},
    )
    assert rf_resp.status_code == 201

    m_resp = await client.post("/api/movies", json={"title": "Arrival", "year": 2016})
    assert m_resp.status_code == 201
    movie_id = m_resp.json()["id"]

    scan_lib = await client.post("/api/system/scan")
    assert scan_lib.status_code == 200

    # Enable transcode and lower min_file_size_mb so the 2 MB test file is flagged as needs_transcode
    cfg_resp = await client.put(
        "/api/transcode/config",
        json={"enabled": True, "preset": "hevc_mkv", "min_file_size_mb": 1, "hw_accel": "cpu", "crf": 24},
    )
    assert cfg_resp.status_code == 200
    assert cfg_resp.json()["crf"] == 24

    audit_resp = await client.get("/api/transcode/library")
    assert audit_resp.status_code == 200
    rows = audit_resp.json()
    assert len(rows) >= 1
    sample_row = next(r for r in rows if r["movie_id"] == movie_id or "Arrival" in r["title"])
    assert sample_row["source_codec"] == "h264"
    assert sample_row["audit_status"] == "needs_transcode"

    # Scan & queue non-compliant files
    tc_scan = await client.post("/api/transcode/scan", json={"queue_missing": True})
    assert tc_scan.status_code == 200
    assert tc_scan.json()["queued_now"] >= 1
    job_id = tc_scan.json()["queued_job_ids"][0]

    # System status includes transcode_active
    sys_status = await client.get("/api/system/status")
    assert sys_status.status_code == 200
    assert sys_status.json()["counts"]["transcode_active"] >= 1

    # Cancel, retry, and delete job lifecycle
    cancel_resp = await client.post(f"/api/transcode/jobs/{job_id}/cancel")
    assert cancel_resp.status_code == 200
    assert cancel_resp.json()["status"] == "cancelled"

    retry_resp = await client.post(f"/api/transcode/jobs/{job_id}/retry")
    assert retry_resp.status_code == 200
    assert retry_resp.json()["status"] == "queued"

    del_resp = await client.delete(f"/api/transcode/jobs/{job_id}")
    assert del_resp.status_code == 204


def test_extract_ffmpeg_archive_extracts_binaries(tmp_path: Path):
    import os

    exe_suffix = ".exe" if os.name == "nt" else ""
    zip_path = tmp_path / "ffmpeg-release.zip"
    with zipfile.ZipFile(zip_path, "w") as zf:
        zf.writestr(f"ffmpeg-7.1/bin/ffmpeg{exe_suffix}", b"dummy-ffmpeg")
        zf.writestr(f"ffmpeg-7.1/bin/ffprobe{exe_suffix}", b"dummy-ffprobe")
        zf.writestr("ffmpeg-7.1/README.txt", b"readme")

    dest = tmp_path / "out_tools"
    ff_bin, fp_bin = extract_ffmpeg_archive(zip_path, dest)
    assert ff_bin is not None and ff_bin.is_file()
    assert fp_bin is not None and fp_bin.is_file()
    assert ff_bin.read_bytes() == b"dummy-ffmpeg"
    assert fp_bin.read_bytes() == b"dummy-ffprobe"


@pytest.mark.asyncio
async def test_ffmpeg_install_ui_and_onboarding_markers(app_client, monkeypatch: pytest.MonkeyPatch):
    _, client, _ = app_client

    tc_page = await client.get("/transcode")
    assert tc_page.status_code == 200
    assert 'id="btn-tc-install-ffmpeg"' in tc_page.text
    assert tc_page.text.count('id="ob-install-ffmpeg"') == 1
    assert tc_page.text.count('id="ob-install-ffmpeg-now"') == 1

    inst_status = await client.get("/api/transcode/ffmpeg/install")
    assert inst_status.status_code == 200
    assert "ffmpeg_available" in inst_status.json()

    ob_status = await client.get("/api/system/onboarding")
    assert ob_status.status_code == 200
    assert "ffmpeg_available" in ob_status.json()

    from rendarr.services import transcoder

    calls: list[bool] = []

    def fake_start(db, *, force: bool = False):
        calls.append(force)
        return {"status": "installing", "progress": 5.0, "message": "Mock install"}

    monkeypatch.setattr(transcoder.get_ffmpeg_installer(), "start", fake_start)
    ob_done = await client.post(
        "/api/system/onboarding/complete",
        json={"add_default_indexers": False, "install_ffmpeg": True},
    )
    assert ob_done.status_code == 200
    assert ob_done.json()["ffmpeg_install"]["status"] == "installing"
    assert calls == [False]

    js_resp = await client.get("/static/js/app.js")
    assert js_resp.status_code == 200
    assert "player-sub-loading" in js_resp.text
