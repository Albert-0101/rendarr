"""Tdarr-style media inspection, transcode policy audit, and async FFmpeg worker."""

from __future__ import annotations

import asyncio
import json
import os
import platform
import shutil
import subprocess
import sys
import tarfile
import zipfile
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import httpx
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from rendarr.config import settings
from rendarr.database import DatabaseManager
from rendarr.models import AppSetting, Episode, HistoryEvent, Movie, Series, TranscodeJob
from rendarr.services.release_parser import parse_release_title

TRANSCODE_CONFIG_KEY = "transcode_config"

TRANSCODE_PRESETS: dict[str, dict[str, Any]] = {
    "hevc_mkv": {
        "id": "hevc_mkv",
        "name": "HEVC Space Saver (H.265 MKV)",
        "target_codec": "hevc",
        "target_container": "mkv",
        "default_crf": 22,
        "max_height": None,
        "audio_mode": "copy_or_aac",
        "faststart": False,
        "description": "Re-encode H.264/MPEG4/VP9 video into H.265/HEVC MKV to save 35–55% disk space.",
    },
    "hevc_1080p": {
        "id": "hevc_1080p",
        "name": "HEVC 1080p Cap (H.265 MKV)",
        "target_codec": "hevc",
        "target_container": "mkv",
        "default_crf": 22,
        "max_height": 1080,
        "audio_mode": "copy_or_aac",
        "faststart": False,
        "description": "Downscale oversized/4K video to 1080p H.265 MKV for lighter storage and streaming.",
    },
    "h264_mp4": {
        "id": "h264_mp4",
        "name": "Browser Direct Play (H.264 MP4)",
        "target_codec": "h264",
        "target_container": "mp4",
        "default_crf": 20,
        "max_height": None,
        "audio_mode": "aac",
        "faststart": True,
        "description": "Convert into H.264 + AAC MP4 with faststart for universal browser & mobile playback.",
    },
    "av1_mkv": {
        "id": "av1_mkv",
        "name": "AV1 Archive (SVT-AV1 MKV)",
        "target_codec": "av1",
        "target_container": "mkv",
        "default_crf": 28,
        "max_height": None,
        "audio_mode": "copy_or_opus",
        "faststart": False,
        "description": "High-efficiency SVT-AV1 encode for maximum long-term compression.",
    },
    "audio_aac": {
        "id": "audio_aac",
        "name": "Audio Compatibility (Copy Video + AAC)",
        "target_codec": "copy",
        "target_container": "mp4",
        "default_crf": 0,
        "max_height": None,
        "audio_mode": "aac_stereo",
        "faststart": True,
        "description": "Stream-copy video untouched and convert DTS/TrueHD/AC3 audio to stereo AAC.",
    },
}

DEFAULT_TRANSCODE_CONFIG: dict[str, Any] = {
    "enabled": False,
    "preset": "hevc_mkv",
    "hw_accel": "auto",
    "crf": 22,
    "replace_original": True,
    "skip_if_already_target": True,
    "min_file_size_mb": 100,
    "auto_queue_on_scan": False,
    "max_workers": 1,
    "ffmpeg_path": "",
}

CODEC_ALIASES: dict[str, str] = {
    "x265": "hevc",
    "h265": "hevc",
    "hevc": "hevc",
    "x264": "h264",
    "h264": "h264",
    "avc": "h264",
    "av1": "av1",
    "libsvtav1": "av1",
}


@dataclass(slots=True)
class BinaryInfo:
    ffmpeg_path: str | None
    ffprobe_path: str | None
    ffmpeg_version: str | None


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _normalize_codec(raw: str | None) -> str:
    if not raw:
        return "unknown"
    key = raw.strip().lower().replace(".", "")
    return CODEC_ALIASES.get(key, key)


def _managed_ffmpeg_dir() -> Path:
    return (settings.data_dir / "tools" / "ffmpeg").resolve()


