"""Library scanner, file organizer, and completed-download importer."""

from __future__ import annotations

import os
import re
import shutil
from datetime import date
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from rendarr.config import settings
from rendarr.models import (
    Episode,
    HistoryEvent,
    Movie,
    QualityProfile,
    RootFolder,
    Series,
    SubtitleProfile,
)
from rendarr.services.metadata import MetadataItem, MetadataService
from rendarr.services.release_parser import ParsedRelease, parse_release_title
from rendarr.services.settings_store import get_effective_settings

VIDEO_EXTENSIONS = {".mkv", ".mp4", ".avi", ".m4v", ".ts", ".mov", ".wmv"}
SUBTITLE_EXTENSIONS = {".srt", ".ass", ".ssa", ".vtt"}
ILLEGAL_CHARS_RE = re.compile(r'[<>:"/\\|?*]+')
SAMPLE_FILE_RE = re.compile(r"\bsample\b", re.IGNORECASE)
SEASON_FOLDER_RE = re.compile(r"^(?:season|s)\s*0*(\d+)$", re.IGNORECASE)
EP_TAG_START_RE = re.compile(r"^(?:S\d{1,2}E\d{1,3}|\d{1,2}x\d{1,3})\b", re.IGNORECASE)
NUMERIC_EP_START_RE = re.compile(r"^(?:ep(?:isode)?[\s._-]*)?(\d{1,3})(?:\b|[._\s-])", re.IGNORECASE)
GENERIC_MOVIE_STEMS = {"movie", "video", "film", "feature", "main"}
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
    "uk": "uk",
    "ukr": "uk",
    "ukrainian": "uk",
    "cs": "cs",
    "cze": "cs",
    "ces": "cs",
    "czech": "cs",
    "el": "el",
    "gre": "el",
    "ell": "el",
    "greek": "el",
    "he": "he",
    "heb": "he",
    "hebrew": "he",
    "id": "id",
    "ind": "id",
    "indonesian": "id",
    "vi": "vi",
    "vie": "vi",
    "vietnamese": "vi",
    "th": "th",
    "tha": "th",
    "thai": "th",
    "ro": "ro",
    "rum": "ro",
    "ron": "ro",
    "romanian": "ro",
    "hu": "hu",
    "hun": "hu",
    "hungarian": "hu",
    "bn": "bn",
    "ben": "bn",
    "bengali": "bn",
    "fa": "fa",
    "per": "fa",
    "fas": "fa",
    "persian": "fa",
    "farsi": "fa",
    "bg": "bg",
    "bul": "bg",
    "bulgarian": "bg",
    "hr": "hr",
    "hrv": "hr",
    "croatian": "hr",
    "sr": "sr",
    "srp": "sr",
    "serbian": "sr",
    "sk": "sk",
    "slo": "sk",
    "slk": "sk",
    "slovak": "sk",
    "ms": "ms",
    "may": "ms",
    "msa": "ms",
    "malay": "ms",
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
    "uk": "Ukrainian",
    "cs": "Czech",
    "el": "Greek",
    "he": "Hebrew",
    "id": "Indonesian",
    "vi": "Vietnamese",
    "th": "Thai",
    "ro": "Romanian",
    "hu": "Hungarian",
    "bn": "Bengali",
    "fa": "Persian",
    "bg": "Bulgarian",
    "hr": "Croatian",
    "sr": "Serbian",
    "sk": "Slovak",
    "ms": "Malay",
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


def build_series_folder(root_path: Path, series: Series) -> Path:
    """Return the dedicated folder path for a TV series inside its library root folder."""
    return root_path / sanitize_filename(series.title)


def _resolve_series_folder(root_path: Path, series: Series) -> Path:
    """Return an existing matching series folder in root_path or the canonical series folder."""
    preferred = build_series_folder(root_path, series)
    if preferred.is_dir() or not root_path.is_dir():
        return preferred

    target_norm = _normalize(series.title)
    if not target_norm:
        return preferred

    for child in sorted(root_path.iterdir()):
        if not child.is_dir() or SEASON_FOLDER_RE.match(child.name):
            continue
        parsed = parse_release_title(child.name)
        if parsed.season is not None or parsed.episodes:
            continue
        if _normalize(parsed.clean_title) != target_norm:
            continue
        if series.year is not None and parsed.year is not None and parsed.year != series.year:
            continue
        return child
    return preferred


async def ensure_series_folder(
    session: AsyncSession,
    series: Series,
    *,
    root_folder: RootFolder | None = None,
) -> Path | None:
    """Create the per-series folder inside its TV library root folder if needed."""
    if root_folder is None:
        root_folder = await _resolve_root_folder(session, "series", series.root_folder_id)
    if root_folder is None:
        return None
    series_dir = _resolve_series_folder(Path(root_folder.path), series)
    series_dir.mkdir(parents=True, exist_ok=True)
    if series.root_folder_id is None:
        series.root_folder_id = root_folder.id
    return series_dir


