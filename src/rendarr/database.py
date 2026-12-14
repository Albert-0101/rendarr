"""Async SQLAlchemy engine, session factory, and default seed data."""

from __future__ import annotations

from collections.abc import AsyncIterator
from pathlib import Path

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.orm import DeclarativeBase


class Base(DeclarativeBase):
    """Declarative base for all Rendarr ORM models."""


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
        from rendarr import models  # noqa: F401

        async with self.engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
            cols = (await conn.execute(text("PRAGMA table_info(media_requests)"))).fetchall()
            col_names = {row[1] for row in cols}
            if "imdb_id" not in col_names:
                await conn.execute(text("ALTER TABLE media_requests ADD COLUMN imdb_id VARCHAR(24)"))
            if "episodes" not in col_names:
                await conn.execute(text("ALTER TABLE media_requests ADD COLUMN episodes JSON"))
            qp_cols = (await conn.execute(text("PRAGMA table_info(quality_profiles)"))).fetchall()
            qp_col_names = {row[1] for row in qp_cols}
            if "sort_order" not in qp_col_names:
                await conn.execute(
                    text("ALTER TABLE quality_profiles ADD COLUMN sort_order INTEGER NOT NULL DEFAULT 0")
                )
            await conn.execute(
                text(
                    "UPDATE indexers SET base_url = 'https://yts.bz/api/v2', last_error = NULL "
                    "WHERE protocol = 'yts' AND base_url LIKE 'https://yts.mx/%'"
                )
            )
            await conn.execute(
                text(
                    "UPDATE indexers SET base_url = 'https://eztvx.to/api', last_error = NULL "
                    "WHERE protocol = 'eztv' AND base_url LIKE 'https://eztv.re/%'"
                )
            )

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
    from rendarr.models import QualityProfile, RootFolder, SubtitleProfile

    existing_qp = (await session.execute(select(QualityProfile.id).limit(1))).first()
    if not existing_qp:
        session.add_all(
            [
                QualityProfile(
                    name="HD-720p (~1 GB)",
                    cutoff="720p",
                    upgrade_allowed=True,
                    allowed_qualities=["720p", "WEBDL-720p", "Bluray-720p", "1080p", "480p"],
                    min_size_mb=150,
                    max_size_mb=2000,
                    sort_order=0,
                ),
                QualityProfile(
                    name="HD-1080p",
                    cutoff="1080p",
                    upgrade_allowed=True,
                    allowed_qualities=["1080p", "720p", "WEBDL-1080p", "Bluray-1080p"],
                    min_size_mb=200,
                    max_size_mb=25000,
                    sort_order=1,
                ),
                QualityProfile(
                    name="Ultra-HD (4K)",
                    cutoff="2160p",
                    upgrade_allowed=True,
                    allowed_qualities=["2160p", "1080p"],
                    min_size_mb=1000,
                    max_size_mb=85000,
                    sort_order=2,
                ),
                QualityProfile(
                    name="Any",
                    cutoff="720p",
                    upgrade_allowed=True,
                    allowed_qualities=["2160p", "1080p", "720p", "480p", "SD"],
                    min_size_mb=50,
                    max_size_mb=100000,
                    sort_order=3,
                ),
            ]
        )
    else:
        has_720p = (
            await session.execute(select(QualityProfile.id).where(QualityProfile.name == "HD-720p (~1 GB)"))
        ).scalar_one_or_none()
        if not has_720p:
            first_qp = (
                await session.execute(select(QualityProfile).order_by(QualityProfile.id.asc()).limit(1))
            ).scalar_one_or_none()
            if first_qp and first_qp.name == "HD-1080p":
                session.add(
                    QualityProfile(
                        name="HD-1080p",
                        cutoff=first_qp.cutoff,
                        upgrade_allowed=first_qp.upgrade_allowed,
                        allowed_qualities=list(first_qp.allowed_qualities or []),
                        min_size_mb=first_qp.min_size_mb,
                        max_size_mb=first_qp.max_size_mb,
                    )
                )
                first_qp.name = "HD-720p (~1 GB)"
                first_qp.cutoff = "720p"
                first_qp.allowed_qualities = ["720p", "WEBDL-720p", "Bluray-720p", "1080p", "480p"]
                first_qp.min_size_mb = 150
                first_qp.max_size_mb = 2000
                await session.flush()

        all_qps = list(
            (await session.execute(select(QualityProfile).order_by(QualityProfile.id.asc()))).scalars().all()
        )
        if len(all_qps) > 1 and all(q.sort_order == 0 for q in all_qps):
            ordered = sorted(all_qps, key=lambda q: (0 if q.name == "HD-720p (~1 GB)" else 1, q.id))
            for idx, q in enumerate(ordered):
                q.sort_order = idx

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
    else:
        all_rfs = list((await session.execute(select(RootFolder))).scalars().all())
        known_paths = {rf.path for rf in all_rfs}
        for rf in all_rfs:
            if Path(rf.path).exists():
                continue
            sub = "movies" if rf.media_type == "movie" else "tv"
            local_dir = (data_dir / "media" / sub).resolve()
            if local_dir.exists() and str(local_dir) not in known_paths:
                rf.path = str(local_dir)
                known_paths.add(rf.path)

    if commit:
        await session.commit()
    else:
        await session.flush()
