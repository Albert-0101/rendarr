"""Async SQLAlchemy engine, session factory, and default seed data."""

from __future__ import annotations

from collections.abc import AsyncIterator
from pathlib import Path

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.orm import DeclarativeBase


class Base(DeclarativeBase):
    """Declarative base for all Rentarr ORM models."""


class DatabaseManager:
    """Manages the async SQLAlchemy engine and session lifecycle."""

    def __init__(self, database_url: str) -> None:
        self.database_url = database_url
        self.engine: AsyncEngine = create_async_engine(database_url, echo=False, future=True)
        self.session_factory: async_sessionmaker[AsyncSession] = async_sessionmaker(
            self.engine,
            expire_on_commit=False,
            class_=AsyncSession,
        )

    async def init_db(self, data_dir: Path) -> None:
        """Create tables and seed default profiles/settings if missing."""
        from rentarr import models  # noqa: F401

        async with self.engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
            cols = (await conn.execute(text("PRAGMA table_info(media_requests)"))).fetchall()
            col_names = {row[1] for row in cols}
            if "imdb_id" not in col_names:
                await conn.execute(text("ALTER TABLE media_requests ADD COLUMN imdb_id VARCHAR(24)"))

        async with self.session_factory() as session:
            await _seed_defaults(session, data_dir)

    async def dispose(self) -> None:
        """Close pooled connections cleanly."""
        await self.engine.dispose()

    async def get_session(self) -> AsyncIterator[AsyncSession]:
        """Yield an async session."""
        async with self.session_factory() as session:
            yield session


async def _seed_defaults(
    session: AsyncSession, data_dir: Path, *, commit: bool = True
) -> None:
    """Populate initial quality profiles, subtitle profiles, and root folders."""
    from rentarr.models import QualityProfile, RootFolder, SubtitleProfile

    existing_qp = (await session.execute(select(QualityProfile.id).limit(1))).first()
    if not existing_qp:
        session.add_all(
            [
                QualityProfile(
                    name="HD-1080p",
                    cutoff="1080p",
                    upgrade_allowed=True,
                    allowed_qualities=["1080p", "720p", "WEBDL-1080p", "Bluray-1080p"],
                    min_size_mb=200,
                    max_size_mb=25000,
                ),
                QualityProfile(
                    name="Ultra-HD (4K)",
                    cutoff="2160p",
                    upgrade_allowed=True,
                    allowed_qualities=["2160p", "1080p"],
                    min_size_mb=1000,
                    max_size_mb=85000,
                ),
                QualityProfile(
                    name="Any",
                    cutoff="1080p",
                    upgrade_allowed=True,
                    allowed_qualities=["2160p", "1080p", "720p", "480p", "SD"],
                    min_size_mb=50,
                    max_size_mb=100000,
                ),
            ]
        )

    existing_sp = (await session.execute(select(SubtitleProfile.id).limit(1))).first()
    if not existing_sp:
        session.add_all(
            [
                SubtitleProfile(
                    name="English",
                    languages=["en"],
                    hearing_impaired=False,
                    forced=False,
                ),
                SubtitleProfile(
                    name="English + Spanish",
                    languages=["en", "es"],
                    hearing_impaired=False,
                    forced=False,
                ),
            ]
        )

    existing_rf = (await session.execute(select(RootFolder.id).limit(1))).first()
    if not existing_rf:
        movies_dir = (data_dir / "media" / "movies").resolve()
        tv_dir = (data_dir / "media" / "tv").resolve()
        movies_dir.mkdir(parents=True, exist_ok=True)
        tv_dir.mkdir(parents=True, exist_ok=True)
        session.add_all(
            [
                RootFolder(path=str(movies_dir), media_type="movie", is_default=True),
                RootFolder(path=str(tv_dir), media_type="series", is_default=True),
            ]
        )

    if commit:
        await session.commit()
    else:
        await session.flush()
