"""Library scanner, file organizer, and completed-download importer."""

from __future__ import annotations

import os
import re
import shutil
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from rendarr.models import Episode, HistoryEvent, Movie, RootFolder, Series
from rendarr.services.release_parser import parse_release_title
from rendarr.services.settings_store import get_effective_settings

VIDEO_EXTENSIONS = {".mkv", ".mp4", ".avi", ".m4v", ".ts", ".mov", ".wmv"}
SUBTITLE_EXTENSIONS = {".srt", ".ass", ".ssa", ".vtt"}
ILLEGAL_CHARS_RE = re.compile(r'[<>:"/\\|?*]+')
SRT_TIMECODE_RE = re.compile(r"(\d{2}:\d{2}:\d{2})[,.](\d{3})")
CUE_LINE_RE = re.compile(
    r"^(?P<start>\d{1,2}:\d{2}:\d{2}[,.]\d{3}|\d{1,2}:\d{2}[,.]\d{3})\s+-->\s+"
    r"(?P<end>\d{1,2}:\d{2}:\d{2}[,.]\d{3}|\d{1,2}:\d{2}[,.]\d{3})(?P<rest>.*)$"
)

LANGUAGE_ALIASES: dict[str, str] = {
    "en": "en",
    "eng": "en",
    "english": "en",
    "es": "es",
    "spa": "es",
    "spanish": "es",
    "espanol": "es",
    "fr": "fr",
    "fre": "fr",
    "fra": "fr",
    "french": "fr",
    "francais": "fr",
    "de": "de",
    "ger": "de",
    "deu": "de",
    "german": "de",
    "deutsch": "de",
    "it": "it",
    "ita": "it",
    "italian": "it",
    "italiano": "it",
    "pt": "pt",
    "por": "pt",
    "portuguese": "pt",
    "portugues": "pt",
    "ja": "ja",
    "jpn": "ja",
    "japanese": "ja",
    "ko": "ko",
    "kor": "ko",
    "korean": "ko",
    "zh": "zh",
    "chi": "zh",
    "zho": "zh",
    "chinese": "zh",
    "ar": "ar",
    "ara": "ar",
    "arabic": "ar",
    "ru": "ru",
    "rus": "ru",
    "russian": "ru",
    "nl": "nl",
    "dut": "nl",
    "nld": "nl",
    "dutch": "nl",
    "sv": "sv",
    "swe": "sv",
    "swedish": "sv",
    "no": "no",
    "nor": "no",
    "norwegian": "no",
    "da": "da",
    "dan": "da",
    "danish": "da",
    "fi": "fi",
    "fin": "fi",
    "finnish": "fi",
    "pl": "pl",
    "pol": "pl",
    "polish": "pl",
    "tr": "tr",
    "tur": "tr",
    "turkish": "tr",
    "hi": "hi",
    "hin": "hi",
    "hindi": "hi",
    "und": "und",
}

LANGUAGE_LABELS: dict[str, str] = {
    "en": "English",
    "es": "Spanish",
    "fr": "French",
    "de": "German",
    "it": "Italian",
    "pt": "Portuguese",
    "ja": "Japanese",
    "ko": "Korean",
    "zh": "Chinese",
    "ar": "Arabic",
    "ru": "Russian",
    "nl": "Dutch",
    "sv": "Swedish",
    "no": "Norwegian",
    "da": "Danish",
    "fi": "Finnish",
    "pl": "Polish",
    "tr": "Turkish",
    "hi": "Hindi",
    "und": "Default",
}


def sanitize_filename(name: str) -> str:
    """Remove filesystem-unsafe characters while preserving readability."""
    cleaned = ILLEGAL_CHARS_RE.sub("", name).strip()
    return cleaned.rstrip(".") or "Unknown"


def normalize_language_code(raw: str | None) -> str:
    """Normalize a language code or full name into an ISO-639-1 token."""
    cleaned = re.sub(r"^\d+[_\s-]+", "", (raw or "").strip().lower())
    cleaned = re.sub(r"[^a-z]", "", cleaned)
    if cleaned in LANGUAGE_ALIASES:
        return LANGUAGE_ALIASES[cleaned]
    if 2 <= len(cleaned) <= 3:
        return cleaned
    return "und"


