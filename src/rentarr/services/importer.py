"""Library scanner, file organizer, and completed-download importer."""

from __future__ import annotations

import os
import re
import shutil
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from rentarr.models import Episode, HistoryEvent, Movie, RootFolder, Series
from rentarr.services.release_parser import parse_release_title

VIDEO_EXTENSIONS = {".mkv", ".mp4", ".avi", ".m4v", ".ts", ".mov", ".wmv"}
SUBTITLE_EXTENSIONS = {".srt", ".ass", ".ssa", ".vtt"}
ILLEGAL_CHARS_RE = re.compile(r'[<>:"/\\|?*]+')
SRT_TIMECODE_RE = re.compile(r"(\d{2}:\d{2}:\d{2}),(\d{3})")

LANGUAGE_LABELS: dict[str, str] = {
    "en": "English",
    "eng": "English",
    "es": "Spanish",
    "spa": "Spanish",
    "fr": "French",
    "fre": "French",
    "fra": "French",
    "de": "German",
    "ger": "German",
    "deu": "German",
    "it": "Italian",
    "ita": "Italian",
    "pt": "Portuguese",
    "por": "Portuguese",
    "ja": "Japanese",
    "jpn": "Japanese",
    "ko": "Korean",
    "kor": "Korean",
    "zh": "Chinese",
    "chi": "Chinese",
    "zho": "Chinese",
    "ar": "Arabic",
    "ara": "Arabic",
    "ru": "Russian",
    "rus": "Russian",
    "nl": "Dutch",
    "dut": "Dutch",
    "nld": "Dutch",
    "und": "Default",
}


def sanitize_filename(name: str) -> str:
    """Remove filesystem-unsafe characters while preserving readability."""
    cleaned = ILLEGAL_CHARS_RE.sub("", name).strip()
    return cleaned.rstrip(".") or "Unknown"


def _extract_subtitle_language(video_stem: str, sub_path: Path) -> str:
    """Extract normalized language token from a sidecar subtitle filename."""
    sub_stem = sub_path.stem
    if sub_stem.startswith(video_stem):
        remainder = sub_stem[len(video_stem) :].lstrip("._- ")
    else:
        remainder = sub_stem
    if not remainder:
        return "und"
    parts = [p.lower() for p in re.split(r"[._-]+", remainder) if p]
    for token in parts:
        if token in {"hi", "forced", "sdh", "cc"}:
            continue
        if len(token) <= 8:
            return token
    return "und"


def find_sidecar_subtitle_files(video_path: Path) -> list[dict[str, Any]]:
    """Return discovered sidecar subtitle files near a video file."""
    if not video_path.exists():
        return []
    stem = video_path.stem
    candidates: list[Path] = []
    search_dirs = [video_path.parent]
    for sub_dir_name in ("Subs", "subs", "Subtitles", "subtitles"):
        sub_dir = video_path.parent / sub_dir_name
        if sub_dir.is_dir():
            search_dirs.append(sub_dir)

    seen_paths: set[Path] = set()
    for directory in search_dirs:
        if not directory.is_dir():
            continue
        for sibling in sorted(directory.iterdir()):
            if not sibling.is_file() or sibling.suffix.lower() not in SUBTITLE_EXTENSIONS:
                continue
            if directory == video_path.parent and not sibling.stem.startswith(stem):
                continue
            resolved = sibling.resolve()
            if resolved in seen_paths:
                continue
            seen_paths.add(resolved)
            candidates.append(sibling)

    tracks: list[dict[str, Any]] = []
    for idx, sub_path in enumerate(candidates):
        lang = _extract_subtitle_language(stem, sub_path)
        base_label = LANGUAGE_LABELS.get(lang, lang.upper())
        tracks.append(
            {
                "id": str(idx),
                "language": lang,
                "label": base_label,
                "format": sub_path.suffix.lower().lstrip("."),
                "path": sub_path,
            }
        )
    return tracks