def _is_in_series_folder(file_path: Path, root: Path, series: Series) -> bool:
    """Return True when file_path already resides inside a dedicated folder for series under root."""
    try:
        rel_parts = file_path.resolve().relative_to(root.resolve()).parts
    except (OSError, ValueError):
        return False
    if len(rel_parts) < 2:
        return False
    top = rel_parts[0]
    if SEASON_FOLDER_RE.match(top):
        return False
    if top == sanitize_filename(series.title):
        return True
    top_parsed = parse_release_title(top)
    if top_parsed.season is not None or top_parsed.episodes:
        return False
    if _normalize(top_parsed.clean_title) != _normalize(series.title):
        return False
    if series.year is not None and top_parsed.year is not None and top_parsed.year != series.year:
        return False
    return True


def _cleanup_empty_dirs(start_dir: Path, root: Path) -> None:
    """Remove empty directories from start_dir up to (but excluding) root."""
    try:
        root_resolved = root.resolve()
        cur = start_dir.resolve()
    except OSError:
        return
    while cur != root_resolved and root_resolved in cur.parents:
        try:
            if any(cur.iterdir()):
                break
            cur.rmdir()
        except OSError:
            break
        cur = cur.parent


def _organize_episode_into_series_folder(
    file_path: Path, root: Path, series: Series, season_num: int
) -> Path:
    """Move an unorganized TV episode file (and matching sidecar subtitles) into its series folder."""
    if _is_in_series_folder(file_path, root, series):
        return file_path

    series_dir = _resolve_series_folder(root, series)
    target_dir = series_dir / f"Season {season_num:02d}" if series.season_folder else series_dir
    target_dir.mkdir(parents=True, exist_ok=True)
    target = target_dir / file_path.name

    if target.exists():
        if _canonical_path(target) == _canonical_path(file_path):
            return target
        return file_path

    old_parent = file_path.parent
    sub_moves: list[tuple[Path, Path]] = []
    seen_subs: set[Path] = set()
    used_sub_names: set[str] = set()

    if old_parent.is_dir():
        series_norm = _normalize(series.title)
        for sibling in sorted(old_parent.iterdir()):
            if not sibling.is_file() or sibling.suffix.lower() not in SUBTITLE_EXTENSIONS:
                continue
            if SAMPLE_FILE_RE.search(sibling.stem):
                continue
            sub_clean = _normalize(parse_release_title(sibling.stem).clean_title)
            same_series_ep = (
                _episode_tag_matches(file_path, sibling, root) is True
                and (not sub_clean or sub_clean == series_norm)
            )
            if sibling.stem.startswith(file_path.stem) or same_series_ep:
                dst_sub = target.with_name(sibling.name)
                if not dst_sub.exists() and sibling.name not in used_sub_names:
                    sub_moves.append((sibling, dst_sub))
                    seen_subs.add(sibling.resolve())
                    used_sub_names.add(sibling.name)

        if old_parent != root:
            other_videos = sum(
                1
                for f in old_parent.rglob("*")
                if f.is_file()
                and f.suffix.lower() in VIDEO_EXTENSIONS
                and not SAMPLE_FILE_RE.search(f.stem)
                and _canonical_path(f) != _canonical_path(file_path)
            )
            if other_videos == 0:
                for sub_cand in _collect_subtitle_candidates(file_path, search_root=old_parent):
                    resolved_sub = sub_cand.resolve()
                    if resolved_sub in seen_subs:
                        continue
                    if sub_cand.stem.startswith(file_path.stem):
                        candidate_name = sub_cand.name
                    else:
                        lang = _extract_subtitle_language(file_path.stem, sub_cand, root=old_parent) or "und"
                        ext = sub_cand.suffix.lower()
                        candidate_name = f"{target.stem}.{lang}{ext}"
                        idx = 1
                        while candidate_name in used_sub_names or target.with_name(candidate_name).exists():
                            candidate_name = f"{target.stem}.{lang}.{idx}{ext}"
                            idx += 1
                    dst_sub = target.with_name(candidate_name)
                    if not dst_sub.exists():
                        sub_moves.append((sub_cand, dst_sub))
                        seen_subs.add(resolved_sub)
                        used_sub_names.add(candidate_name)

    shutil.move(str(file_path), str(target))
    for sub_src, sub_dst in sub_moves:
        if sub_src.exists() and not sub_dst.exists():
            sub_parent = sub_src.parent
            shutil.move(str(sub_src), str(sub_dst))
            _cleanup_empty_dirs(sub_parent, root)
    _cleanup_empty_dirs(old_parent, root)
    return target


