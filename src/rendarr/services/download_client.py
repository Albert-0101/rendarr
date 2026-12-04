"""Download client integrations for Built-in, qBittorrent, and Transmission."""

from __future__ import annotations

import hashlib
import shutil
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol
from urllib.parse import parse_qs, unquote_plus, urlparse

import httpx

from rendarr import __version__
from rendarr.config import settings
from rendarr.models import DownloadClient
from rendarr.services.torrent_engine import get_builtin_manager


@dataclass(slots=True)
class RemoteTorrent:
    external_id: str
    title: str
    status: str  # queued | downloading | paused | completed | failed
    progress: float
    size_bytes: int
    eta_seconds: int | None
    download_speed: int
    save_path: str | None
    category: str = ""
    error_message: str | None = None
    seeders: int | None = None
    leechers: int | None = None
    availability: float | None = None
    downloaded_bytes: int | None = None
    pieces_completed: int | None = None
    pieces_total: int | None = None


class TorrentClientProtocol(Protocol):
    async def test_connection(self) -> dict[str, Any]: ...
    async def add_torrent(self, url: str, category: str = "") -> str | None: ...
    async def list_torrents(self, category: str | None = None) -> list[RemoteTorrent]: ...
    async def remove_torrent(self, external_id: str, delete_files: bool = False) -> None: ...
    async def pause_torrent(self, external_id: str) -> None: ...
    async def resume_torrent(self, external_id: str) -> None: ...


def _base_url(client_cfg: DownloadClient) -> str:
    scheme = "https" if client_cfg.use_ssl else "http"
    prefix = (client_cfg.url_base or "").strip("/")
    suffix = f"/{prefix}" if prefix else ""
    return f"{scheme}://{client_cfg.host}:{client_cfg.port}{suffix}"


def _map_qbit_state(state: str, progress: float) -> str:
    s = state.lower()
    if s in {"error", "missingfiles"}:
        return "failed"
    if s in {"pauseddl", "stoppeddl"}:
        return "paused"
    completed_states = {
        "uploading",
        "stalledup",
        "pausedup",
        "stoppedup",
        "forcedup",
        "queuedup",
        "checkingup",
    }
    if progress >= 1.0 or s in completed_states:
        return "completed"
    if s in {"queueddl", "allocating", "checkingdl", "checkingresumedata"}:
        return "queued"
    return "downloading"


