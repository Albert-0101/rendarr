"""Top-level API router mounting all Rentarr endpoints under /api."""

from fastapi import APIRouter

from rentarr.api import downloads, indexers, library, requests, subtitles, system

api_router = APIRouter(prefix="/api")
api_router.include_router(library.router)
api_router.include_router(indexers.router)
api_router.include_router(downloads.router)
api_router.include_router(subtitles.router)
api_router.include_router(requests.router)
api_router.include_router(system.router)