def subtitle_file_to_vtt(sub_path: Path) -> str:
    """Convert .vtt, .srt, or .ass/.ssa subtitle file content to WebVTT text."""
    raw = sub_path.read_text(encoding="utf-8", errors="replace").lstrip("\ufeff")
    normalized = raw.replace("\r\n", "\n").replace("\r", "\n")
    ext = sub_path.suffix.lower()
    if ext == ".vtt":
        return normalized if normalized.lstrip().startswith("WEBVTT") else f"WEBVTT\n\n{normalized}"
    if ext == ".srt":
        body = SRT_TIMECODE_RE.sub(r"\1.\2", normalized)
        return f"WEBVTT\n\n{body}"

    # Basic ASS/SSA Dialogue line extraction to WebVTT
    cues: list[str] = ["WEBVTT", ""]
    for line in normalized.splitlines():
        if not line.startswith("Dialogue:"):
            continue
        fields = line[len("Dialogue:") :].split(",", 9)
        if len(fields) < 10:
            continue
        start = _ass_time_to_vtt(fields[1].strip())
        end = _ass_time_to_vtt(fields[2].strip())
        text = re.sub(r"\{[^}]*\}", "", fields[9]).replace("\\N", "\n").replace("\\n", "\n").strip()
        if start and end and text:
            cues.append(f"{start} --> {end}")
            cues.append(text)
            cues.append("")
    return "\n".join(cues)


def _ass_time_to_vtt(raw: str) -> str:
    m = re.match(r"^(\d+):(\d{2}):(\d{2})\.(\d{2})$", raw)
    if not m:
        return ""
    h, mn, sec, cs = m.groups()
    return f"{int(h):02d}:{mn}:{sec}.{cs}0"


def scan_sidecar_subtitles(video_path: Path) -> list[str]:
    """Detect sidecar subtitle languages adjacent to a video file."""
    return sorted({track["language"] for track in find_sidecar_subtitle_files(video_path)})


def find_largest_video(source: Path) -> Path | None:
    """Locate the main video file from a file or torrent folder."""
    if source.is_file():
        return source if source.suffix.lower() in VIDEO_EXTENSIONS else None
    if not source.is_dir():
        return None
    candidates = [
        p
        for p in source.rglob("*")
        if p.is_file()
        and p.suffix.lower() in VIDEO_EXTENSIONS
        and "sample" not in p.stem.lower()
    ]
    if not candidates:
        return None
    return max(candidates, key=lambda p: p.stat().st_size)


def build_movie_target(root_path: Path, movie: Movie, ext: str) -> Path:
    title = sanitize_filename(movie.title)
    folder = f"{title} ({movie.year})" if movie.year else title
    return root_path / folder / f"{folder}{ext}"


def build_episode_target(root_path: Path, series: Series, episode: Episode, ext: str) -> Path:
    series_name = sanitize_filename(series.title)
    ep_title = sanitize_filename(episode.title)
    season_part = f"Season {episode.season_number:02d}"
    base = root_path / series_name / season_part if series.season_folder else root_path / series_name
    filename = f"{series_name} - S{episode.season_number:02d}E{episode.episode_number:02d} - {ep_title}{ext}"
    return base / filename


def transfer_media_file(src: Path, dst: Path, *, prefer_hardlink: bool = True) -> Path:
    """Place video file at destination via hardlink (falling back to copy)."""
    dst.parent.mkdir(parents=True, exist_ok=True)
    if dst.exists():
        dst.unlink()
    if prefer_hardlink:
        try:
            os.link(src, dst)
            return dst
        except OSError:
            pass
    shutil.copy2(src, dst)
    return dst


async def import_movie_file(
    session: AsyncSession,
    movie: Movie,
    source_path: Path,
    *,
    root_folder: RootFolder | None = None,
) -> Path | None:
    """Import a downloaded movie file into the movie's root folder."""
    video = find_largest_video(source_path)
    if not video:
        return None

    if root_folder is None:
        root_folder = await _resolve_root_folder(session, "movie", movie.root_folder_id)
    if root_folder is None:
        return None

    target = build_movie_target(Path(root_folder.path), movie, video.suffix.lower())
    transfer_media_file(video, target)
    parsed = parse_release_title(video.name)

    movie.has_file = True
    movie.file_path = str(target)
    movie.file_size_bytes = target.stat().st_size
    movie.quality = parsed.quality
    movie.release_group = parsed.release_group
    movie.subtitles_found = scan_sidecar_subtitles(target)

    session.add(
        HistoryEvent(
            event_type="imported",
            media_type="movie",
            title=movie.title,
            source_title=video.name,
            details={"file_path": str(target), "quality": parsed.quality},
        )
    )
    await session.commit()
    return target