class QBittorrentClient:
    """Async client for qBittorrent WebUI API v2."""

    def __init__(self, config: DownloadClient, timeout: float = 12.0) -> None:
        self.config = config
        self.base_url = _base_url(config)
        self.timeout = timeout

    async def _authed_client(self) -> httpx.AsyncClient:
        client = httpx.AsyncClient(base_url=self.base_url, timeout=self.timeout, follow_redirects=True)
        if self.config.username or self.config.password:
            resp = await client.post(
                "/api/v2/auth/login",
                data={"username": self.config.username, "password": self.config.password},
            )
            if resp.status_code != 200 or resp.text.strip() == "Fails.":
                await client.aclose()
                raise ValueError("qBittorrent authentication failed")
        return client

    async def test_connection(self) -> dict[str, Any]:
        client = await self._authed_client()
        try:
            resp = await client.get("/api/v2/app/version")
            resp.raise_for_status()
            return {"ok": True, "version": resp.text.strip(), "client_type": "qbittorrent"}
        finally:
            await client.aclose()

    async def add_torrent(self, url: str, category: str = "") -> str | None:
        client = await self._authed_client()
        try:
            data: dict[str, Any] = {"urls": url}
            if category:
                data["category"] = category
            resp = await client.post("/api/v2/torrents/add", data=data)
            resp.raise_for_status()
            if resp.text.strip() == "Fails.":
                raise ValueError("qBittorrent rejected torrent")
            return None
        finally:
            await client.aclose()

    async def list_torrents(self, category: str | None = None) -> list[RemoteTorrent]:
        client = await self._authed_client()
        try:
            params: dict[str, str] = {}
            if category:
                params["category"] = category
            resp = await client.get("/api/v2/torrents/info", params=params)
            resp.raise_for_status()
            rows = resp.json()
        finally:
            await client.aclose()

        items: list[RemoteTorrent] = []
        for row in rows:
            progress = float(row.get("progress") or 0.0)
            eta = row.get("eta")
            items.append(
                RemoteTorrent(
                    external_id=str(row.get("hash") or ""),
                    title=str(row.get("name") or "Unknown"),
                    status=_map_qbit_state(str(row.get("state") or ""), progress),
                    progress=round(progress * 100, 1),
                    size_bytes=int(row.get("total_size") or row.get("size") or 0),
                    eta_seconds=int(eta) if eta is not None and 0 <= int(eta) < 8_640_000 else None,
                    download_speed=int(row.get("dlspeed") or 0),
                    save_path=row.get("content_path") or row.get("save_path"),
                    category=str(row.get("category") or ""),
                    seeders=int(row.get("num_seeds") or 0) if row.get("num_seeds") is not None else None,
                    leechers=int(row.get("num_leechs") or 0) if row.get("num_leechs") is not None else None,
                    availability=(
                        round(min(100.0, float(row["availability"]) * 100), 1)
                        if row.get("availability") is not None
                        else None
                    ),
                    downloaded_bytes=(
                        int(row.get("downloaded") or 0)
                        if row.get("downloaded") is not None
                        else None
                    ),
                )
            )
        return items

    async def remove_torrent(self, external_id: str, delete_files: bool = False) -> None:
        client = await self._authed_client()
        try:
            resp = await client.post(
                "/api/v2/torrents/delete",
                data={"hashes": external_id, "deleteFiles": str(delete_files).lower()},
            )
            resp.raise_for_status()
        finally:
            await client.aclose()

    async def _post_hash_action(self, primary_path: str, fallback_path: str, external_id: str) -> None:
        client = await self._authed_client()
        try:
            resp = await client.post(primary_path, data={"hashes": external_id})
            if resp.status_code == 404:
                resp = await client.post(fallback_path, data={"hashes": external_id})
            resp.raise_for_status()
        finally:
            await client.aclose()

    async def pause_torrent(self, external_id: str) -> None:
        await self._post_hash_action("/api/v2/torrents/pause", "/api/v2/torrents/stop", external_id)

    async def resume_torrent(self, external_id: str) -> None:
        await self._post_hash_action("/api/v2/torrents/resume", "/api/v2/torrents/start", external_id)


def _map_transmission_status(code: int, percent_done: float, error: int) -> str:
    if error > 0:
        return "failed"
    if percent_done >= 1.0 or code in {5, 6}:
        return "completed"
    if code == 0:
        return "paused"
    if code in {1, 3}:
        return "queued"
    return "downloading"