def build_movie_target(root_path: Path, movie: Movie, ext: str) -> Path:
    title = sanitize_filename(movie.title)
    folder = f"{title} ({movie.year})" if movie.year else title
    return root_path / folder / f"{folder}{ext}"


def build_episode_target(root_path: Path, series: Series, episode: Episode, ext: str) -> Path:
    series_dir = _resolve_series_folder(root_path, series)
    series_name = sanitize_filename(series.title)
    ep_title = sanitize_filename(episode.title)
    season_part = f"Season {episode.season_number:02d}"
    base = series_dir / season_part if series.season_folder else series_dir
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


def _canonical_path(raw: str | Path) -> str:
    """Return normalized resolved filesystem path for duplicate comparison."""
    try:
        resolved = str(Path(raw).resolve())
    except OSError:
        resolved = str(Path(raw))
    return os.path.normcase(resolved)


def _attach_file_to_movie(
    movie: Movie, file_path: Path, parsed: ParsedRelease, root_folder_id: int | None
) -> None:
    """Populate file metadata fields on a Movie from a discovered video file."""
    movie.has_file = True
    movie.file_path = str(file_path)
    movie.file_size_bytes = file_path.stat().st_size
    if parsed.quality != "Unknown" or not movie.quality:
        movie.quality = parsed.quality
    if parsed.release_group or not movie.release_group:
        movie.release_group = parsed.release_group
    movie.subtitles_found = scan_sidecar_subtitles(file_path)
    if movie.root_folder_id is None and root_folder_id is not None:
        movie.root_folder_id = root_folder_id


def _attach_file_to_episode(ep: Episode, file_path: Path, parsed: ParsedRelease) -> None:
    """Populate file metadata fields on an Episode from a discovered video file."""
    ep.has_file = True
    ep.file_path = str(file_path)
    ep.file_size_bytes = file_path.stat().st_size
    if parsed.quality != "Unknown" or not ep.quality:
        ep.quality = parsed.quality
    if parsed.release_group or not ep.release_group:
        ep.release_group = parsed.release_group
    ep.subtitles_found = scan_sidecar_subtitles(file_path)


def _extract_movie_title_year(file_path: Path, root: Path) -> tuple[str, int | None, ParsedRelease]:
    """Infer movie title and release year from a video file and its parent folder."""
    parsed = parse_release_title(file_path.stem)
    title = parsed.clean_title
    year = parsed.year
    if file_path.parent != root:
        parent_parsed = parse_release_title(file_path.parent.name)
        if not _normalize(title) or title.strip().lower() in GENERIC_MOVIE_STEMS:
            if _normalize(parent_parsed.clean_title):
                title = parent_parsed.clean_title
                year = year or parent_parsed.year
        elif year is None and _normalize(parent_parsed.clean_title) == _normalize(title):
            year = parent_parsed.year
    return title, year, parsed


def _extract_episode_info(
    file_path: Path, root: Path
) -> tuple[str, int | None, int, list[int], ParsedRelease] | None:
    """Infer series title, year, season, and episode numbers for a video file."""
    parsed = parse_release_title(file_path.stem)
    rel_parts = file_path.relative_to(root).parts

    if parsed.season is not None and parsed.episodes:
        if EP_TAG_START_RE.match(file_path.stem.strip()):
            if len(rel_parts) >= 2 and not SEASON_FOLDER_RE.match(rel_parts[0]):
                folder_parsed = parse_release_title(rel_parts[0])
                return folder_parsed.clean_title, folder_parsed.year, parsed.season, parsed.episodes, parsed
            return None

        series_title = parsed.clean_title
        series_year = parsed.year
        if series_year is None and len(rel_parts) >= 2 and not SEASON_FOLDER_RE.match(rel_parts[0]):
            folder_parsed = parse_release_title(rel_parts[0])
            if _normalize(folder_parsed.clean_title) == _normalize(series_title) and folder_parsed.year:
                series_year = folder_parsed.year
        return series_title, series_year, parsed.season, parsed.episodes, parsed

    if len(rel_parts) >= 3 and not SEASON_FOLDER_RE.match(rel_parts[0]):
        season_match = SEASON_FOLDER_RE.match(file_path.parent.name)
        ep_match = NUMERIC_EP_START_RE.match(file_path.stem.strip())
        if season_match and ep_match:
            folder_parsed = parse_release_title(rel_parts[0])
            return (
                folder_parsed.clean_title,
                folder_parsed.year,
                int(season_match.group(1)),
                [int(ep_match.group(1))],
                parsed,
            )

    return None