def detect_ffmpeg(custom_ffmpeg_path: str = "") -> BinaryInfo:
    """Locate ffmpeg and ffprobe binaries from config, managed tools, PATH, or common folders."""
    candidates: list[Path] = []
    if custom_ffmpeg_path.strip():
        custom = Path(custom_ffmpeg_path.strip())
        if custom.is_dir():
            candidates.append(custom / ("ffmpeg.exe" if os.name == "nt" else "ffmpeg"))
        else:
            candidates.append(custom)

    managed_dir = _managed_ffmpeg_dir()
    exe_name = "ffmpeg.exe" if os.name == "nt" else "ffmpeg"
    candidates.extend([managed_dir / exe_name, managed_dir / "bin" / exe_name])

    which_ffmpeg = shutil.which("ffmpeg")
    if which_ffmpeg:
        candidates.append(Path(which_ffmpeg))

    if os.name == "nt":
        local_app = os.environ.get("LOCALAPPDATA", "")
        candidates.extend(
            [
                Path(r"C:\ffmpeg\bin\ffmpeg.exe"),
                Path(r"C:\Program Files\ffmpeg\bin\ffmpeg.exe"),
                Path(local_app) / "Programs" / "ffmpeg" / "bin" / "ffmpeg.exe" if local_app else Path(),
            ]
        )

    ffmpeg_bin: str | None = None
    for cand in candidates:
        if cand and str(cand) != "." and cand.is_file():
            ffmpeg_bin = str(cand)
            break

    ffprobe_bin: str | None = None
    if ffmpeg_bin:
        sibling_name = "ffprobe.exe" if ffmpeg_bin.lower().endswith(".exe") else "ffprobe"
        sibling = Path(ffmpeg_bin).with_name(sibling_name)
        if sibling.is_file():
            ffprobe_bin = str(sibling)
    if not ffprobe_bin:
        ffprobe_bin = shutil.which("ffprobe")

    version_str: str | None = None
    if ffmpeg_bin:
        try:
            proc = subprocess.run(
                [ffmpeg_bin, "-version"],
                capture_output=True,
                text=True,
                timeout=3,
                check=False,
            )
            first_line = (proc.stdout or "").splitlines()[0].strip() if proc.stdout else ""
            if first_line:
                version_str = first_line[:120]
        except Exception:
            version_str = None

    return BinaryInfo(
        ffmpeg_path=ffmpeg_bin,
        ffprobe_path=ffprobe_bin,
        ffmpeg_version=version_str,
    )


def _infer_codec_from_filename(path: Path) -> str:
    parsed = parse_release_title(path.name)
    return _normalize_codec(parsed.codec)