class TransmissionClient:
    """Async client for Transmission JSON-RPC."""

    def __init__(self, config: DownloadClient, timeout: float = 12.0) -> None:
        self.config = config
        self.rpc_url = f"{_base_url(config)}/transmission/rpc"
        self.timeout = timeout
        self._session_id = ""

    async def _rpc(self, method: str, arguments: dict[str, Any] | None = None) -> dict[str, Any]:
        auth = (
            (self.config.username, self.config.password)
            if (self.config.username or self.config.password)
            else None
        )
        payload = {"method": method, "arguments": arguments or {}}

        async with httpx.AsyncClient(timeout=self.timeout, auth=auth) as client:
            headers = {"X-Transmission-Session-Id": self._session_id} if self._session_id else {}
            resp = await client.post(self.rpc_url, json=payload, headers=headers)
            if resp.status_code == 409:
                self._session_id = resp.headers.get("X-Transmission-Session-Id", "")
                resp = await client.post(
                    self.rpc_url,
                    json=payload,
                    headers={"X-Transmission-Session-Id": self._session_id},
                )
            resp.raise_for_status()
            data = resp.json()

        if data.get("result") != "success":
            raise ValueError(f"Transmission RPC error: {data.get('result')}")
        return data.get("arguments") or {}

    async def test_connection(self) -> dict[str, Any]:
        args = await self._rpc("session-get")
        return {"ok": True, "version": args.get("version", "unknown"), "client_type": "transmission"}

    async def add_torrent(self, url: str, category: str = "") -> str | None:
        args: dict[str, Any] = {"filename": url}
        if category:
            args["labels"] = [category]
        res = await self._rpc("torrent-add", args)
        added = res.get("torrent-added") or res.get("torrent-duplicate") or {}
        return str(added.get("hashString") or added.get("id") or "") or None

    async def list_torrents(self, category: str | None = None) -> list[RemoteTorrent]:
        fields = [
            "id",
            "hashString",
            "name",
            "status",
            "percentDone",
            "totalSize",
            "eta",
            "rateDownload",
            "downloadDir",
            "labels",
            "error",
            "peersSendingToUs",
            "peersGettingFromUs",
            "desiredAvailable",
            "sizeWhenDone",
        ]
        res = await self._rpc("torrent-get", {"fields": fields})
        torrents = res.get("torrents") or []
        items: list[RemoteTorrent] = []

        for t in torrents:
            labels = t.get("labels") or []
            if category and category not in labels:
                continue
            pct = float(t.get("percentDone") or 0.0)
            eta = t.get("eta")
            download_dir = t.get("downloadDir") or ""
            name = str(t.get("name") or "Unknown")
            save_path = f"{download_dir.rstrip('/')}/{name}" if download_dir else None
            size_when_done = int(t.get("sizeWhenDone") or t.get("totalSize") or 0)
            desired_avail = t.get("desiredAvailable")
            avail_pct = (
                round(min(100.0, ((pct * size_when_done + float(desired_avail)) / size_when_done) * 100), 1)
                if desired_avail is not None and size_when_done > 0
                else None
            )
            items.append(
                RemoteTorrent(
                    external_id=str(t.get("hashString") or t.get("id") or ""),
                    title=name,
                    status=_map_transmission_status(int(t.get("status") or 0), pct, int(t.get("error") or 0)),
                    progress=round(pct * 100, 1),
                    size_bytes=int(t.get("totalSize") or 0),
                    eta_seconds=int(eta) if eta is not None and int(eta) >= 0 else None,
                    download_speed=int(t.get("rateDownload") or 0),
                    save_path=save_path,
                    category=labels[0] if labels else "",
                    seeders=(
                        int(t.get("peersSendingToUs") or 0)
                        if t.get("peersSendingToUs") is not None
                        else None
                    ),
                    leechers=(
                        int(t.get("peersGettingFromUs") or 0)
                        if t.get("peersGettingFromUs") is not None
                        else None
                    ),
                    availability=avail_pct,
                )
            )
        return items

    async def remove_torrent(self, external_id: str, delete_files: bool = False) -> None:
        await self._rpc(
            "torrent-remove",
            {"ids": [external_id], "delete-local-data": delete_files},
        )

    async def pause_torrent(self, external_id: str) -> None:
        await self._rpc("torrent-stop", {"ids": [external_id]})

    async def resume_torrent(self, external_id: str) -> None:
        await self._rpc("torrent-start", {"ids": [external_id]})


def _extract_magnet_meta(url: str) -> tuple[str, str]:
    """Return (external_id, title) parsed from a magnet URI or torrent URL."""
    parsed = urlparse(url)
    if parsed.scheme == "magnet":
        params = parse_qs(parsed.query)
        xt_vals = params.get("xt", [])
        btih = ""
        for val in xt_vals:
            if val.lower().startswith("urn:btih:"):
                btih = val.split(":")[-1].strip()
                break
        dn = unquote_plus((params.get("dn") or [""])[0]).strip()
        ext_id = btih or hashlib.sha1(url.encode("utf-8")).hexdigest()
        return ext_id, dn or ext_id
    name = unquote_plus(Path(parsed.path).name or "").strip() or "torrent-download"
    ext_id = hashlib.sha1(url.encode("utf-8")).hexdigest()
    return ext_id, name


