"""Top-level API router mounting all Rendarr endpoints under /api."""

from fastapi import APIRouter

from rendarr.api import downloads, indexers, library, requests, subtitles, system, transcode

api_router = APIRouter(prefix="/api")
api_router.include_router(library.router)
api_router.include_router(indexers.router)
api_router.include_router(downloads.router)
api_router.include_router(subtitles.router)
api_router.include_router(requests.router)
api_router.include_router(transcode.router)
api_router.include_router(system.router)
