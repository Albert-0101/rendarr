"""CLI entrypoint for launching Rendarr."""

from __future__ import annotations

import argparse
import os
import socket
import sys

import uvicorn

from rendarr.config import settings
from rendarr.services.qr import get_lan_ipv4_addresses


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


def _is_port_in_use(host: str, port: int) -> bool:
    """Return True if a local server is already listening on this port."""
    probes = ["127.0.0.1"]
    if host not in ("0.0.0.0", "::", "", "127.0.0.1", "localhost"):
        probes.insert(0, host)
    for target in probes:
        try:
            with socket.create_connection((target, port), timeout=0.4):
                return True
        except OSError:
            continue
    return False


def main(argv: list[str] | None = None) -> None:
    _ensure_stdio()
    parser = build_parser()
    args = parser.parse_args(argv)

    if _is_port_in_use(args.host, args.port):
        print(
            f"Rendarr (or another service) is already listening on port {args.port}. "
            "Stop the existing server before starting another instance.",
            file=sys.stderr,
            flush=True,
        )
        raise SystemExit(1)

    if args.host in ("0.0.0.0", "::"):
        lan_ips = get_lan_ipv4_addresses()
        if lan_ips:
            print(f"Android / Mobile URL: http://{lan_ips[0]}:{args.port}", flush=True)

    uvicorn.run(
        "rendarr.app:create_app",
        factory=True,
        host=args.host,
        port=args.port,
        reload=args.reload,
    )


if __name__ == "__main__":
    main()