def _extract_subtitle_language(
    video_stem: str, sub_path: Path, *, root: Path | None = None
) -> str:
    """Extract normalized language token from a sidecar or nested-subfolder subtitle path."""
    sub_stem = sub_path.stem
    if sub_stem.startswith(video_stem):
        remainder = sub_stem[len(video_stem) :].lstrip("._- ")
    else:
        remainder = sub_stem
    parts = [p.lower() for p in re.split(r"[._\s-]+", remainder) if p] if remainder else []
    for token in reversed(parts):
        stripped = re.sub(r"^\d+", "", token)
        if stripped in {"hi", "forced", "sdh", "cc", "srt", "vtt", "ass"}:
            continue
        if stripped in LANGUAGE_ALIASES:
            return LANGUAGE_ALIASES[stripped]

    # Walk ancestor folder names up to root (e.g. Subs/Spanish/forced/track.srt -> 'es')
    ancestor_names: list[str] = []
    if root and root.is_dir():
        try:
            rel_parts = sub_path.resolve().relative_to(root.resolve()).parts[:-1]
            ancestor_names = list(reversed(rel_parts))
        except ValueError:
            ancestor_names = [p.name for p in sub_path.parents[:4]]
    else:
        ancestor_names = [p.name for p in sub_path.parents[:4]]

    for folder_name in ancestor_names:
        if folder_name.lower() in {"hi", "forced", "sdh", "cc", "sub", "subs", "subtitle", "subtitles"}:
            continue
        folder_token = normalize_language_code(folder_name)
        if folder_token != "und":
            return folder_token

    for token in parts:
        stripped = re.sub(r"^\d+", "", token)
        if stripped in {"hi", "forced", "sdh", "cc"} or stripped.isdigit():
            continue
        if len(stripped) <= 3 and stripped.isalpha():
            return stripped
    return "und"


def _is_language_only_stem(sub_stem: str) -> bool:
    """Return True if a subtitle stem only contains language/track tokens (e.g. '2_English', 'en')."""
    parts = [p.lower() for p in re.split(r"[._\s-]+", sub_stem) if p]
    if not parts:
        return False
    for token in parts:
        stripped = re.sub(r"^\d+", "", token)
        if not stripped or stripped in {"hi", "forced", "sdh", "cc", "sub", "subs"}:
            continue
        if stripped in LANGUAGE_ALIASES:
            continue
        return False
    return True


def _episode_tag_matches(video_path: Path, sub_path: Path, root: Path) -> bool | None:
    """Return True/False when video and subtitle path both encode episode numbers, else None."""
    vid_parsed = parse_release_title(video_path.stem)
    if vid_parsed.season is None or not vid_parsed.episodes:
        return None
    try:
        rel_str = " ".join(sub_path.resolve().relative_to(root.resolve()).parts)
    except ValueError:
        rel_str = f"{sub_path.parent.name} {sub_path.stem}"
    sub_parsed = parse_release_title(rel_str)
    if sub_parsed.season is None or not sub_parsed.episodes:
        return None
    return (
        sub_parsed.season == vid_parsed.season
        and bool(set(sub_parsed.episodes) & set(vid_parsed.episodes))
    )


def _collect_subtitle_candidates(video_path: Path, search_root: Path | None = None) -> list[Path]:
    """Collect sidecar subtitles near a video and across every subfolder under search_root."""
    stem = video_path.stem
    root = search_root if search_root and search_root.is_dir() else video_path.parent
    candidates: list[Path] = []
    seen: set[Path] = set()

    def _add(p: Path) -> None:
        resolved = p.resolve()
        if resolved not in seen:
            seen.add(resolved)
            candidates.append(p)

    # Count non-sample video files in root to avoid cross-matching siblings in shared folders
    video_count = 0
    if root.is_dir():
        video_count = sum(
            1
            for f in root.rglob("*")
            if f.is_file() and f.suffix.lower() in VIDEO_EXTENSIONS and "sample" not in f.stem.lower()
        )
    single_video_folder = video_count <= 1

    # 1. Direct siblings beside the video file
    if video_path.parent.is_dir():
        for sibling in sorted(video_path.parent.iterdir()):
            if not sibling.is_file() or sibling.suffix.lower() not in SUBTITLE_EXTENSIONS:
                continue
            if "sample" in sibling.stem.lower():
                continue
            if (
                single_video_folder
                or sibling.stem.startswith(stem)
                or _episode_tag_matches(video_path, sibling, root) is True
            ):
                _add(sibling)

    # 2. Check every subfolder under root
    if root.is_dir():
        for p in sorted(root.rglob("*")):
            if not p.is_file() or p.suffix.lower() not in SUBTITLE_EXTENSIONS:
                continue
            if "sample" in p.stem.lower():
                continue
            if p.parent == video_path.parent:
                continue

            if single_video_folder:
                _add(p)
                continue

            ep_match = _episode_tag_matches(video_path, p, root)
            if ep_match is True:
                _add(p)
                continue
            if ep_match is False:
                continue

            try:
                rel_parts = p.resolve().relative_to(root.resolve()).parts[:-1]
            except ValueError:
                rel_parts = (p.parent.name,)

            in_video_dir = video_path.parent != root and video_path.parent in p.parents
            matches_stem = p.stem.startswith(stem) or any(part.startswith(stem) for part in rel_parts)
            in_sub_dir = any(
                part.lower() in {"sub", "subs", "subtitle", "subtitles"} for part in rel_parts
            )
            if in_video_dir or matches_stem or in_sub_dir:
                _add(p)

    return candidates


