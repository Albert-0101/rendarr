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


def build_parser() -> argparse.ArgumentParser:
    """Build the CLI argument parser for Rendarr."""
    parser = argparse.ArgumentParser(
        prog="rendarr",
        description="Run the Rendarr unified media stack.",
        add_help=False,
    )
    parser.add_argument(
        "-h",
        "--h",
        "--help",
        action="help",
        default=argparse.SUPPRESS,
        help="show this help message and exit",
    )
    parser.add_argument("--host", default=settings.host, help=f"Bind host (default: {settings.host})")
    parser.add_argument(
        "--port", type=int, default=settings.port, help=f"Bind port (default: {settings.port})"
    )
    parser.add_argument("--reload", action="store_true", help="Enable auto-reload for development")
    return parser


def main(argv: list[str] | None = None) -> None:
    _ensure_stdio()
    parser = build_parser()
    args = parser.parse_args(argv)

    uvicorn.run(
        "rendarr.app:create_app",
        factory=True,
        host=args.host,
        port=args.port,
        reload=args.reload,
    )


if __name__ == "__main__":
    main()
