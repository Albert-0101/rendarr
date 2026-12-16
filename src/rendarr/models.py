"""SQLAlchemy ORM models for the unified *arr stack."""

from __future__ import annotations

from datetime import date, datetime, timezone
from typing import Any

from sqlalchemy import (
    JSON,
    Boolean,
    Date,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from rendarr.database import Base


def utcnow() -> datetime:
    """Return timezone-aware UTC timestamp."""
    return datetime.now(timezone.utc)


class AppSetting(Base):
    """Persistent application settings stored in SQLite."""

    __tablename__ = "app_settings"

    key: Mapped[str] = mapped_column(String(120), primary_key=True)
    value: Mapped[str] = mapped_column(Text, default="")
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class QualityProfile(Base):
    """Quality rules shared across Movies and TV Series."""

    __tablename__ = "quality_profiles"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(100), unique=True, nullable=False)
    cutoff: Mapped[str] = mapped_column(String(40), default="1080p")
    upgrade_allowed: Mapped[bool] = mapped_column(Boolean, default=True)
    allowed_qualities: Mapped[list[str]] = mapped_column(JSON, default=list)
    min_size_mb: Mapped[int] = mapped_column(Integer, default=100)
    max_size_mb: Mapped[int] = mapped_column(Integer, default=50000)
    sort_order: Mapped[int] = mapped_column(Integer, default=0)


class SubtitleProfile(Base):
    """Subtitle language preferences (Bazarr-style)."""

    __tablename__ = "subtitle_profiles"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(100), unique=True, nullable=False)
    languages: Mapped[list[str]] = mapped_column(JSON, default=lambda: ["en"])
    hearing_impaired: Mapped[bool] = mapped_column(Boolean, default=False)
    forced: Mapped[bool] = mapped_column(Boolean, default=False)


class RootFolder(Base):
    """Managed root directories for Movies and TV libraries."""

    __tablename__ = "root_folders"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    path: Mapped[str] = mapped_column(String(500), unique=True, nullable=False)
    media_type: Mapped[str] = mapped_column(String(20), nullable=False)  # movie | series
    is_default: Mapped[bool] = mapped_column(Boolean, default=False)


class Movie(Base):
    """Managed movie entry (Radarr-style)."""

    __tablename__ = "movies"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    tmdb_id: Mapped[int | None] = mapped_column(Integer, unique=True, nullable=True, index=True)
    imdb_id: Mapped[str | None] = mapped_column(String(24), nullable=True, index=True)
    title: Mapped[str] = mapped_column(String(300), nullable=False, index=True)
    original_title: Mapped[str | None] = mapped_column(String(300), nullable=True)
    year: Mapped[int | None] = mapped_column(Integer, nullable=True)
    overview: Mapped[str] = mapped_column(Text, default="")
    status: Mapped[str] = mapped_column(String(40), default="released")
    runtime_minutes: Mapped[int | None] = mapped_column(Integer, nullable=True)
    genres: Mapped[list[str]] = mapped_column(JSON, default=list)
    poster_url: Mapped[str | None] = mapped_column(String(500), nullable=True)
    backdrop_url: Mapped[str | None] = mapped_column(String(500), nullable=True)
    released_date: Mapped[date | None] = mapped_column(Date, nullable=True)

    monitored: Mapped[bool] = mapped_column(Boolean, default=True)
    quality_profile_id: Mapped[int | None] = mapped_column(ForeignKey("quality_profiles.id"), nullable=True)
    subtitle_profile_id: Mapped[int | None] = mapped_column(ForeignKey("subtitle_profiles.id"), nullable=True)
    root_folder_id: Mapped[int | None] = mapped_column(ForeignKey("root_folders.id"), nullable=True)

    has_file: Mapped[bool] = mapped_column(Boolean, default=False)
    file_path: Mapped[str | None] = mapped_column(String(800), nullable=True)
    file_size_bytes: Mapped[int] = mapped_column(Integer, default=0)
    quality: Mapped[str | None] = mapped_column(String(60), nullable=True)
    release_group: Mapped[str | None] = mapped_column(String(80), nullable=True)
    subtitles_found: Mapped[list[str]] = mapped_column(JSON, default=list)

    added_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    quality_profile: Mapped[QualityProfile | None] = relationship()
    subtitle_profile: Mapped[SubtitleProfile | None] = relationship()
    root_folder: Mapped[RootFolder | None] = relationship()