def find_sidecar_subtitle_files(
    video_path: Path, *, search_root: Path | None = None
) -> list[dict[str, Any]]:
    """Return discovered sidecar or nested-subfolder subtitle files for a video file."""
    if not video_path.exists():
        return []
    stem = video_path.stem
    root = search_root if search_root and search_root.is_dir() else video_path.parent
    candidates = _collect_subtitle_candidates(video_path, search_root=search_root)

    tracks: list[dict[str, Any]] = []
    for idx, sub_path in enumerate(candidates):
        lang = _extract_subtitle_language(stem, sub_path, root=root)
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


def _parse_cue_ms(raw: str) -> int:
    clean = raw.strip().replace(",", ".")
    parts = clean.split(":")
    if len(parts) == 2:
        h = 0
        m, s_ms = parts
    elif len(parts) == 3:
        h_str, m, s_ms = parts
        h = int(h_str)
    else:
        return 0
    sec_str, ms_str = s_ms.split(".")
    return ((h * 3600) + (int(m) * 60) + int(sec_str)) * 1000 + int(ms_str.ljust(3, "0")[:3])


def _format_cue_ms(total_ms: int, sep: str = ".") -> str:
    clamped = max(0, total_ms)
    h = clamped // 3_600_000
    rem = clamped % 3_600_000
    m = rem // 60_000
    rem %= 60_000
    s = rem // 1_000
    ms = rem % 1_000
    return f"{h:02d}:{m:02d}:{s:02d}{sep}{ms:03d}"


def _shift_cue_text(normalized: str, *, offset_ms: int = 0, target_sep: str = ".") -> str:
    lines = normalized.split("\n")
    out: list[str] = []
    i = 0
    while i < len(lines):
        line = lines[i]
        m = CUE_LINE_RE.match(line.strip())
        if m:
            start_ms = _parse_cue_ms(m.group("start")) + offset_ms
            end_ms = _parse_cue_ms(m.group("end")) + offset_ms
            if end_ms <= 0:
                # Skip cue completely shifted before start of video; advance past cue body
                i += 1
                while i < len(lines) and lines[i].strip() != "":
                    i += 1
                i += 1
                continue
            start_ms = max(0, start_ms)
            end_ms = max(start_ms + 100, end_ms)
            rest = m.group("rest") or ""
            out.append(
                f"{_format_cue_ms(start_ms, target_sep)} --> {_format_cue_ms(end_ms, target_sep)}{rest}"
            )
        else:
            out.append(line)
        i += 1
    return "\n".join(out)


def subtitle_file_to_vtt(sub_path: Path, *, offset_ms: int = 0) -> str:
    """Convert .vtt, .srt, or .ass/.ssa subtitle file content to synced WebVTT text."""
    raw = sub_path.read_text(encoding="utf-8", errors="replace").lstrip("\ufeff")
    normalized = raw.replace("\r\n", "\n").replace("\r", "\n")
    ext = sub_path.suffix.lower()
    if ext == ".vtt":
        body = normalized if normalized.lstrip().startswith("WEBVTT") else f"WEBVTT\n\n{normalized}"
        return _shift_cue_text(body, offset_ms=offset_ms, target_sep=".")
    if ext == ".srt":
        shifted = _shift_cue_text(normalized, offset_ms=offset_ms, target_sep=".")
        body = SRT_TIMECODE_RE.sub(r"\1.\2", shifted)
        return f"WEBVTT\n\n{body}"

    # ASS/SSA Dialogue line extraction to WebVTT
    cues: list[str] = ["WEBVTT", ""]
    for line in normalized.splitlines():
        if not line.startswith("Dialogue:"):
            continue
        fields = line[len("Dialogue:") :].split(",", 9)
        if len(fields) < 10:
            continue
        start_str = _ass_time_to_vtt(fields[1].strip())
        end_str = _ass_time_to_vtt(fields[2].strip())
        text = re.sub(r"\{[^}]*\}", "", fields[9]).replace("\\N", "\n").replace("\\n", "\n").strip()
        if start_str and end_str and text:
            start_ms = _parse_cue_ms(start_str) + offset_ms
            end_ms = _parse_cue_ms(end_str) + offset_ms
            if end_ms <= 0:
                continue
            start_ms = max(0, start_ms)
            end_ms = max(start_ms + 100, end_ms)
            cues.append(f"{_format_cue_ms(start_ms, '.')} --> {_format_cue_ms(end_ms, '.')}")
            cues.append(text)
            cues.append("")
    return "\n".join(cues)