def _pick_best_metadata_match(
    matches: list[dict[str, Any]], title: str, year: int | None
) -> dict[str, Any] | None:
    """Select the closest metadata search match by normalized title and release year."""
    norm_target = _normalize(title)
    if not matches or not norm_target:
        return None
    scored: list[tuple[int, dict[str, Any]]] = []
    for idx, item in enumerate(matches):
        item_title = str(item.get("title") or "")
        norm_item = _normalize(item_title)
        if not norm_item:
            continue
        title_exact = norm_item == norm_target
        title_close = title_exact or norm_target in norm_item or norm_item in norm_target
        if not title_close:
            continue
        item_year = item.get("year")
        year_exact = year is not None and item_year == year
        year_close = year is not None and item_year is not None and abs(item_year - year) <= 1
        if year is not None and item_year is not None and not year_close:
            continue
        score = (100 if title_exact else 50) + (40 if year_exact else (20 if year_close else 0)) - idx
        scored.append((score, item))
    if not scored:
        return None
    scored.sort(key=lambda pair: pair[0], reverse=True)
    return scored[0][1]


def _metadata_item_from_dict(data: dict[str, Any], media_type: str) -> MetadataItem:
    """Convert a search result dictionary into a MetadataItem."""
    rel_raw = data.get("released_date")
    rel_date: date | None = None
    if isinstance(rel_raw, date):
        rel_date = rel_raw
    elif isinstance(rel_raw, str) and rel_raw:
        try:
            rel_date = date.fromisoformat(rel_raw[:10])
        except ValueError:
            rel_date = None
    return MetadataItem(
        media_type=media_type,
        tmdb_id=data.get("tmdb_id"),
        tvdb_id=data.get("tvdb_id"),
        imdb_id=data.get("imdb_id"),
        title=str(data.get("title") or ""),
        original_title=data.get("original_title"),
        year=data.get("year"),
        overview=str(data.get("overview") or ""),
        status=str(data.get("status") or ("released" if media_type == "movie" else "continuing")),
        runtime_minutes=data.get("runtime_minutes"),
        network=data.get("network"),
        genres=list(data.get("genres") or []),
        poster_url=data.get("poster_url"),
        backdrop_url=data.get("backdrop_url"),
        released_date=rel_date,
        vote_average=data.get("vote_average"),
    )


async def _lookup_media_metadata(
    meta: MetadataService, media_type: str, title: str, year: int | None
) -> MetadataItem | None:
    """Best-effort metadata lookup for a movie or series discovered on disk."""
    try:
        matches = await meta.search(title, media_type=media_type)
        best = _pick_best_metadata_match(matches, title, year)
        if best is None and year is not None:
            matches = await meta.search(f"{title} {year}", media_type=media_type)
            best = _pick_best_metadata_match(matches, title, year)
        if best is None:
            return None

        if media_type == "movie":
            details = await meta.get_movie_details(
                tmdb_id=best.get("tmdb_id"),
                imdb_id=best.get("imdb_id"),
                title=best.get("title") or title,
            )
        else:
            details = await meta.get_series_details(
                tmdb_id=best.get("tmdb_id"),
                imdb_id=best.get("imdb_id"),
                title=best.get("title") or title,
            )
        if details is None:
            return _metadata_item_from_dict(best, media_type)

        if not details.poster_url and best.get("poster_url"):
            details.poster_url = best.get("poster_url")
        if not details.backdrop_url and best.get("backdrop_url"):
            details.backdrop_url = best.get("backdrop_url")
        if not details.overview and best.get("overview"):
            details.overview = str(best.get("overview") or "")
        if not details.year and best.get("year"):
            details.year = best.get("year")
        return details
    except Exception:
        return None


async def _backfill_movie_metadata(
    movie: Movie,
    meta: MetadataService,
    movie_by_tmdb: dict[int, Movie],
) -> None:
    """Populate missing poster and metadata fields on an existing Movie."""
    if movie.poster_url and movie.overview:
        return
    details = None
    if movie.tmdb_id or movie.imdb_id:
        try:
            details = await meta.get_movie_details(
                tmdb_id=movie.tmdb_id, imdb_id=movie.imdb_id, title=movie.title
            )
        except Exception:
            details = None
    if details is None:
        details = await _lookup_media_metadata(meta, "movie", movie.title, movie.year)
    if details is None:
        return
    if not movie.poster_url and details.poster_url:
        movie.poster_url = details.poster_url
    if not movie.backdrop_url and details.backdrop_url:
        movie.backdrop_url = details.backdrop_url
    if not movie.overview and details.overview:
        movie.overview = details.overview
    if not movie.imdb_id and details.imdb_id:
        movie.imdb_id = details.imdb_id
    if movie.tmdb_id is None and details.tmdb_id is not None and details.tmdb_id not in movie_by_tmdb:
        movie.tmdb_id = details.tmdb_id
        movie_by_tmdb[details.tmdb_id] = movie
    if not movie.genres and details.genres:
        movie.genres = details.genres
    if not movie.runtime_minutes and details.runtime_minutes:
        movie.runtime_minutes = details.runtime_minutes
    if not movie.released_date and details.released_date:
        movie.released_date = details.released_date
    if not movie.year and details.year:
        movie.year = details.year