class Series(Base):
    """Managed TV series entry (Sonarr-style)."""

    __tablename__ = "series"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    tmdb_id: Mapped[int | None] = mapped_column(Integer, unique=True, nullable=True, index=True)
    tvdb_id: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True)
    imdb_id: Mapped[str | None] = mapped_column(String(24), nullable=True)
    title: Mapped[str] = mapped_column(String(300), nullable=False, index=True)
    year: Mapped[int | None] = mapped_column(Integer, nullable=True)
    overview: Mapped[str] = mapped_column(Text, default="")
    status: Mapped[str] = mapped_column(String(40), default="continuing")
    network: Mapped[str | None] = mapped_column(String(120), nullable=True)
    genres: Mapped[list[str]] = mapped_column(JSON, default=list)
    poster_url: Mapped[str | None] = mapped_column(String(500), nullable=True)
    backdrop_url: Mapped[str | None] = mapped_column(String(500), nullable=True)

    monitored: Mapped[bool] = mapped_column(Boolean, default=True)
    season_folder: Mapped[bool] = mapped_column(Boolean, default=True)
    quality_profile_id: Mapped[int | None] = mapped_column(ForeignKey("quality_profiles.id"), nullable=True)
    subtitle_profile_id: Mapped[int | None] = mapped_column(ForeignKey("subtitle_profiles.id"), nullable=True)
    root_folder_id: Mapped[int | None] = mapped_column(ForeignKey("root_folders.id"), nullable=True)

    added_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    episodes: Mapped[list[Episode]] = relationship(
        back_populates="series",
        cascade="all, delete-orphan",
        order_by="(Episode.season_number, Episode.episode_number)",
    )
    quality_profile: Mapped[QualityProfile | None] = relationship()
    subtitle_profile: Mapped[SubtitleProfile | None] = relationship()
    root_folder: Mapped[RootFolder | None] = relationship()


class Episode(Base):
    """Individual TV episode belonging to a Series."""

    __tablename__ = "episodes"
    __table_args__ = (
        UniqueConstraint("series_id", "season_number", "episode_number", name="uq_series_season_episode"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    series_id: Mapped[int] = mapped_column(
        ForeignKey("series.id", ondelete="CASCADE"), nullable=False, index=True
    )
    season_number: Mapped[int] = mapped_column(Integer, nullable=False)
    episode_number: Mapped[int] = mapped_column(Integer, nullable=False)
    title: Mapped[str] = mapped_column(String(300), default="TBA")
    overview: Mapped[str] = mapped_column(Text, default="")
    air_date: Mapped[date | None] = mapped_column(Date, nullable=True, index=True)
    monitored: Mapped[bool] = mapped_column(Boolean, default=True)

    has_file: Mapped[bool] = mapped_column(Boolean, default=False)
    file_path: Mapped[str | None] = mapped_column(String(800), nullable=True)
    file_size_bytes: Mapped[int] = mapped_column(Integer, default=0)
    quality: Mapped[str | None] = mapped_column(String(60), nullable=True)
    release_group: Mapped[str | None] = mapped_column(String(80), nullable=True)
    subtitles_found: Mapped[list[str]] = mapped_column(JSON, default=list)

    series: Mapped[Series] = relationship(back_populates="episodes")


class Indexer(Base):
    """Unified Torznab/Newznab indexer definition (Prowlarr-style)."""

    __tablename__ = "indexers"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(120), unique=True, nullable=False)
    protocol: Mapped[str] = mapped_column(String(20), default="torznab")  # torznab | newznab
    base_url: Mapped[str] = mapped_column(String(500), nullable=False)
    api_key: Mapped[str] = mapped_column(String(255), default="")
    categories: Mapped[list[int]] = mapped_column(JSON, default=lambda: [2000, 5000])
    priority: Mapped[int] = mapped_column(Integer, default=25)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    enable_rss: Mapped[bool] = mapped_column(Boolean, default=True)
    enable_search: Mapped[bool] = mapped_column(Boolean, default=True)
    min_seeders: Mapped[int] = mapped_column(Integer, default=1)
    last_sync_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)


class DownloadClient(Base):
    """Torrent download client configuration (qBittorrent / Transmission)."""

    __tablename__ = "download_clients"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(120), unique=True, nullable=False)
    client_type: Mapped[str] = mapped_column(String(30), nullable=False)  # qbittorrent | transmission
    host: Mapped[str] = mapped_column(String(255), default="localhost")
    port: Mapped[int] = mapped_column(Integer, default=8080)
    use_ssl: Mapped[bool] = mapped_column(Boolean, default=False)
    username: Mapped[str] = mapped_column(String(120), default="")
    password: Mapped[str] = mapped_column(String(255), default="")
    url_base: Mapped[str] = mapped_column(String(120), default="")
    category_movies: Mapped[str] = mapped_column(String(80), default="rendarr-movies")
    category_tv: Mapped[str] = mapped_column(String(80), default="rendarr-tv")
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    priority: Mapped[int] = mapped_column(Integer, default=1)


