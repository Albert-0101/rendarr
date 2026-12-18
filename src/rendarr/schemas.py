"""Pydantic v2 request and response schemas for Rendarr API."""

from __future__ import annotations

from datetime import date, datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field


class OrmBase(BaseModel):
    model_config = ConfigDict(from_attributes=True)


# --- Profiles & Root Folders ---


class QualityProfileIn(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    cutoff: str = "1080p"
    upgrade_allowed: bool = True
    allowed_qualities: list[str] = Field(default_factory=lambda: ["1080p", "720p"])
    min_size_mb: int = 100
    max_size_mb: int = 50000
    sort_order: int | None = None


class QualityProfileOut(OrmBase, QualityProfileIn):
    id: int
    sort_order: int = 0


class QualityProfileReorderIn(BaseModel):
    profile_ids: list[int] = Field(min_length=1)


class SubtitleProfileIn(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    languages: list[str] = Field(default_factory=lambda: ["en"])
    hearing_impaired: bool = False
    forced: bool = False


class SubtitleProfileOut(OrmBase, SubtitleProfileIn):
    id: int


class RootFolderIn(BaseModel):
    path: str = Field(min_length=1, max_length=500)
    media_type: Literal["movie", "series"]
    is_default: bool = False


class RootFolderOut(OrmBase, RootFolderIn):
    id: int
    free_space_bytes: int | None = None


# --- Movies (Radarr) ---


class MovieCreate(BaseModel):
    tmdb_id: int | None = None
    imdb_id: str | None = None
    title: str = Field(min_length=1, max_length=300)
    original_title: str | None = None
    year: int | None = None
    overview: str = ""
    status: str = "released"
    runtime_minutes: int | None = None
    genres: list[str] = Field(default_factory=list)
    poster_url: str | None = None
    backdrop_url: str | None = None
    released_date: date | None = None
    monitored: bool = True
    quality_profile_id: int | None = None
    subtitle_profile_id: int | None = None
    root_folder_id: int | None = None
    search_on_add: bool | None = None


class MovieUpdate(BaseModel):
    monitored: bool | None = None
    quality_profile_id: int | None = None
    subtitle_profile_id: int | None = None
    root_folder_id: int | None = None


class SubtitleTrackOut(BaseModel):
    id: str
    language: str
    label: str
    format: str
    url: str


class MovieOut(OrmBase):
    id: int
    tmdb_id: int | None
    imdb_id: str | None
    title: str
    original_title: str | None
    year: int | None
    overview: str
    status: str
    runtime_minutes: int | None
    genres: list[str]
    poster_url: str | None
    backdrop_url: str | None
    released_date: date | None
    monitored: bool
    quality_profile_id: int | None
    subtitle_profile_id: int | None
    root_folder_id: int | None
    has_file: bool
    file_path: str | None
    file_size_bytes: int
    quality: str | None
    release_group: str | None
    subtitles_found: list[str]
    added_at: datetime
    playable: bool = False
    is_live_download: bool = False
    stream_url: str | None = None
    subtitle_tracks: list[SubtitleTrackOut] = Field(default_factory=list)


# --- Series & Episodes (Sonarr) ---


class EpisodeSeed(BaseModel):
    season_number: int = Field(ge=0)
    episode_number: int = Field(ge=0)
    title: str = "TBA"
    overview: str = ""
    air_date: date | None = None
    monitored: bool = True


class SeriesCreate(BaseModel):
    tmdb_id: int | None = None
    tvdb_id: int | None = None
    imdb_id: str | None = None
    title: str = Field(min_length=1, max_length=300)
    year: int | None = None
    overview: str = ""
    status: str = "continuing"
    network: str | None = None
    genres: list[str] = Field(default_factory=list)
    poster_url: str | None = None
    backdrop_url: str | None = None
    monitored: bool = True
    season_folder: bool = True
    quality_profile_id: int | None = None
    subtitle_profile_id: int | None = None
    root_folder_id: int | None = None
    episodes: list[EpisodeSeed] = Field(default_factory=list)
    search_on_add: bool | None = None


class SeriesUpdate(BaseModel):
    monitored: bool | None = None
    season_folder: bool | None = None
    quality_profile_id: int | None = None
    subtitle_profile_id: int | None = None
    root_folder_id: int | None = None


class EpisodeOut(OrmBase):
    id: int
    series_id: int
    season_number: int
    episode_number: int
    title: str
    overview: str
    air_date: date | None
    monitored: bool
    has_file: bool
    file_path: str | None
    file_size_bytes: int
    quality: str | None
    release_group: str | None
    subtitles_found: list[str]
    playable: bool = False
    is_live_download: bool = False
    stream_url: str | None = None
    subtitle_tracks: list[SubtitleTrackOut] = Field(default_factory=list)


class SeriesOut(OrmBase):
    id: int
    tmdb_id: int | None
    tvdb_id: int | None
    imdb_id: str | None
    title: str
    year: int | None
    overview: str
    status: str
    network: str | None
    genres: list[str]
    poster_url: str | None
    backdrop_url: str | None
    monitored: bool
    season_folder: bool
    quality_profile_id: int | None
    subtitle_profile_id: int | None
    root_folder_id: int | None
    added_at: datetime
    episode_count: int = 0
    episode_file_count: int = 0
    playable_count: int = 0
    live_download_count: int = 0


class SeriesDetailOut(SeriesOut):
    episodes: list[EpisodeOut] = Field(default_factory=list)


# --- Indexers (Prowlarr) ---


class IndexerIn(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    protocol: Literal[
        "torznab",
        "newznab",
        "yts",
        "eztv",
        "apibay",
        "1337x",
        "nyaa",
        "animetosho",
        "subsplease",
        "solidtorrents",
        "bitsearch",
        "knaben",
        "torrentscsv",
        "archive",
    ] = "torznab"
    base_url: str = Field(min_length=1, max_length=500)
    api_key: str = ""
    categories: list[int] = Field(default_factory=lambda: [2000, 5000])
    priority: int = 25
    enabled: bool = True
    enable_rss: bool = True
    enable_search: bool = True
    min_seeders: int = 1


class IndexerOut(OrmBase, IndexerIn):
    id: int
    last_sync_at: datetime | None = None
    last_error: str | None = None


class ReleaseResult(BaseModel):
    indexer_id: int
    indexer_name: str
    protocol: str
    title: str
    guid: str
    download_url: str
    info_url: str | None = None
    info_hash: str | None = None
    size_bytes: int = 0
    seeders: int = 0
    peers: int = 0
    publish_date: str | None = None
    quality: str = "Unknown"
    resolution: str | None = None
    source: str | None = None
    codec: str | None = None
    release_group: str | None = None
    score: int = 0
    accepted: bool = True
    rejection_reasons: list[str] = Field(default_factory=list)


class GrabReleaseIn(BaseModel):
    indexer_id: int | None = None
    title: str
    download_url: str
    media_type: Literal["movie", "episode"]
    movie_id: int | None = None
    episode_id: int | None = None
    info_hash: str | None = None
    size_bytes: int = 0


# --- Download Clients & Queue ---


class DownloadClientIn(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    client_type: Literal[
        "qbittorrent",
        "transmission",
        "builtin",
        "deluge",
        "aria2",
        "rtorrent",
        "sabnzbd",
        "nzbget",
    ]
    host: str = "localhost"
    port: int = Field(ge=1, le=65535, default=8080)
    use_ssl: bool = False
    username: str = ""
    password: str = ""
    url_base: str = ""
    category_movies: str = "rendarr-movies"
    category_tv: str = "rendarr-tv"
    enabled: bool = True
    priority: int = 1


class DownloadClientOut(OrmBase):
    id: int
    name: str
    client_type: str
    host: str
    port: int
    use_ssl: bool
    username: str
    url_base: str
    category_movies: str
    category_tv: str
    enabled: bool
    priority: int


class DownloadQueueOut(OrmBase):
    id: int
    download_client_id: int | None
    external_id: str
    title: str
    media_type: str
    movie_id: int | None
    episode_id: int | None
    indexer_id: int | None
    info_hash: str | None
    status: str
    progress: float
    size_bytes: int
    eta_seconds: int | None
    download_speed: int
    save_path: str | None
    error_message: str | None
    created_at: datetime
    updated_at: datetime


# --- Media Requests (Overseerr) ---


class EpisodeTarget(BaseModel):
    season_number: int = Field(ge=0)
    episode_number: int = Field(ge=0)


class MediaRequestCreate(BaseModel):
    media_type: Literal["movie", "series"]
    tmdb_id: int | None = None
    imdb_id: str | None = None
    title: str = Field(min_length=1, max_length=300)
    year: int | None = None
    overview: str = ""
    poster_url: str | None = None
    requested_by: str = "admin"
    seasons: list[int] | None = None
    episodes: list[EpisodeTarget] | None = None
    notes: str = ""


class MediaRequestAction(BaseModel):
    action: Literal["approve", "decline"]
    notes: str | None = None


class MediaRequestOut(OrmBase):
    id: int
    media_type: str
    tmdb_id: int | None
    imdb_id: str | None = None
    title: str
    year: int | None
    overview: str
    poster_url: str | None
    requested_by: str
    status: str
    seasons: list[int] | None
    episodes: list[EpisodeTarget] | None = None
    movie_id: int | None
    series_id: int | None
    notes: str
    created_at: datetime
    updated_at: datetime


# --- Subtitles (Bazarr) ---


class SubtitleSearchResult(BaseModel):
    provider: str
    file_id: str
    language: str
    release_name: str
    download_count: int = 0
    hearing_impaired: bool = False
    forced: bool = False
    score: float = 0.0
    sync_score: float = 0.0
    sync_matched: bool = False
    download_url: str | None = None
    referer: str | None = None


class SubtitleDownloadIn(BaseModel):
    media_type: Literal["movie", "episode"]
    media_id: int
    language: str = "en"
    file_id: str | None = None


class SubtitleSyncIn(BaseModel):
    offset_ms: int = Field(ge=-600_000, le=600_000)


class SubtitleAutoIn(BaseModel):
    language: str | None = None


# --- Settings & System ---


class SettingsUpdate(BaseModel):
    tmdb_api_key: str | None = None
    opensubtitles_api_key: str | None = None
    subdl_api_key: str | None = None
    auto_approve_requests: bool | None = None
    auto_search_on_add: bool | None = None
    movie_naming_format: str | None = None
    series_naming_format: str | None = None
    subtitle_providers: list[str] | None = None
    metadata_language: str | None = None
    metadata_region: str | None = None
    include_adult: bool | None = None
    enable_scheduler: bool | None = None
    rss_sync_minutes: int | None = Field(default=None, ge=1, le=1440)
    download_sync_seconds: int | None = Field(default=None, ge=10, le=3600)
    subtitle_sync_minutes: int | None = Field(default=None, ge=5, le=1440)
    library_scan_minutes: int | None = Field(default=None, ge=5, le=1440)
    file_import_mode: Literal["hardlink", "copy", "move"] | None = None
    minimum_seeders: int | None = Field(default=None, ge=0, le=10000)
    remove_completed_downloads: bool | None = None
    seed_ratio_limit: float | None = Field(default=None, ge=0.0, le=100.0)
    seed_time_limit_minutes: int | None = Field(default=None, ge=0, le=43200)
    preferred_size_mb: int | None = Field(default=None, ge=0, le=1_000_000)
    max_storage_gb: float | None = Field(default=None, ge=0.0, le=100_000.0)
    confirm_large_downloads: bool | None = None
    auto_add_on_scan: bool | None = None
    log_level: Literal["debug", "info", "warning", "error"] | None = None
    history_retention_days: int | None = Field(default=None, ge=0, le=3650)
    default_request_user: str | None = Field(default=None, min_length=1, max_length=100)


class ResetApplicationIn(BaseModel):
    confirmation: Literal["RESET"]


class DeleteMediaFilesIn(BaseModel):
    confirmation: Literal["DELETE MEDIA"]


class HistoryEventOut(OrmBase):
    id: int
    event_type: str
    media_type: str
    title: str
    source_title: str | None
    details: dict[str, Any]
    created_at: datetime


class OnboardingCompleteIn(BaseModel):
    movie_directory: str | None = None
    series_directory: str | None = None
    indexer: IndexerIn | None = None
    add_default_indexers: bool = False
    download_client: DownloadClientIn | None = None
    subtitle_providers: list[str] = Field(
        default_factory=lambda: ["opensubtitles", "subdl", "podnapisi"]
    )
    install_ffmpeg: bool = False


# --- Transcoding (Tdarr-style) ---


class TranscodeConfigOut(BaseModel):
    enabled: bool = False
    preset: str = "hevc_mkv"
    hw_accel: Literal["auto", "cpu", "nvenc", "qsv", "amf"] = "auto"
    crf: int = Field(default=22, ge=0, le=51)
    replace_original: bool = True
    skip_if_already_target: bool = True
    min_file_size_mb: int = Field(default=100, ge=0, le=500_000)
    auto_queue_on_scan: bool = False
    max_workers: int = Field(default=1, ge=1, le=4)
    ffmpeg_path: str = ""


class TranscodeConfigIn(BaseModel):
    enabled: bool | None = None
    preset: str | None = None
    hw_accel: Literal["auto", "cpu", "nvenc", "qsv", "amf"] | None = None
    crf: int | None = Field(default=None, ge=0, le=51)
    replace_original: bool | None = None
    skip_if_already_target: bool | None = None
    min_file_size_mb: int | None = Field(default=None, ge=0, le=500_000)
    auto_queue_on_scan: bool | None = None
    max_workers: int | None = Field(default=None, ge=1, le=4)
    ffmpeg_path: str | None = None


class TranscodeJobCreateIn(BaseModel):
    media_type: Literal["movie", "episode"]
    media_id: int
    preset: str | None = None


class TranscodeScanIn(BaseModel):
    queue_missing: bool = False
    preset: str | None = None


class TranscodeJobOut(OrmBase):
    id: int
    media_type: str
    movie_id: int | None
    episode_id: int | None
    title: str
    source_path: str
    output_path: str | None
    status: str
    preset: str
    source_codec: str | None
    target_codec: str
    source_container: str | None
    target_container: str
    source_size_bytes: int
    output_size_bytes: int
    progress: float
    fps: float
    eta_seconds: int | None
    message: str
    created_at: datetime
    started_at: datetime | None
    completed_at: datetime | None
