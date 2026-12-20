"""Release title parser and quality profile scoring engine."""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass, field

RESOLUTION_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("2160p", re.compile(r"\b(2160p|4k|uhd)\b", re.IGNORECASE)),
    ("1080p", re.compile(r"\b(1080p|1080i)\b", re.IGNORECASE)),
    ("720p", re.compile(r"\b720p\b", re.IGNORECASE)),
    ("480p", re.compile(r"\b(480p|576p|dvdrip)\b", re.IGNORECASE)),
]

SOURCE_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("Remux", re.compile(r"\bremux\b", re.IGNORECASE)),
    ("Bluray", re.compile(r"\b(blu-?ray|bdrip|brrip)\b", re.IGNORECASE)),
    ("WEBDL", re.compile(r"\bweb-?dl\b", re.IGNORECASE)),
    ("WEBRip", re.compile(r"\bweb-?rip\b", re.IGNORECASE)),
    ("HDTV", re.compile(r"\bhdtv\b", re.IGNORECASE)),
    ("HDTS", re.compile(r"\b(hd-?ts|telesync|tele-?sync)\b", re.IGNORECASE)),
    ("CAM", re.compile(r"\b(hd-?cam-?rip|hd-?cam|cam-?rip|cam)\b", re.IGNORECASE)),
]

CODEC_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("AV1", re.compile(r"\bav1\b", re.IGNORECASE)),
    ("x265", re.compile(r"\b(x265|h\.?265|hevc)\b", re.IGNORECASE)),
    ("x264", re.compile(r"\b(x264|h\.?264|avc)\b", re.IGNORECASE)),
]

AUDIO_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("Atmos", re.compile(r"\batmos\b", re.IGNORECASE)),
    ("TrueHD", re.compile(r"\btruehd\b", re.IGNORECASE)),
    ("DTS-HD", re.compile(r"\bdts-?hd\b", re.IGNORECASE)),
    ("DDP5.1", re.compile(r"\b(ddp5\.?1|dd\+5\.?1|eac3)\b", re.IGNORECASE)),
    ("DTS", re.compile(r"\bdts\b", re.IGNORECASE)),
    ("AAC", re.compile(r"\baac\b", re.IGNORECASE)),
]

SEASON_EP_RE = re.compile(
    r"\bS(?P<season>\d{1,2})E(?P<ep>\d{1,3})(?:(?:-E?|E)(?P<ep2>\d{1,3}))?\b",
    re.IGNORECASE,
)
ALT_EP_RE = re.compile(r"\b(?P<season>\d{1,2})x(?P<ep>\d{1,3})\b", re.IGNORECASE)
SEASON_PACK_RE = re.compile(r"\bS(?P<season>\d{1,2})\b(?![E\d])", re.IGNORECASE)
YEAR_RE = re.compile(r"\b(19\d{2}|20\d{2})\b")
GROUP_RE = re.compile(r"-([A-Za-z0-9]{2,20})(?:\.[a-z0-9]{2,4})?$")

QUALITY_RANK: dict[str, int] = {
    "2160p": 400,
    "1080p": 300,
    "720p": 200,
    "480p": 100,
    "SD": 50,
    "Unknown": 0,
}

SOURCE_BONUS: dict[str, int] = {
    "Remux": 45,
    "Bluray": 35,
    "WEBDL": 30,
    "WEBRip": 20,
    "HDTV": 10,
    "HDTS": 5,
    "CAM": -35,
}

DANGEROUS_EXTENSIONS: tuple[str, ...] = (
    ".exe",
    ".msi",
    ".bat",
    ".cmd",
    ".scr",
    ".vbs",
    ".vbe",
    ".ps1",
    ".psm1",
    ".wsf",
    ".wsh",
    ".sh",
    ".bash",
    ".zsh",
    ".csh",
    ".ksh",
    ".lnk",
    ".apk",
    ".xapk",
    ".aab",
    ".ipa",
    ".dmg",
    ".pkg",
    ".deb",
    ".rpm",
    ".appimage",
    ".run",
    ".com",
    ".pif",
    ".hta",
    ".jar",
    ".dll",
    ".elf",
    ".reg",
)
DANGEROUS_EXT_RE = re.compile(
    r"(?:\.(?:exe|msi|bat|cmd|scr|vbs|vbe|ps1|psm1|wsf|wsh|lnk|apk|xapk|aab|ipa|dmg|pkg|deb|rpm|appimage|pif|hta|jar|dll|elf|reg)\b"
    r"|\.(?:sh|bash|zsh|csh|ksh|run|com)(?=$|[\s\]\)\"']))",
    re.IGNORECASE,
)
BIDI_CONTROL_RE = re.compile(r"[\u202a-\u202e\u2066-\u2069]")
NON_FEATURE_EXTRA_RE = re.compile(
    r"\b(trailer|teaser|avance|promo|featurette|soundtrack|ost|sample|remix|acid\s+techno)\b",
    re.IGNORECASE,
)
FOREIGN_DUB_RE = re.compile(
    r"\b(tamil|hindi|telugu|malayalam|kannada|bengali|punjabi|russian|rus|dubbed)\b",
    re.IGNORECASE,
)
VIDEO_EXTENSIONS: tuple[str, ...] = (
    ".mkv",
    ".mp4",
    ".avi",
    ".mov",
    ".m4v",
    ".wmv",
    ".ts",
    ".webm",
    ".mpg",
    ".mpeg",
)


def is_suspicious_release_title(title: str) -> bool:
    """Return True if a release title looks like an executable or bidi-spoofed malware."""
    return bool(DANGEROUS_EXT_RE.search(title) or BIDI_CONTROL_RE.search(title))


