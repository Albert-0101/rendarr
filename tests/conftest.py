"""Pytest fixtures providing isolated temp data dirs, DBs, and FastAPI test clients."""

from __future__ import annotations

from collections.abc import AsyncIterator
from pathlib import Path

import httpx
import pytest

from rentarr.app import create_app
from rentarr.config import settings


@pytest.fixture()
async def app_client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[tuple]:
    data_dir = tmp_path / "data"
    data_dir.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(settings, "data_dir", data_dir)
    monkeypatch.setattr(settings, "enable_scheduler", False)
    monkeypatch.setattr(settings, "tmdb_api_key", "")
    monkeypatch.setattr(settings, "opensubtitles_api_key", "")

    db_url = f"sqlite+aiosqlite:///{(tmp_path / 'test.db').as_posix()}"
    app = create_app(database_url=db_url, enable_scheduler=False)

    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            yield app, client, tmp_path