async def _backfill_series_metadata(
    series: Series,
    meta: MetadataService,
    series_by_tmdb: dict[int, Series],
) -> None:
    """Populate missing poster and metadata fields on an existing Series."""
    if series.poster_url and series.overview:
        return
    details = None
    if series.tmdb_id or series.imdb_id:
        try:
            details = await meta.get_series_details(
                tmdb_id=series.tmdb_id, imdb_id=series.imdb_id, title=series.title
            )
        except Exception:
            details = None
    if details is None:
        details = await _lookup_media_metadata(meta, "series", series.title, series.year)
    if details is None:
        return
    if not series.poster_url and details.poster_url:
        series.poster_url = details.poster_url
    if not series.backdrop_url and details.backdrop_url:
        series.backdrop_url = details.backdrop_url
    if not series.overview and details.overview:
        series.overview = details.overview
    if not series.imdb_id and details.imdb_id:
        series.imdb_id = details.imdb_id
    if series.tmdb_id is None and details.tmdb_id is not None and details.tmdb_id not in series_by_tmdb:
        series.tmdb_id = details.tmdb_id
        series_by_tmdb[details.tmdb_id] = series
    if not series.genres and details.genres:
        series.genres = details.genres
    if not series.year and details.year:
        series.year = details.year


async def match_existing_movie_file_on_disk(session: AsyncSession, movie: Movie) -> bool:
    """Check movie root folders for a matching file already on disk and attach it."""
    if movie.has_file:
        return True
    target_norm = _normalize(movie.title)
    if not target_norm:
        return False
    rfs = list(
        (await session.execute(select(RootFolder).where(RootFolder.media_type == "movie"))).scalars().all()
    )
    for rf in rfs:
        root = Path(rf.path)
        if not root.exists():
            continue
        candidates = [
            p
            for p in root.rglob("*")
            if p.is_file()
            and p.suffix.lower() in VIDEO_EXTENSIONS
            and not SAMPLE_FILE_RE.search(p.stem)
        ]
        candidates.sort(key=lambda p: p.stat().st_size, reverse=True)
        for file_path in candidates:
            title, _, parsed = _extract_movie_title_year(file_path, root)
            if _normalize(title) == target_norm:
                _attach_file_to_movie(movie, file_path, parsed, rf.id)
                await session.commit()
                return True
    return False


async def match_existing_series_files_on_disk(session: AsyncSession, series: Series) -> int:
    """Ensure the series folder exists and attach/organize matching episode files already on disk."""
    await ensure_series_folder(session, series)
    target_norm = _normalize(series.title)
    if not target_norm:
        return 0
    rfs = list(
        (await session.execute(select(RootFolder).where(RootFolder.media_type == "series"))).scalars().all()
    )
    ep_rows = list(
        (await session.execute(select(Episode).where(Episode.series_id == series.id))).scalars().all()
    )
    ep_lookup = {(e.season_number, e.episode_number): e for e in ep_rows}
    matched = 0
    for rf in rfs:
        root = Path(rf.path)
        if not root.exists():
            continue
        for file_path in sorted(root.rglob("*")):
            if (
                not file_path.is_file()
                or file_path.suffix.lower() not in VIDEO_EXTENSIONS
                or SAMPLE_FILE_RE.search(file_path.stem)
            ):
                continue
            ep_info = _extract_episode_info(file_path, root)
            if ep_info is None:
                continue
            series_title, _, season_num, ep_numbers, parsed = ep_info
            if _normalize(series_title) != target_norm:
                continue
            if series.root_folder_id is None:
                series.root_folder_id = rf.id
            if not _is_in_series_folder(file_path, root, series):
                file_path = _organize_episode_into_series_folder(file_path, root, series, season_num)
            for ep_num in ep_numbers:
                ep = ep_lookup.get((season_num, ep_num))
                if ep is None:
                    ep = Episode(
                        series_id=series.id,
                        season_number=season_num,
                        episode_number=ep_num,
                        title=f"Episode {ep_num}",
                        monitored=True,
                    )
                    session.add(ep)
                    await session.flush()
                    ep_lookup[(season_num, ep_num)] = ep
                if not ep.has_file:
                    _attach_file_to_episode(ep, file_path, parsed)
                    matched += 1
    if matched:
        await session.commit()
    return matched