def shift_subtitle_file(sub_path: Path, offset_ms: int) -> None:
    """Persist a time synchronization offset directly into an .srt or .vtt subtitle file."""
    if offset_ms == 0 or not sub_path.exists():
        return
    ext = sub_path.suffix.lower()
    raw = sub_path.read_text(encoding="utf-8", errors="replace").lstrip("\ufeff")
    normalized = raw.replace("\r\n", "\n").replace("\r", "\n")
    if ext == ".srt":
        updated = _shift_cue_text(normalized, offset_ms=offset_ms, target_sep=",")
        sub_path.write_text(updated, encoding="utf-8")
    elif ext == ".vtt":
        updated = _shift_cue_text(normalized, offset_ms=offset_ms, target_sep=".")
        sub_path.write_text(updated, encoding="utf-8")


def _ass_time_to_vtt(raw: str) -> str:
    m = re.match(r"^(\d+):(\d{2}):(\d{2})\.(\d{2})$", raw)
    if not m:
        return ""
    h, mn, sec, cs = m.groups()
    return f"{int(h):02d}:{mn}:{sec}.{cs}0"


def scan_sidecar_subtitles(video_path: Path) -> list[str]:
    """Detect sidecar subtitle languages adjacent to a video file."""
    return sorted({track["language"] for track in find_sidecar_subtitle_files(video_path)})


def import_sidecar_subtitles(source_path: Path, video_src: Path, target_video: Path) -> list[str]:
    """Copy or hardlink subtitle files from a torrent download folder alongside the imported video."""
    search_root = source_path if source_path.is_dir() else video_src.parent
    tracks = find_sidecar_subtitle_files(video_src, search_root=search_root)
    used_names: set[str] = set()
    for track in tracks:
        sub_src: Path = track["path"]
        lang = track["language"] or "und"
        ext = sub_src.suffix.lower()
        candidate_name = f"{target_video.stem}.{lang}{ext}"
        suffix_idx = 1
        while candidate_name in used_names:
            candidate_name = f"{target_video.stem}.{lang}.{suffix_idx}{ext}"
            suffix_idx += 1
        used_names.add(candidate_name)
        transfer_media_file(sub_src, target_video.with_name(candidate_name))
    return scan_sidecar_subtitles(target_video)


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


def transfer_media_file(
    src: Path, dst: Path, *, prefer_hardlink: bool = True, mode: str | None = None
) -> Path:
    """Place video file at destination via hardlink, copy, or move."""
    effective_mode = (mode or ("hardlink" if prefer_hardlink else "copy")).strip().lower()
    dst.parent.mkdir(parents=True, exist_ok=True)
    if dst.exists():
        dst.unlink()
    if effective_mode == "move":
        shutil.move(str(src), str(dst))
        return dst
    if effective_mode == "hardlink":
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

    effective = await get_effective_settings(session)
    target = build_movie_target(Path(root_folder.path), movie, video.suffix.lower())
    transfer_media_file(video, target, mode=str(effective.get("file_import_mode", "hardlink")))
    parsed = parse_release_title(video.name)

    movie.has_file = True
    movie.file_path = str(target)
    movie.file_size_bytes = target.stat().st_size
    movie.quality = parsed.quality
    movie.release_group = parsed.release_group
    movie.subtitles_found = import_sidecar_subtitles(source_path, video, target)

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

    effective = await get_effective_settings(session)
    target = build_episode_target(Path(root_folder.path), series, episode, video.suffix.lower())
    transfer_media_file(video, target, mode=str(effective.get("file_import_mode", "hardlink")))
    parsed = parse_release_title(video.name)

    episode.has_file = True
    episode.file_path = str(target)
    episode.file_size_bytes = target.stat().st_size
    episode.quality = parsed.quality
    episode.release_group = parsed.release_group
    episode.subtitles_found = import_sidecar_subtitles(source_path, video, target)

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