@dataclass(slots=True)
class ParsedRelease:
    raw_title: str
    clean_title: str
    year: int | None = None
    season: int | None = None
    episodes: list[int] = field(default_factory=list)
    is_season_pack: bool = False
    resolution: str | None = None
    source: str | None = None
    codec: str | None = None
    audio: str | None = None
    release_group: str | None = None

    @property
    def quality(self) -> str:
        if self.source and self.resolution:
            return f"{self.source}-{self.resolution}"
        return self.resolution or self.source or "Unknown"


def _match_first(patterns: list[tuple[str, re.Pattern[str]]], text: str) -> str | None:
    for label, regex in patterns:
        if regex.search(text):
            return label
    return None


def parse_release_title(raw_title: str) -> ParsedRelease:
    """Parse media title, season/episode, resolution, source, codec, and release group."""
    text = raw_title.strip()
    resolution = _match_first(RESOLUTION_PATTERNS, text)
    source = _match_first(SOURCE_PATTERNS, text)
    codec = _match_first(CODEC_PATTERNS, text)
    audio = _match_first(AUDIO_PATTERNS, text)

    season: int | None = None
    episodes: list[int] = []
    is_season_pack = False
    cut_index = len(text)

    if m := SEASON_EP_RE.search(text):
        season = int(m.group("season"))
        ep1 = int(m.group("ep"))
        ep2 = int(m.group("ep2")) if m.group("ep2") else None
        episodes = list(range(ep1, ep2 + 1)) if ep2 and ep2 >= ep1 else [ep1]
        cut_index = min(cut_index, m.start())
    elif m := ALT_EP_RE.search(text):
        season = int(m.group("season"))
        episodes = [int(m.group("ep"))]
        cut_index = min(cut_index, m.start())
    elif m := SEASON_PACK_RE.search(text):
        season = int(m.group("season"))
        is_season_pack = True
        cut_index = min(cut_index, m.start())

    year: int | None = None
    for ym in YEAR_RE.finditer(text):
        # Avoid mistaking 2160/1080/etc or trailing tokens if earlier match exists
        candidate_year = int(ym.group(1))
        if 1920 <= candidate_year <= 2035:
            year = candidate_year
            if ym.start() < cut_index:
                cut_index = ym.start()
            break

    # Also stop clean_title before resolution/source if no year/episode cut came earlier
    for _, pat in RESOLUTION_PATTERNS + SOURCE_PATTERNS:
        if tm := pat.search(text):
            if 0 < tm.start() < cut_index:
                cut_index = tm.start()

    group_match = GROUP_RE.search(re.sub(r"\[[^\]]+\]$", "", text).strip())
    release_group = group_match.group(1) if group_match else None

    title_fragment = text[:cut_index]
    clean_title = re.sub(r"[._]+", " ", title_fragment)
    clean_title = re.sub(r"[\s\[\]()-]+$", "", clean_title).strip()
    clean_title = re.sub(r"\s{2,}", " ", clean_title).strip()

    return ParsedRelease(
        raw_title=raw_title,
        clean_title=clean_title or text,
        year=year,
        season=season,
        episodes=episodes,
        is_season_pack=is_season_pack,
        resolution=resolution,
        source=source,
        codec=codec,
        audio=audio,
        release_group=release_group,
    )


def score_release(
    parsed: ParsedRelease,
    *,
    allowed_qualities: Iterable[str] | None = None,
    cutoff: str = "720p",
    min_size_mb: int = 0,
    max_size_mb: int = 1_000_000,
    min_seeders: int = 0,
    size_bytes: int = 0,
    seeders: int = 0,
    target_size_mb: int | None = 1024,
) -> tuple[bool, int, list[str]]:
    """Evaluate a parsed release against a quality profile and seeder/size bounds."""
    reasons: list[str] = []
    allowed = [q.lower() for q in (allowed_qualities or [])]

    res = parsed.resolution or "Unknown"
    qual = parsed.quality

    if allowed:
        matches_allowed = (
            res.lower() in allowed
            or qual.lower() in allowed
            or ("sd" in allowed and res in {"480p", "Unknown"})
        )
        if not matches_allowed:
            reasons.append(f"Quality '{qual}' not in profile")

    size_mb = size_bytes / (1024 * 1024) if size_bytes > 0 else 0
    if size_bytes > 0:
        if min_size_mb and size_mb < min_size_mb:
            reasons.append(f"Size {size_mb:.0f} MB below minimum {min_size_mb} MB")
        if max_size_mb and size_mb > max_size_mb:
            reasons.append(f"Size {size_mb:.0f} MB exceeds maximum {max_size_mb} MB")

    if is_suspicious_release_title(parsed.raw_title):
        reasons.append("Suspicious executable or non-media release")

    if seeders < min_seeders:
        reasons.append(f"Seeders ({seeders}) below minimum ({min_seeders})")

    score = QUALITY_RANK.get(res, 0) + SOURCE_BONUS.get(parsed.source or "", 0)
    if parsed.codec == "x265":
        score += 10
    if NON_FEATURE_EXTRA_RE.search(parsed.raw_title):
        score -= 250
    if FOREIGN_DUB_RE.search(parsed.raw_title):
        score -= 80
    cutoff_lower = cutoff.lower()
    if (
        qual.lower() == cutoff_lower
        or res.lower() == cutoff_lower
        or (cutoff_lower == "sd" and res in {"480p", "Unknown"})
    ):
        score += 220
    if size_bytes > 0 and target_size_mb:
        ratio_diff = abs(size_mb - target_size_mb) / max(target_size_mb, 1)
        score += max(0, round(60 - ratio_diff * 40))
    score += min(seeders, 100)

    return (len(reasons) == 0, score, reasons)
