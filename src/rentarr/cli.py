"""CLI entrypoint for launching Rentarr."""

from __future__ import annotations

import argparse

import uvicorn

from rentarr.config import settings


def main() -> None:
    parser = argparse.ArgumentParser(prog="rentarr", description="Run the Rentarr unified *arr media stack.")
    parser.add_argument("--host", default=settings.host, help=f"Bind host (default: {settings.host})")
    parser.add_argument(
        "--port", type=int, default=settings.port, help=f"Bind port (default: {settings.port})"
    )
    parser.add_argument("--reload", action="store_true", help="Enable auto-reload for development")
    args = parser.parse_args()

    uvicorn.run(
        "rentarr.app:create_app",
        factory=True,
        host=args.host,
        port=args.port,
        reload=args.reload,
    )


if __name__ == "__main__":
    main()
