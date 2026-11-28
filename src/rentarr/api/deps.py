"""FastAPI dependency helpers."""

from __future__ import annotations

from collections.abc import AsyncIterator

from fastapi import Request
from sqlalchemy.ext.asyncio import AsyncSession

from rentarr.services.scheduler import AutomationScheduler


async def get_db(request: Request) -> AsyncIterator[AsyncSession]:
    """Yield an async DB session from app.state.db."""
    async with request.app.state.db.session_factory() as session:
        yield session


def get_scheduler(request: Request) -> AutomationScheduler:
    """Return the app's AutomationScheduler instance."""
    return request.app.state.scheduler