async def scan_library(session: AsyncSession) -> dict[str, int]:
    """Scan root folders to reconcile files, add missing library items from disk, and refresh subtitles."""
    movies = list((await session.execute(select(Movie))).scalars().all())
    series_list = list((await session.execute(select(Series))).scalars().all())
    episodes = list((await session.execute(select(Episode))).scalars().all())
    root_folders = list((await session.execute(select(RootFolder))).scalars().all())

    # Relocate stale root folder paths if the data directory was moved/renamed
    known_rf_paths = {rf.path for rf in root_folders}
    for rf in root_folders:
        if Path(rf.path).exists():
            continue
        sub = "movies" if rf.media_type == "movie" else "tv"
        local_dir = (settings.data_dir / "media" / sub).resolve()
        if local_dir.exists() and str(local_dir) not in known_rf_paths:
            rf.path = str(local_dir)
            known_rf_paths.add(rf.path)

    default_qp_id = (
        await session.execute(
            select(QualityProfile.id)
            .order_by(QualityProfile.sort_order.asc(), QualityProfile.id.asc())
            .limit(1)
        )
    ).scalar_one_or_none()
    default_sp_id = (await session.execute(select(SubtitleProfile.id).limit(1))).scalar_one_or_none()

    effective = await get_effective_settings(session)
    auto_add_on_scan = bool(effective.get("auto_add_on_scan", True))
    meta = MetadataService.from_settings(effective)
    meta.timeout = min(meta.timeout, 5.0)

    updated_movies = 0
    updated_episodes = 0
    added_movies = 0
    added_series = 0

    # Refresh existing tracked files & sidecar subtitles
    for movie in movies:
        if movie.file_path:
            p = Path(movie.file_path)
            if p.exists():
                movie.has_file = True
                movie.file_size_bytes = p.stat().st_size
                movie.subtitles_found = scan_sidecar_subtitles(p)
            else:
                if movie.has_file:
                    updated_movies += 1
                movie.has_file = False
                movie.subtitles_found = []

    series_by_id: dict[int, Series] = {s.id: s for s in series_list}
    series_roots = [
        Path(rf.path)
        for rf in root_folders
        if rf.media_type == "series" and Path(rf.path).exists()
    ]
    moved_episode_files: dict[str, Path] = {}

    for ep in episodes:
        if ep.file_path:
            old_canon = _canonical_path(ep.file_path)
            if old_canon in moved_episode_files:
                p = moved_episode_files[old_canon]
                ep.file_path = str(p)
                ep.has_file = True
                ep.file_size_bytes = p.stat().st_size
                ep.subtitles_found = scan_sidecar_subtitles(p)
                updated_episodes += 1
                continue
            p = Path(ep.file_path)
            if p.exists():
                ep_series = series_by_id.get(ep.series_id)
                if ep_series is not None:
                    for s_root in series_roots:
                        try:
                            p.resolve().relative_to(s_root.resolve())
                        except (OSError, ValueError):
                            continue
                        if not _is_in_series_folder(p, s_root, ep_series):
                            new_p = _organize_episode_into_series_folder(
                                p, s_root, ep_series, ep.season_number
                            )
                            if _canonical_path(new_p) != old_canon:
                                moved_episode_files[old_canon] = new_p
                                p = new_p
                                ep.file_path = str(p)
                                updated_episodes += 1
                        break
                ep.has_file = True
                ep.file_size_bytes = p.stat().st_size
                ep.subtitles_found = scan_sidecar_subtitles(p)
            else:
                if ep.has_file:
                    updated_episodes += 1
                ep.has_file = False
                ep.subtitles_found = []

    for series in series_list:
        await ensure_series_folder(session, series)

    # Match untracked files in root folders and auto-add missing movies/series from disk
    series_by_norm: dict[str, Series] = {_normalize(s.title): s for s in series_list}
    series_by_tmdb: dict[int, Series] = {s.tmdb_id: s for s in series_list if s.tmdb_id is not None}
    series_by_imdb: dict[str, Series] = {s.imdb_id: s for s in series_list if s.imdb_id}

    movie_by_norm: dict[str, Movie] = {_normalize(m.title): m for m in movies}
    movie_by_tmdb: dict[int, Movie] = {m.tmdb_id: m for m in movies if m.tmdb_id is not None}
    movie_by_imdb: dict[str, Movie] = {m.imdb_id: m for m in movies if m.imdb_id}

    ep_lookup: dict[tuple[int, int, int], Episode] = {
        (e.series_id, e.season_number, e.episode_number): e for e in episodes
    }
    tracked_movie_paths = {_canonical_path(m.file_path) for m in movies if m.file_path and m.has_file}
    tracked_episode_paths = {_canonical_path(e.file_path) for e in episodes if e.file_path and e.has_file}
    claimed_movie_dirs: set[str] = set()

    for m in movies:
        if m.has_file and m.file_path:
            mp = Path(m.file_path)
            if _normalize(parse_release_title(mp.parent.name).clean_title) == _normalize(m.title):
                claimed_movie_dirs.add(_canonical_path(mp.parent))

    for rf in root_folders:
        root = Path(rf.path)
        if not root.exists():
            continue
        video_files = [
            p
            for p in root.rglob("*")
            if p.is_file()
            and p.suffix.lower() in VIDEO_EXTENSIONS
            and not SAMPLE_FILE_RE.search(p.stem)
        ]

        if rf.media_type == "movie":
            video_files.sort(key=lambda p: p.stat().st_size, reverse=True)
            for file_path in video_files:
                canon = _canonical_path(file_path)
                if canon in tracked_movie_paths:
                    continue
                if file_path.parent != root and _canonical_path(file_path.parent) in claimed_movie_dirs:
                    continue

                title, year, parsed = _extract_movie_title_year(file_path, root)
                norm = _normalize(title)
                if not norm:
                    continue

                existing_movie = movie_by_norm.get(norm)
                if existing_movie is not None:
                    if not existing_movie.has_file:
                        _attach_file_to_movie(existing_movie, file_path, parsed, rf.id)
                        tracked_movie_paths.add(canon)
                        updated_movies += 1
                    if not existing_movie.poster_url:
                        await _backfill_movie_metadata(existing_movie, meta, movie_by_tmdb)
                    if (
                        file_path.parent != root
                        and _normalize(parse_release_title(file_path.parent.name).clean_title) == norm
                    ):
                        claimed_movie_dirs.add(_canonical_path(file_path.parent))
                    continue

                if not auto_add_on_scan:
                    continue

                details = await _lookup_media_metadata(meta, "movie", title, year)
                if details is not None:
                    matched_existing = (
                        (movie_by_tmdb.get(details.tmdb_id) if details.tmdb_id is not None else None)
                        or (movie_by_imdb.get(details.imdb_id) if details.imdb_id else None)
                        or (movie_by_norm.get(_normalize(details.title)) if details.title else None)
                    )
                    if matched_existing is not None:
                        movie_by_norm[norm] = matched_existing
                        if not matched_existing.has_file:
                            _attach_file_to_movie(matched_existing, file_path, parsed, rf.id)
                            tracked_movie_paths.add(canon)
                            updated_movies += 1
                        if (
                            file_path.parent != root
                            and _normalize(parse_release_title(file_path.parent.name).clean_title) == norm
                        ):
                            claimed_movie_dirs.add(_canonical_path(file_path.parent))
                        continue

                new_movie = Movie(
                    tmdb_id=details.tmdb_id if details else None,
                    imdb_id=details.imdb_id if details else None,
                    title=(details.title if details and details.title else title),
                    original_title=details.original_title if details else None,
                    year=(details.year if details and details.year else year),
                    overview=details.overview if details else "",
                    status=(details.status if details and details.status else "released"),
                    runtime_minutes=details.runtime_minutes if details else None,
                    genres=details.genres if details else [],
                    poster_url=details.poster_url if details else None,
                    backdrop_url=details.backdrop_url if details else None,
                    released_date=details.released_date if details else None,
                    monitored=True,
                    quality_profile_id=default_qp_id,
                    subtitle_profile_id=default_sp_id,
                    root_folder_id=rf.id,
                )
                _attach_file_to_movie(new_movie, file_path, parsed, rf.id)
                session.add(new_movie)
                await session.flush()
                session.add(
                    HistoryEvent(
                        event_type="library_added",
                        media_type="movie",
                        title=new_movie.title,
                        source_title=file_path.name,
                        details={
                            "movie_id": new_movie.id,
                            "year": new_movie.year,
                            "source": "disk_scan",
                        },
                    )
                )
                movie_by_norm[norm] = new_movie
                movie_by_norm[_normalize(new_movie.title)] = new_movie
                if new_movie.tmdb_id is not None:
                    movie_by_tmdb[new_movie.tmdb_id] = new_movie
                if new_movie.imdb_id:
                    movie_by_imdb[new_movie.imdb_id] = new_movie
                tracked_movie_paths.add(canon)
                if (
                    file_path.parent != root
                    and _normalize(parse_release_title(file_path.parent.name).clean_title) == norm
                ):
                    claimed_movie_dirs.add(_canonical_path(file_path.parent))
                added_movies += 1

        elif rf.media_type == "series":
            for file_path in sorted(video_files):
                canon = _canonical_path(file_path)
                if canon in tracked_episode_paths:
                    continue

                ep_info = _extract_episode_info(file_path, root)
                if ep_info is None:
                    continue
                series_title, series_year, season_num, ep_numbers, parsed = ep_info
                norm = _normalize(series_title)
                if not norm:
                    continue

                matched_series = series_by_norm.get(norm)
                if matched_series is None and not auto_add_on_scan:
                    continue
                if matched_series is None:
                    details = await _lookup_media_metadata(meta, "series", series_title, series_year)
                    if details is not None:
                        matched_existing = (
                            (series_by_tmdb.get(details.tmdb_id) if details.tmdb_id is not None else None)
                            or (series_by_imdb.get(details.imdb_id) if details.imdb_id else None)
                            or (series_by_norm.get(_normalize(details.title)) if details.title else None)
                        )
                        if matched_existing is not None:
                            series_by_norm[norm] = matched_existing
                            matched_series = matched_existing

                if matched_series is None:
                    matched_series = Series(
                        tmdb_id=details.tmdb_id if details else None,
                        tvdb_id=details.tvdb_id if details else None,
                        imdb_id=details.imdb_id if details else None,
                        title=(details.title if details and details.title else series_title),
                        year=(details.year if details and details.year else series_year),
                        overview=details.overview if details else "",
                        status=(details.status if details and details.status else "continuing"),
                        network=details.network if details else None,
                        genres=details.genres if details else [],
                        poster_url=details.poster_url if details else None,
                        backdrop_url=details.backdrop_url if details else None,
                        monitored=True,
                        season_folder=True,
                        quality_profile_id=default_qp_id,
                        subtitle_profile_id=default_sp_id,
                        root_folder_id=rf.id,
                    )
                    session.add(matched_series)
                    await session.flush()

                    if details and details.episodes:
                        for ep_data in details.episodes:
                            ep_key = (matched_series.id, ep_data["season_number"], ep_data["episode_number"])
                            if ep_key in ep_lookup:
                                continue
                            ep_row = Episode(
                                series_id=matched_series.id,
                                season_number=ep_data["season_number"],
                                episode_number=ep_data["episode_number"],
                                title=ep_data["title"],
                                overview=ep_data["overview"],
                                air_date=ep_data["air_date"],
                                monitored=ep_data["monitored"],
                            )
                            session.add(ep_row)
                            ep_lookup[ep_key] = ep_row
                        await session.flush()

                    session.add(
                        HistoryEvent(
                            event_type="library_added",
                            media_type="series",
                            title=matched_series.title,
                            source_title=file_path.name,
                            details={
                                "series_id": matched_series.id,
                                "year": matched_series.year,
                                "source": "disk_scan",
                            },
                        )
                    )
                    series_by_norm[norm] = matched_series
                    series_by_norm[_normalize(matched_series.title)] = matched_series
                    if matched_series.tmdb_id is not None:
                        series_by_tmdb[matched_series.tmdb_id] = matched_series
                    if matched_series.imdb_id:
                        series_by_imdb[matched_series.imdb_id] = matched_series
                    added_series += 1
                elif matched_series.root_folder_id is None:
                    matched_series.root_folder_id = rf.id

                if not matched_series.poster_url:
                    await _backfill_series_metadata(matched_series, meta, series_by_tmdb)

                await ensure_series_folder(session, matched_series, root_folder=rf)
                if not _is_in_series_folder(file_path, root, matched_series):
                    file_path = _organize_episode_into_series_folder(
                        file_path, root, matched_series, season_num
                    )
                    canon = _canonical_path(file_path)

                for ep_num in ep_numbers:
                    ep = ep_lookup.get((matched_series.id, season_num, ep_num))
                    if ep is None:
                        ep = Episode(
                            series_id=matched_series.id,
                            season_number=season_num,
                            episode_number=ep_num,
                            title=f"Episode {ep_num}",
                            monitored=True,
                        )
                        session.add(ep)
                        await session.flush()
                        ep_lookup[(matched_series.id, season_num, ep_num)] = ep
                    if not ep.has_file:
                        _attach_file_to_episode(ep, file_path, parsed)
                        updated_episodes += 1
                tracked_episode_paths.add(canon)

    for movie in movies:
        if not movie.poster_url:
            await _backfill_movie_metadata(movie, meta, movie_by_tmdb)
    for series in series_list:
        if not series.poster_url:
            await _backfill_series_metadata(series, meta, series_by_tmdb)

    await session.commit()
    return {
        "movies_updated": updated_movies,
        "episodes_updated": updated_episodes,
        "movies_added": added_movies,
        "series_added": added_series,
    }


def _normalize(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", "", value.lower())


async def _resolve_root_folder(
    session: AsyncSession, media_type: str, folder_id: int | None
) -> RootFolder | None:
    if folder_id:
        rf = await session.get(RootFolder, folder_id)
        if rf and rf.media_type == media_type:
            return rf
    stmt = (
        select(RootFolder)
        .where(RootFolder.media_type == media_type)
        .order_by(RootFolder.is_default.desc(), RootFolder.id.asc())
        .limit(1)
    )
    return (await session.execute(stmt)).scalar_one_or_none()