class BuiltinTorrentClient:
    """Zero-config local torrent downloader backed by Rendarr's built-in BitTorrent engine."""

    def __init__(self, config: DownloadClient, data_dir: Path | None = None) -> None:
        self.config = config
        self.data_dir = Path(data_dir) if data_dir is not None else settings.data_dir
        self.manager = get_builtin_manager(self.data_dir)
        self.downloads_dir = self.manager.downloads_dir

    async def test_connection(self) -> dict[str, Any]:
        self.downloads_dir.mkdir(parents=True, exist_ok=True)
        return {
            "ok": True,
            "version": f"Built-in {__version__}",
            "client_type": "builtin",
        }

    async def add_torrent(self, url: str, category: str = "") -> str | None:
        ext_id, title = _extract_magnet_meta(url)
        cat_dir = self.downloads_dir / (category or "default")
        cat_dir.mkdir(parents=True, exist_ok=True)
        save_path = str((cat_dir / title).resolve())

        entries = self.manager.load_entries()
        existing = next((e for e in entries if e.get("external_id") == ext_id), None)
        if existing is None:
            existing = {
                "external_id": ext_id,
                "title": title,
                "url": url,
                "category": category,
                "status": "queued",
                "progress": 0.0,
                "size_bytes": 0,
                "eta_seconds": None,
                "download_speed": 0,
                "save_path": save_path,
                "error_message": None,
            }
            entries.append(existing)
            self.manager.save_entries(entries)
        self.manager.start_job_if_needed(existing)
        return ext_id

    async def list_torrents(self, category: str | None = None) -> list[RemoteTorrent]:
        self.manager.ensure_all_started()
        items: list[RemoteTorrent] = []
        for entry in self.manager.load_entries():
            entry_cat = str(entry.get("category") or "")
            if category and entry_cat != category:
                continue
            items.append(
                RemoteTorrent(
                    external_id=str(entry.get("external_id") or ""),
                    title=str(entry.get("title") or "Unknown"),
                    status=str(entry.get("status") or "queued"),
                    progress=float(entry.get("progress") or 0.0),
                    size_bytes=int(entry.get("size_bytes") or 0),
                    eta_seconds=entry.get("eta_seconds"),
                    download_speed=int(entry.get("download_speed") or 0),
                    save_path=entry.get("save_path"),
                    category=entry_cat,
                    error_message=entry.get("error_message"),
                    seeders=entry.get("seeders"),
                    leechers=entry.get("leechers"),
                    availability=entry.get("availability"),
                    downloaded_bytes=entry.get("downloaded_bytes"),
                    pieces_completed=entry.get("pieces_completed"),
                    pieces_total=entry.get("pieces_total"),
                )
            )
        return items

    async def remove_torrent(self, external_id: str, delete_files: bool = False) -> None:
        self.manager.cancel_job(external_id)
        self.manager.delete_resume_data(external_id)
        entries = self.manager.load_entries()
        kept: list[dict[str, Any]] = []
        for entry in entries:
            if entry.get("external_id") == external_id:
                if delete_files and entry.get("save_path"):
                    p = Path(str(entry["save_path"]))
                    if p.is_dir():
                        shutil.rmtree(p, ignore_errors=True)
                    elif p.is_file():
                        p.unlink(missing_ok=True)
                continue
            kept.append(entry)
        self.manager.save_entries(kept)

    async def pause_torrent(self, external_id: str) -> None:
        self.manager.cancel_job(external_id)
        entries = self.manager.load_entries()
        changed = False
        for entry in entries:
            if entry.get("external_id") == external_id:
                entry["status"] = "paused"
                entry["download_speed"] = 0
                entry["eta_seconds"] = None
                changed = True
        if changed:
            self.manager.save_entries(entries)

    async def resume_torrent(self, external_id: str) -> None:
        entries = self.manager.load_entries()
        target_entry: dict[str, Any] | None = None
        for entry in entries:
            if entry.get("external_id") == external_id:
                entry["status"] = "queued"
                entry["error_message"] = None
                target_entry = entry
        if target_entry is not None:
            self.manager.save_entries(entries)
            self.manager.start_job_if_needed(target_entry)


def get_download_client(config: DownloadClient) -> TorrentClientProtocol:
    """Instantiate the appropriate download client wrapper."""
    if config.client_type == "builtin":
        return BuiltinTorrentClient(config)
    if config.client_type == "qbittorrent":
        return QBittorrentClient(config)
    if config.client_type == "transmission":
        return TransmissionClient(config)
    raise ValueError(f"Unsupported download client type: {config.client_type}")
