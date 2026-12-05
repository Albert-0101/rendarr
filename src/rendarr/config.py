"""Configuration management for Rendarr."""

from pathlib import Path

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

DEFAULT_OPENSUBTITLES_API_KEY = "gArgTMq9FoA305SSoHStzV6zeCLUz9tr"


class Settings(BaseSettings):
    """Runtime settings loaded from environment variables or .env file."""

    model_config = SettingsConfigDict(
        env_prefix="RENDARR_",
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_name: str = "Rendarr"
    host: str = "0.0.0.0"
    port: int = 7979
    data_dir: Path = Field(default=Path("./data"))
    database_url: str | None = None

    tmdb_api_key: str = ""
    opensubtitles_api_key: str = DEFAULT_OPENSUBTITLES_API_KEY
    subdl_api_key: str = ""

    @field_validator("opensubtitles_api_key", mode="before")
    @classmethod
    def _default_opensubtitles_key(cls, value: object) -> str:
        if value is None or (isinstance(value, str) and not value.strip()):
            return DEFAULT_OPENSUBTITLES_API_KEY
        return str(value)
    auto_approve_requests: bool = True

    rss_sync_minutes: int = 15
    download_sync_seconds: int = 30
    subtitle_sync_minutes: int = 30
    library_scan_minutes: int = 60
    enable_scheduler: bool = True

    def resolved_database_url(self) -> str:
        """Return the async SQLite URL inside data_dir unless overridden."""
        if self.database_url:
            return self.database_url
        self.data_dir.mkdir(parents=True, exist_ok=True)
        db_path = (self.data_dir / "rendarr.db").resolve()
        return f"sqlite+aiosqlite:///{db_path.as_posix()}"


settings = Settings()