async def import_episode_file(
    session: AsyncSession,
    series: Series,
    episode: Episode,
    source_path: Path,
    *,
    root_folder: RootFolder | None = None,
) -> Path | None:
    """Import a downloaded episode file into the series root folder."""
    video = find_largest_video(source_path)
    if not video:
        return None

    if root_folder is None:
        root_folder = await _resolve_root_folder(session, "series", series.root_folder_id)
    if root_folder is None:
        return None

    target = build_episode_target(Path(root_folder.path), series, episode, video.suffix.lower())
    transfer_media_file(video, target)
    parsed = parse_release_title(video.name)

    episode.has_file = True
    episode.file_path = str(target)
    episode.file_size_bytes = target.stat().st_size
    episode.quality = parsed.quality
    episode.release_group = parsed.release_group
    episode.subtitles_found = scan_sidecar_subtitles(target)

    session.add(
        HistoryEvent(
            event_type="imported",
            media_type="episode",
            title=f"{series.title} S{episode.season_number:02d}E{episode.episode_number:02d}",
            source_title=video.name,
            details={"file_path": str(target), "quality": parsed.quality},
        )
    )
    await session.commit()
    return target


async def scan_library(session: AsyncSession) -> dict[str, int]:
    """Scan root folders to reconcile files and sidecar subtitles on disk."""
    movies = list((await session.execute(select(Movie))).scalars().all())
    series_list = list((await session.execute(select(Series))).scalars().all())
    episodes = list((await session.execute(select(Episode))).scalars().all())
    root_folders = list((await session.execute(select(RootFolder))).scalars().all())

    updated_movies = 0
    updated_episodes = 0

    # Refresh existing tracked files & sidecar subtitles
    for movie in movies:
        if movie.file_path:
            p = Path(movie.file_path)
            if p.exists():
                movie.has_file = True
                movie.file_size_bytes = p.stat().st_size
                movie.subtitles_found = scan_sidecar_subtitles(p)
            else:
                movie.has_file = False
                movie.subtitles_found = []
                updated_movies += 1

    for ep in episodes:
        if ep.file_path:
            p = Path(ep.file_path)
            if p.exists():
                ep.has_file = True
                ep.file_size_bytes = p.stat().st_size
                ep.subtitles_found = scan_sidecar_subtitles(p)
            else:
                ep.has_file = False
                ep.subtitles_found = []
                updated_episodes += 1

    # Match untracked files in root folders
    series_by_norm = {_normalize(s.title): s for s in series_list}
    movie_by_norm = {_normalize(m.title): m for m in movies}
    ep_lookup = {(e.series_id, e.season_number, e.episode_number): e for e in episodes}

    for rf in root_folders:
        root = Path(rf.path)
        if not root.exists():
            continue
        for file_path in root.rglob("*"):
            if not file_path.is_file() or file_path.suffix.lower() not in VIDEO_EXTENSIONS:
                continue
            parsed = parse_release_title(file_path.stem)
            norm = _normalize(parsed.clean_title)
            if rf.media_type == "movie" and norm in movie_by_norm:
                m = movie_by_norm[norm]
                if not m.has_file:
                    m.has_file = True
                    m.file_path = str(file_path)
                    m.file_size_bytes = file_path.stat().st_size
                    m.quality = parsed.quality
                    m.release_group = parsed.release_group
                    m.subtitles_found = scan_sidecar_subtitles(file_path)
                    updated_movies += 1
            elif rf.media_type == "series" and parsed.season is not None and parsed.episodes:
                matched_series = series_by_norm.get(norm)
                if matched_series:
                    ep = ep_lookup.get((matched_series.id, parsed.season, parsed.episodes[0]))
                    if ep and not ep.has_file:
                        ep.has_file = True
                        ep.file_path = str(file_path)
                        ep.file_size_bytes = file_path.stat().st_size
                        ep.quality = parsed.quality
                        ep.release_group = parsed.release_group
                        ep.subtitles_found = scan_sidecar_subtitles(file_path)
                        updated_episodes += 1

    await session.commit()
    return {"movies_updated": updated_movies, "episodes_updated": updated_episodes}


def _normalize(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", "", value.lower())


async def _resolve_root_folder(
    session: AsyncSession, media_type: str, folder_id: int | None
) -> RootFolder | None:
    if folder_id:
        rf = await session.get(RootFolder, folder_id)
        if rf:
            return rf
    stmt = (
        select(RootFolder)
        .where(RootFolder.media_type == media_type)
        .order_by(RootFolder.is_default.desc(), RootFolder.id.asc())
        .limit(1)
    )
    return (await session.execute(stmt)).scalar_one_or_none()
