"""CLI entrypoint for launching Rendarr."""

from __future__ import annotations

import argparse
import os
import sys

import uvicorn

from rendarr.config import settings


def _ensure_stdio() -> None:
    """Provide fallback streams when launched without a console (e.g. pythonw.exe)."""
    if sys.stdout is None:
        sys.stdout = open(os.devnull, "w", encoding="utf-8")
    if sys.stderr is None:
        sys.stderr = open(os.devnull, "w", encoding="utf-8")


def main() -> None:
    _ensure_stdio()
    parser = argparse.ArgumentParser(prog="rendarr", description="Run the Rendarr unified media stack.")
    parser.add_argument("--host", default=settings.host, help=f"Bind host (default: {settings.host})")
    parser.add_argument(
        "--port", type=int, default=settings.port, help=f"Bind port (default: {settings.port})"
    )
    parser.add_argument("--reload", action="store_true", help="Enable auto-reload for development")
    args = parser.parse_args()

    uvicorn.run(
        "rendarr.app:create_app",
        factory=True,
        host=args.host,
        port=args.port,
        reload=args.reload,
    )


if __name__ == "__main__":
    main()