class DownloadQueueItem(Base):
    """Tracked download item synced from download clients."""

    __tablename__ = "download_queue"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    download_client_id: Mapped[int | None] = mapped_column(ForeignKey("download_clients.id"), nullable=True)
    external_id: Mapped[str] = mapped_column(String(200), nullable=False, index=True)
    title: Mapped[str] = mapped_column(String(400), nullable=False)
    media_type: Mapped[str] = mapped_column(String(20), nullable=False)  # movie | episode
    movie_id: Mapped[int | None] = mapped_column(ForeignKey("movies.id", ondelete="SET NULL"), nullable=True)
    episode_id: Mapped[int | None] = mapped_column(
        ForeignKey("episodes.id", ondelete="SET NULL"), nullable=True
    )
    indexer_id: Mapped[int | None] = mapped_column(
        ForeignKey("indexers.id", ondelete="SET NULL"), nullable=True
    )
    info_hash: Mapped[str | None] = mapped_column(String(120), nullable=True)

    status: Mapped[str] = mapped_column(String(30), default="queued")
    progress: Mapped[float] = mapped_column(Float, default=0.0)
    size_bytes: Mapped[int] = mapped_column(Integer, default=0)
    eta_seconds: Mapped[int | None] = mapped_column(Integer, nullable=True)
    download_speed: Mapped[int] = mapped_column(Integer, default=0)
    save_path: Mapped[str | None] = mapped_column(String(800), nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class MediaRequest(Base):
    """User media request workflow (Overseerr/Jellyseerr-style)."""

    __tablename__ = "media_requests"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    media_type: Mapped[str] = mapped_column(String(20), nullable=False)  # movie | series
    tmdb_id: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True)
    imdb_id: Mapped[str | None] = mapped_column(String(24), nullable=True, index=True)
    title: Mapped[str] = mapped_column(String(300), nullable=False)
    year: Mapped[int | None] = mapped_column(Integer, nullable=True)
    overview: Mapped[str] = mapped_column(Text, default="")
    poster_url: Mapped[str | None] = mapped_column(String(500), nullable=True)
    requested_by: Mapped[str] = mapped_column(String(100), default="admin")
    status: Mapped[str] = mapped_column(String(30), default="pending", index=True)
    seasons: Mapped[list[int] | None] = mapped_column(JSON, nullable=True)
    episodes: Mapped[list[dict[str, int]] | None] = mapped_column(JSON, nullable=True)
    movie_id: Mapped[int | None] = mapped_column(ForeignKey("movies.id", ondelete="SET NULL"), nullable=True)
    series_id: Mapped[int | None] = mapped_column(ForeignKey("series.id", ondelete="SET NULL"), nullable=True)
    notes: Mapped[str] = mapped_column(Text, default="")

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class HistoryEvent(Base):
    """Unified activity log across library, indexers, downloads, subtitles, and requests."""

    __tablename__ = "history_events"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    event_type: Mapped[str] = mapped_column(String(50), nullable=False, index=True)
    media_type: Mapped[str] = mapped_column(String(30), default="system")
    title: Mapped[str] = mapped_column(String(300), nullable=False)
    source_title: Mapped[str | None] = mapped_column(String(400), nullable=True)
    details: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)


class TranscodeJob(Base):
    """Tdarr-style media transcode job tracked in SQLite."""

    __tablename__ = "transcode_jobs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    media_type: Mapped[str] = mapped_column(String(20), nullable=False)  # movie | episode
    movie_id: Mapped[int | None] = mapped_column(ForeignKey("movies.id", ondelete="SET NULL"), nullable=True)
    episode_id: Mapped[int | None] = mapped_column(
        ForeignKey("episodes.id", ondelete="SET NULL"), nullable=True
    )
    title: Mapped[str] = mapped_column(String(300), nullable=False)
    source_path: Mapped[str] = mapped_column(String(800), nullable=False)
    output_path: Mapped[str | None] = mapped_column(String(800), nullable=True)
    status: Mapped[str] = mapped_column(String(30), default="queued", index=True)
    preset: Mapped[str] = mapped_column(String(60), default="hevc_mkv")
    source_codec: Mapped[str | None] = mapped_column(String(40), nullable=True)
    target_codec: Mapped[str] = mapped_column(String(40), default="hevc")
    source_container: Mapped[str | None] = mapped_column(String(20), nullable=True)
    target_container: Mapped[str] = mapped_column(String(20), default="mkv")
    source_size_bytes: Mapped[int] = mapped_column(Integer, default=0)
    output_size_bytes: Mapped[int] = mapped_column(Integer, default=0)
    progress: Mapped[float] = mapped_column(Float, default=0.0)
    fps: Mapped[float] = mapped_column(Float, default=0.0)
    eta_seconds: Mapped[int | None] = mapped_column(Integer, nullable=True)
    message: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