async def probe_media_file(path: Path, ffprobe_path: str | None = None) -> dict[str, Any]:
    """Inspect video codec, container, resolution, and duration (ffprobe with filename fallback)."""
    container = path.suffix.lstrip(".").lower() or "unknown"
    info: dict[str, Any] = {
        "codec": _infer_codec_from_filename(path),
        "container": container,
        "width": None,
        "height": None,
        "duration_seconds": None,
        "audio_codec": None,
    }
    if not ffprobe_path or not path.is_file():
        return info

    try:
        proc = await asyncio.create_subprocess_exec(
            ffprobe_path,
            "-v",
            "quiet",
            "-print_format",
            "json",
            "-show_format",
            "-show_streams",
            str(path),
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        stdout, _ = await asyncio.wait_for(proc.communicate(), timeout=8.0)
        if proc.returncode == 0 and stdout:
            payload = json.loads(stdout.decode("utf-8", errors="ignore"))
            fmt = payload.get("format") or {}
            if fmt.get("duration"):
                info["duration_seconds"] = float(fmt["duration"])
            for stream in payload.get("streams") or []:
                stype = stream.get("codec_type")
                if stype == "video" and info["width"] is None:
                    info["codec"] = _normalize_codec(stream.get("codec_name"))
                    info["width"] = stream.get("width")
                    info["height"] = stream.get("height")
                elif stype == "audio" and info["audio_codec"] is None:
                    info["audio_codec"] = (stream.get("codec_name") or "").lower() or None
    except Exception:
        pass
    return info


async def get_transcode_config(session: AsyncSession) -> dict[str, Any]:
    """Load persisted Tdarr-style transcode policy and node configuration."""
    row = await session.get(AppSetting, TRANSCODE_CONFIG_KEY)
    merged = dict(DEFAULT_TRANSCODE_CONFIG)
    if row and row.value:
        try:
            loaded = json.loads(row.value)
            if isinstance(loaded, dict):
                merged.update(loaded)
        except ValueError:
            pass
    if merged.get("preset") not in TRANSCODE_PRESETS:
        merged["preset"] = "hevc_mkv"
    return merged


async def save_transcode_config(session: AsyncSession, updates: dict[str, Any]) -> dict[str, Any]:
    """Persist updates to transcode configuration."""
    current = await get_transcode_config(session)
    for k, v in updates.items():
        if v is not None:
            current[k] = v
    if current.get("preset") not in TRANSCODE_PRESETS:
        current["preset"] = "hevc_mkv"

    row = await session.get(AppSetting, TRANSCODE_CONFIG_KEY)
    serialized = json.dumps(current)
    if row:
        row.value = serialized
    else:
        session.add(AppSetting(key=TRANSCODE_CONFIG_KEY, value=serialized))
    await session.commit()
    return current


def _is_compliant(
    *,
    source_codec: str,
    source_container: str,
    size_bytes: int,
    preset_cfg: dict[str, Any],
    config: dict[str, Any],
) -> tuple[bool, str]:
    min_bytes = int(config.get("min_file_size_mb", 0) or 0) * 1024 * 1024
    if min_bytes > 0 and 0 < size_bytes < min_bytes:
        return True, "Below minimum file size threshold"

    target_codec = str(preset_cfg["target_codec"]).lower()
    target_container = str(preset_cfg["target_container"]).lower()
    skip_same = bool(config.get("skip_if_already_target", True))

    if target_codec == "copy":
        if skip_same and source_container == target_container:
            return True, f"Already {target_container.upper()}"
        return False, f"Container {source_container.upper()} -> {target_container.upper()}"

    if skip_same and source_codec == target_codec:
        if source_container == target_container or target_container == "mkv":
            return True, f"Already {target_codec.upper()}"

    if source_codec == "unknown":
        return False, f"Codec unverified -> {target_codec.upper()} {target_container.upper()}"
    return False, f"{source_codec.upper()} -> {target_codec.upper()} {target_container.upper()}"


async def _collect_library_media(session: AsyncSession) -> list[dict[str, Any]]:
    movies = list((await session.execute(select(Movie).where(Movie.has_file.is_(True)))).scalars().all())
    series_map = {s.id: s for s in (await session.execute(select(Series))).scalars().all()}
    episodes = list(
        (await session.execute(select(Episode).where(Episode.has_file.is_(True)))).scalars().all()
    )

    items: list[dict[str, Any]] = []
    for m in movies:
        if not m.file_path:
            continue
        p = Path(m.file_path)
        size = m.file_size_bytes or (p.stat().st_size if p.is_file() else 0)
        items.append(
            {
                "media_type": "movie",
                "media_id": m.id,
                "movie_id": m.id,
                "episode_id": None,
                "title": f"{m.title} ({m.year})" if m.year else m.title,
                "file_path": m.file_path,
                "exists_on_disk": p.is_file(),
                "size_bytes": size,
                "quality": m.quality,
            }
        )

    for ep in episodes:
        if not ep.file_path:
            continue
        p = Path(ep.file_path)
        size = ep.file_size_bytes or (p.stat().st_size if p.is_file() else 0)
        series = series_map.get(ep.series_id)
        s_title = series.title if series else f"Series #{ep.series_id}"
        tag = f"S{ep.season_number:02d}E{ep.episode_number:02d}"
        items.append(
            {
                "media_type": "episode",
                "media_id": ep.id,
                "movie_id": None,
                "episode_id": ep.id,
                "title": f"{s_title} · {tag} - {ep.title}",
                "file_path": ep.file_path,
                "exists_on_disk": p.is_file(),
                "size_bytes": size,
                "quality": ep.quality,
            }
        )
    return items


async def audit_transcode_library(session: AsyncSession) -> list[dict[str, Any]]:
    """Inspect library files against the active transcode policy."""
    config = await get_transcode_config(session)
    preset_cfg = TRANSCODE_PRESETS[config["preset"]]
    binaries = detect_ffmpeg(str(config.get("ffmpeg_path") or ""))

    active_jobs = list(
        (
            await session.execute(
                select(TranscodeJob).where(TranscodeJob.status.in_(["queued", "running"]))
            )
        )
        .scalars()
        .all()
    )
    job_by_key = {(j.media_type, j.movie_id or j.episode_id): j for j in active_jobs}

    rows: list[dict[str, Any]] = []
    for item in await _collect_library_media(session):
        path = Path(item["file_path"])
        probe = await probe_media_file(path, binaries.ffprobe_path)
        compliant, reason = _is_compliant(
            source_codec=probe["codec"],
            source_container=probe["container"],
            size_bytes=item["size_bytes"],
            preset_cfg=preset_cfg,
            config=config,
        )
        active = job_by_key.get((item["media_type"], item["media_id"]))
        if active:
            audit_status = active.status
        elif not item["exists_on_disk"]:
            audit_status = "missing_on_disk"
        elif compliant:
            audit_status = "compliant"
        else:
            audit_status = "needs_transcode"

        rows.append(
            {
                **item,
                "source_codec": probe["codec"],
                "source_container": probe["container"],
                "width": probe["width"],
                "height": probe["height"],
                "duration_seconds": probe["duration_seconds"],
                "audit_status": audit_status,
                "reason": reason,
                "active_job_id": active.id if active else None,
            }
        )
    return rows


async def queue_transcode_item(
    session: AsyncSession,
    *,
    media_type: str,
    media_id: int,
    preset_id: str | None = None,
) -> TranscodeJob:
    """Queue a single movie or episode for transcoding."""
    config = await get_transcode_config(session)
    chosen_preset = preset_id if preset_id in TRANSCODE_PRESETS else config["preset"]
    preset_cfg = TRANSCODE_PRESETS[chosen_preset]
    binaries = detect_ffmpeg(str(config.get("ffmpeg_path") or ""))

    if media_type == "movie":
        movie = await session.get(Movie, media_id)
        if not movie or not movie.file_path:
            raise ValueError("Movie file not found in library")
        title = f"{movie.title} ({movie.year})" if movie.year else movie.title
        file_path = movie.file_path
        size_bytes = movie.file_size_bytes or 0
        movie_id, episode_id = movie.id, None
    else:
        ep = await session.get(Episode, media_id)
        if not ep or not ep.file_path:
            raise ValueError("Episode file not found in library")
        series = await session.get(Series, ep.series_id)
        s_title = series.title if series else f"Series #{ep.series_id}"
        tag = f"S{ep.season_number:02d}E{ep.episode_number:02d}"
        title = f"{s_title} · {tag} - {ep.title}"
        file_path = ep.file_path
        size_bytes = ep.file_size_bytes or 0
        movie_id, episode_id = None, ep.id

    existing_stmt = select(TranscodeJob).where(
        TranscodeJob.media_type == media_type,
        TranscodeJob.status.in_(["queued", "running"]),
    )
    if movie_id is not None:
        existing_stmt = existing_stmt.where(TranscodeJob.movie_id == movie_id)
    else:
        existing_stmt = existing_stmt.where(TranscodeJob.episode_id == episode_id)
    existing = (await session.execute(existing_stmt)).scalar_one_or_none()
    if existing:
        return existing

    src = Path(file_path)
    probe = await probe_media_file(src, binaries.ffprobe_path)
    if not size_bytes and src.is_file():
        size_bytes = src.stat().st_size

    job = TranscodeJob(
        media_type=media_type,
        movie_id=movie_id,
        episode_id=episode_id,
        title=title,
        source_path=file_path,
        output_path=str(src.with_suffix(f".{preset_cfg['target_container']}")),
        status="queued",
        preset=chosen_preset,
        source_codec=probe["codec"],
        target_codec=preset_cfg["target_codec"],
        source_container=probe["container"],
        target_container=preset_cfg["target_container"],
        source_size_bytes=size_bytes,
        output_size_bytes=0,
        progress=0.0,
        fps=0.0,
        message="Queued for transcode",
    )
    session.add(job)
    await session.commit()
    await session.refresh(job)
    return job


async def scan_and_queue_transcodes(
    session: AsyncSession,
    *,
    queue_missing: bool = False,
    preset_id: str | None = None,
) -> dict[str, Any]:
    """Audit library media files and optionally queue non-compliant files."""
    audit_rows = await audit_transcode_library(session)
    queued_jobs: list[int] = []
    if queue_missing:
        for row in audit_rows:
            if row["audit_status"] == "needs_transcode":
                job = await queue_transcode_item(
                    session,
                    media_type=row["media_type"],
                    media_id=row["media_id"],
                    preset_id=preset_id,
                )
                queued_jobs.append(job.id)
    return {
        "total": len(audit_rows),
        "compliant": sum(1 for r in audit_rows if r["audit_status"] == "compliant"),
        "needs_transcode": sum(1 for r in audit_rows if r["audit_status"] == "needs_transcode"),
        "queued_now": len(queued_jobs),
        "queued_job_ids": queued_jobs,
    }


def build_ffmpeg_args(
    *,
    ffmpeg_path: str,
    src_path: Path,
    tmp_out: Path,
    preset_cfg: dict[str, Any],
    config: dict[str, Any],
) -> list[str]:
    """Construct FFmpeg CLI arguments for a preset and hardware acceleration mode."""
    hw = str(config.get("hw_accel") or "auto").lower()
    crf = int(config.get("crf", preset_cfg["default_crf"]) or preset_cfg["default_crf"])
    target_codec = str(preset_cfg["target_codec"])

    args = [ffmpeg_path, "-y", "-hide_banner", "-nostats", "-i", str(src_path)]

    filters: list[str] = []
    max_h = preset_cfg.get("max_height")
    if max_h:
        filters.append(f"scale=-2:'min({int(max_h)},ih)'")
    if filters and target_codec != "copy":
        args.extend(["-vf", ",".join(filters)])

    if target_codec == "copy":
        args.extend(["-c:v", "copy"])
    elif target_codec == "hevc":
        if hw == "nvenc":
            args.extend(["-c:v", "hevc_nvenc", "-cq", str(crf), "-preset", "p4"])
        elif hw == "qsv":
            args.extend(["-c:v", "hevc_qsv", "-global_quality", str(crf)])
        elif hw == "amf":
            args.extend(["-c:v", "hevc_amf", "-qp_i", str(crf), "-qp_p", str(crf)])
        else:
            args.extend(["-c:v", "libx265", "-crf", str(crf), "-preset", "medium"])
    elif target_codec == "h264":
        if hw == "nvenc":
            args.extend(["-c:v", "h264_nvenc", "-cq", str(crf), "-preset", "p4"])
        elif hw == "qsv":
            args.extend(["-c:v", "h264_qsv", "-global_quality", str(crf)])
        elif hw == "amf":
            args.extend(["-c:v", "h264_amf", "-qp_i", str(crf), "-qp_p", str(crf)])
        else:
            args.extend(["-c:v", "libx264", "-crf", str(crf), "-preset", "medium"])
    elif target_codec == "av1":
        args.extend(["-c:v", "libsvtav1", "-crf", str(crf), "-preset", "6"])

    audio_mode = preset_cfg.get("audio_mode", "copy_or_aac")
    if audio_mode == "aac_stereo":
        args.extend(["-c:a", "aac", "-ac", "2", "-b:a", "192k"])
    elif audio_mode == "aac":
        args.extend(["-c:a", "aac", "-b:a", "192k"])
    elif audio_mode == "copy_or_opus":
        args.extend(["-c:a", "libopus", "-b:a", "160k"])
    else:
        args.extend(["-c:a", "copy"])

    if preset_cfg.get("faststart") and preset_cfg["target_container"] == "mp4":
        args.extend(["-movflags", "+faststart"])

    args.extend(["-progress", "pipe:1", str(tmp_out)])
    return args


class TranscodeWorkerManager:
    """Manages background FFmpeg transcode workers inside the Rendarr process."""

    def __init__(self) -> None:
        self._loop_task: asyncio.Task[None] | None = None
        self._active_procs: dict[int, asyncio.subprocess.Process] = {}
        self._paused: bool = False
        self._cancel_requested: set[int] = set()

    @property
    def is_running(self) -> bool:
        return bool(self._loop_task and not self._loop_task.done()) or bool(self._active_procs)

    @property
    def is_paused(self) -> bool:
        return self._paused

    def start(self, db: DatabaseManager) -> None:
        self._paused = False
        if self._loop_task and not self._loop_task.done():
            return
        self._loop_task = asyncio.create_task(self._worker_loop(db))

    def pause(self) -> None:
        self._paused = True

    async def cancel_job(self, job_id: int) -> None:
        self._cancel_requested.add(job_id)
        proc = self._active_procs.get(job_id)
        if proc and proc.returncode is None:
            proc.terminate()

    async def shutdown(self) -> None:
        self._paused = True
        for proc in list(self._active_procs.values()):
            if proc.returncode is None:
                try:
                    proc.terminate()
                except Exception:
                    pass
        if self._loop_task and not self._loop_task.done():
            self._loop_task.cancel()
            try:
                await self._loop_task
            except asyncio.CancelledError:
                pass
        self._active_procs.clear()

    async def _worker_loop(self, db: DatabaseManager) -> None:
        while not self._paused:
            async with db.session_factory() as session:
                config = await get_transcode_config(session)
                if not config.get("enabled", False):
                    break
                max_workers = max(1, int(config.get("max_workers", 1) or 1))
                next_jobs = list(
                    (
                        await session.execute(
                            select(TranscodeJob)
                            .where(TranscodeJob.status == "queued")
                            .order_by(TranscodeJob.created_at.asc(), TranscodeJob.id.asc())
                            .limit(max_workers)
                        )
                    )
                    .scalars()
                    .all()
                )
            if not next_jobs:
                break

            tasks = [asyncio.create_task(self._run_single_job(db, job.id)) for job in next_jobs]
            await asyncio.gather(*tasks, return_exceptions=True)

    async def _run_single_job(self, db: DatabaseManager, job_id: int) -> None:
        async with db.session_factory() as session:
            job = await session.get(TranscodeJob, job_id)
            if not job or job.status != "queued":
                return
            config = await get_transcode_config(session)
            binaries = detect_ffmpeg(str(config.get("ffmpeg_path") or ""))
            src = Path(job.source_path)

            if not src.is_file():
                job.status = "failed"
                job.message = f"Source file missing on disk: {src}"
                job.completed_at = _utcnow()
                await session.commit()
                return

            if not binaries.ffmpeg_path:
                job.status = "failed"
                job.message = "ffmpeg binary not found. Install ffmpeg or set its path in Flow & Node Config."
                job.completed_at = _utcnow()
                await session.commit()
                self._paused = True
                return

            probe = await probe_media_file(src, binaries.ffprobe_path)
            duration_s = probe.get("duration_seconds") or 0.0
            preset_cfg = TRANSCODE_PRESETS.get(job.preset, TRANSCODE_PRESETS["hevc_mkv"])

            job.status = "running"
            job.started_at = _utcnow()
            job.progress = 0.0
            job.message = f"Transcoding with {preset_cfg['name']}..."
            await session.commit()

            tmp_out = src.with_name(f".rendarr-transcode-{job.id}.{preset_cfg['target_container']}")
            final_out = src.with_suffix(f".{preset_cfg['target_container']}")
            if not config.get("replace_original", True) and final_out == src:
                final_out = src.with_name(f"{src.stem}.transcoded.{preset_cfg['target_container']}")

            cmd = build_ffmpeg_args(
                ffmpeg_path=binaries.ffmpeg_path,
                src_path=src,
                tmp_out=tmp_out,
                preset_cfg=preset_cfg,
                config=config,
            )

            proc = await asyncio.create_subprocess_exec(
                *cmd,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            self._active_procs[job.id] = proc
            last_commit = asyncio.get_running_loop().time()
            cur_fps = 0.0
            cur_pct = 0.0
            cur_eta: int | None = None

            try:
                assert proc.stdout is not None
                while True:
                    line_bytes = await proc.stdout.readline()
                    if not line_bytes:
                        break
                    line = line_bytes.decode("utf-8", errors="ignore").strip()
                    if "=" not in line:
                        continue
                    k, v = line.split("=", 1)
                    if k == "fps":
                        try:
                            cur_fps = float(v)
                        except ValueError:
                            pass
                    elif k == "out_time_us" and duration_s > 0:
                        try:
                            out_s = int(v) / 1_000_000
                            cur_pct = min(99.5, max(0.0, (out_s / duration_s) * 100.0))
                        except ValueError:
                            pass
                    elif k == "speed" and duration_s > 0 and cur_pct > 0:
                        try:
                            spd = float(v.rstrip("x"))
                            if spd > 0:
                                done_s = (cur_pct / 100.0) * duration_s
                                cur_eta = max(0, int((duration_s - done_s) / spd))
                        except ValueError:
                            pass
                    now = asyncio.get_running_loop().time()
                    if now - last_commit >= 1.5:
                        last_commit = now
                        job.progress = round(cur_pct, 1)
                        job.fps = round(cur_fps, 1)
                        job.eta_seconds = cur_eta
                        await session.commit()

                _, stderr_bytes = await proc.communicate()
                if job.id in self._cancel_requested:
                    self._cancel_requested.discard(job.id)
                    if tmp_out.exists():
                        tmp_out.unlink(missing_ok=True)
                    job.status = "cancelled"
                    job.message = "Cancelled by user"
                    job.completed_at = _utcnow()
                    await session.commit()
                    return

                if proc.returncode != 0 or not tmp_out.is_file() or tmp_out.stat().st_size == 0:
                    if tmp_out.exists():
                        tmp_out.unlink(missing_ok=True)
                    err_tail = (stderr_bytes or b"").decode("utf-8", errors="ignore").strip()[-300:]
                    job.status = "failed"
                    job.message = err_tail or f"ffmpeg exited with code {proc.returncode}"
                    job.completed_at = _utcnow()
                    await session.commit()
                    return

                out_size = tmp_out.stat().st_size
                if config.get("replace_original", True):
                    if src.exists() and final_out != src:
                        src.unlink(missing_ok=True)
                    shutil.move(str(tmp_out), str(final_out))
                else:
                    shutil.move(str(tmp_out), str(final_out))

                job.output_path = str(final_out)
                job.output_size_bytes = out_size
                job.progress = 100.0
                job.eta_seconds = 0
                job.status = "completed"
                job.completed_at = _utcnow()
                saved = job.source_size_bytes - out_size
                pct_saved = (
                    round((saved / job.source_size_bytes) * 100, 1) if job.source_size_bytes > 0 else 0.0
                )
                job.message = f"Completed ({pct_saved:+.1f}% size delta)"

                if config.get("replace_original", True):
                    if job.media_type == "movie" and job.movie_id:
                        m = await session.get(Movie, job.movie_id)
                        if m:
                            m.file_path = str(final_out)
                            m.file_size_bytes = out_size
                    elif job.media_type == "episode" and job.episode_id:
                        ep = await session.get(Episode, job.episode_id)
                        if ep:
                            ep.file_path = str(final_out)
                            ep.file_size_bytes = out_size

                session.add(
                    HistoryEvent(
                        event_type="transcoded",
                        media_type=job.media_type,
                        title=job.title,
                        source_title=src.name,
                        details={
                            "preset": job.preset,
                            "source_size_bytes": job.source_size_bytes,
                            "output_size_bytes": out_size,
                            "space_saved_bytes": saved,
                        },
                    )
                )
                await session.commit()
            finally:
                self._active_procs.pop(job.id, None)


_worker_manager = TranscodeWorkerManager()


def get_transcode_manager() -> TranscodeWorkerManager:
    return _worker_manager


def _ffmpeg_download_urls() -> list[tuple[str, str]]:
    """Return ordered (url, kind) candidates for the current OS/architecture."""
    if sys.platform == "win32" or os.name == "nt":
        return [
            ("https://www.gyan.dev/ffmpeg/builds/ffmpeg-release-essentials.zip", "zip"),
            (
                "https://github.com/BtbN/FFmpeg-Builds/releases/download/latest/ffmpeg-master-latest-win64-gpl.zip",
                "zip",
            ),
        ]
    if sys.platform == "darwin":
        return [("https://evermeet.cx/ffmpeg/getrelease/zip", "zip")]
    arch = platform.machine().lower()
    if "aarch64" in arch or "arm64" in arch:
        return [("https://johnvansickle.com/ffmpeg/releases/ffmpeg-release-arm64-static.tar.xz", "tar.xz")]
    return [("https://johnvansickle.com/ffmpeg/releases/ffmpeg-release-amd64-static.tar.xz", "tar.xz")]


def extract_ffmpeg_archive(archive_path: Path, dest_dir: Path) -> tuple[Path | None, Path | None]:
    """Extract ffmpeg and ffprobe binaries from a downloaded archive into dest_dir."""
    dest_dir.mkdir(parents=True, exist_ok=True)
    is_win = sys.platform == "win32" or os.name == "nt"
    target_ffmpeg = "ffmpeg.exe" if is_win else "ffmpeg"
    target_ffprobe = "ffprobe.exe" if is_win else "ffprobe"
    out_ffmpeg: Path | None = None
    out_ffprobe: Path | None = None

    if archive_path.suffix.lower() == ".zip":
        with zipfile.ZipFile(archive_path, "r") as zf:
            for member in zf.infolist():
                if member.is_dir():
                    continue
                base = Path(member.filename).name.lower()
                if base == target_ffmpeg and out_ffmpeg is None:
                    out_ffmpeg = dest_dir / target_ffmpeg
                    with zf.open(member) as src, open(out_ffmpeg, "wb") as dst:
                        shutil.copyfileobj(src, dst)
                elif base == target_ffprobe and out_ffprobe is None:
                    out_ffprobe = dest_dir / target_ffprobe
                    with zf.open(member) as src, open(out_ffprobe, "wb") as dst:
                        shutil.copyfileobj(src, dst)
    else:
        with tarfile.open(archive_path, "r:*") as tf:
            for member in tf.getmembers():
                if not member.isfile():
                    continue
                base = Path(member.name).name.lower()
                if base == target_ffmpeg and out_ffmpeg is None:
                    extracted = tf.extractfile(member)
                    if extracted:
                        out_ffmpeg = dest_dir / target_ffmpeg
                        with extracted, open(out_ffmpeg, "wb") as dst:
                            shutil.copyfileobj(extracted, dst)
                elif base == target_ffprobe and out_ffprobe is None:
                    extracted = tf.extractfile(member)
                    if extracted:
                        out_ffprobe = dest_dir / target_ffprobe
                        with extracted, open(out_ffprobe, "wb") as dst:
                            shutil.copyfileobj(extracted, dst)

    if not is_win:
        for binary in (out_ffmpeg, out_ffprobe):
            if binary and binary.is_file():
                binary.chmod(0o755)
    return out_ffmpeg, out_ffprobe


class FFmpegInstaller:
    """Downloads and configures a local FFmpeg binary on demand."""

    def __init__(self) -> None:
        self._task: asyncio.Task[None] | None = None
        self.status: str = "idle"
        self.progress: float = 0.0
        self.message: str = ""
        self.ffmpeg_path: str | None = None
        self.ffprobe_path: str | None = None

    def snapshot(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "progress": round(self.progress, 1),
            "message": self.message,
            "ffmpeg_path": self.ffmpeg_path,
            "ffprobe_path": self.ffprobe_path,
        }

    def start(self, db: DatabaseManager, *, force: bool = False) -> dict[str, Any]:
        if self._task and not self._task.done():
            return self.snapshot()

        existing = detect_ffmpeg()
        if existing.ffmpeg_path and not force:
            self.status = "installed"
            self.progress = 100.0
            self.message = f"FFmpeg already available at {existing.ffmpeg_path}"
            self.ffmpeg_path = existing.ffmpeg_path
            self.ffprobe_path = existing.ffprobe_path
            return self.snapshot()

        self.status = "installing"
        self.progress = 2.0
        self.message = "Starting FFmpeg download..."
        self._task = asyncio.create_task(self._run_install(db))
        return self.snapshot()

    async def shutdown(self) -> None:
        if self._task and not self._task.done():
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass

    async def _run_install(self, db: DatabaseManager) -> None:
        dest_dir = _managed_ffmpeg_dir()
        dest_dir.mkdir(parents=True, exist_ok=True)
        last_err = "No FFmpeg download sources succeeded"

        for url, kind in _ffmpeg_download_urls():
            archive_path = dest_dir / f".download-ffmpeg.{kind}"
            try:
                self.message = f"Downloading FFmpeg from {url.split('/')[2]}..."
                self.progress = 5.0
                async with httpx.AsyncClient(follow_redirects=True, timeout=180.0) as client:
                    async with client.stream("GET", url) as resp:
                        resp.raise_for_status()
                        total = int(resp.headers.get("content-length") or 0)
                        downloaded = 0
                        with open(archive_path, "wb") as fh:
                            async for chunk in resp.aiter_bytes(chunk_size=128 * 1024):
                                fh.write(chunk)
                                downloaded += len(chunk)
                                if total > 0:
                                    self.progress = min(80.0, 5.0 + (downloaded / total) * 75.0)

                self.progress = 85.0
                self.message = "Extracting FFmpeg binaries..."
                ff_bin, fp_bin = await asyncio.to_thread(extract_ffmpeg_archive, archive_path, dest_dir)
                archive_path.unlink(missing_ok=True)

                if not ff_bin or not ff_bin.is_file():
                    last_err = "FFmpeg binary missing inside downloaded archive"
                    continue

                verified = detect_ffmpeg(str(ff_bin))
                if not verified.ffmpeg_path:
                    last_err = "Downloaded FFmpeg binary failed verification"
                    continue

                async with db.session_factory() as session:
                    await save_transcode_config(session, {"ffmpeg_path": verified.ffmpeg_path})
                    session.add(
                        HistoryEvent(
                            event_type="ffmpeg_installed",
                            media_type="system",
                            title="Installed FFmpeg automatically",
                            details={"ffmpeg_path": verified.ffmpeg_path, "source": url},
                        )
                    )
                    await session.commit()

                self.status = "installed"
                self.progress = 100.0
                self.ffmpeg_path = verified.ffmpeg_path
                self.ffprobe_path = verified.ffprobe_path
                self.message = f"Installed FFmpeg at {verified.ffmpeg_path}"
                return
            except Exception as exc:
                last_err = str(exc)
                archive_path.unlink(missing_ok=True)

        self.status = "failed"
        self.progress = 0.0
        self.message = f"FFmpeg install failed: {last_err}"


_ffmpeg_installer = FFmpegInstaller()


def get_ffmpeg_installer() -> FFmpegInstaller:
    return _ffmpeg_installer


async def get_transcode_status_summary(session: AsyncSession) -> dict[str, Any]:
    """Return Tdarr-style health, space-saved, worker, and preset summary."""
    config = await get_transcode_config(session)
    binaries = detect_ffmpeg(str(config.get("ffmpeg_path") or ""))
    jobs = list((await session.execute(select(TranscodeJob))).scalars().all())
    audit_rows = await audit_transcode_library(session)

    completed = [j for j in jobs if j.status == "completed"]
    total_src = sum(j.source_size_bytes for j in completed)
    total_out = sum(j.output_size_bytes for j in completed)

    return {
        "worker": {
            "running": _worker_manager.is_running,
            "paused": _worker_manager.is_paused,
            "ffmpeg_available": binaries.ffmpeg_path is not None,
            "ffprobe_available": binaries.ffprobe_path is not None,
            "ffmpeg_path": binaries.ffmpeg_path,
            "ffmpeg_version": binaries.ffmpeg_version,
        },
        "ffmpeg_install": _ffmpeg_installer.snapshot(),
        "counts": {
            "library_total": len(audit_rows),
            "compliant": sum(1 for r in audit_rows if r["audit_status"] == "compliant"),
            "needs_transcode": sum(1 for r in audit_rows if r["audit_status"] == "needs_transcode"),
            "queued": sum(1 for j in jobs if j.status == "queued"),
            "running": sum(1 for j in jobs if j.status == "running"),
            "completed": len(completed),
            "failed": sum(1 for j in jobs if j.status == "failed"),
        },
        "space_saved_bytes": max(0, total_src - total_out),
        "config": config,
        "presets": list(TRANSCODE_PRESETS.values()),
    }


async def clear_finished_jobs(session: AsyncSession) -> int:
    """Delete completed, failed, skipped, and cancelled transcode job records."""
    res = await session.execute(
        delete(TranscodeJob).where(TranscodeJob.status.in_(["completed", "failed", "cancelled", "skipped"]))
    )
    await session.commit()
    return int(res.rowcount or 0)
