"""Download client integrations for Built-in, qBittorrent, and Transmission."""

from __future__ import annotations

import hashlib
import shutil
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol
from urllib.parse import parse_qs, unquote_plus, urlparse
from xml.sax.saxutils import escape as xml_escape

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


class DelugeClient:
    """Async client for Deluge WebUI JSON-RPC API."""

    def __init__(self, config: DownloadClient, timeout: float = 12.0) -> None:
        self.config = config
        self.rpc_url = f"{_base_url(config)}/json"
        self.timeout = timeout
        self._req_id = 0

    async def _authed_client(self) -> httpx.AsyncClient:
        client = httpx.AsyncClient(timeout=self.timeout, follow_redirects=True)
        if self.config.password:
            self._req_id += 1
            resp = await client.post(
                self.rpc_url,
                json={"method": "auth.login", "params": [self.config.password], "id": self._req_id},
            )
            resp.raise_for_status()
            data = resp.json()
            if data.get("error") or not data.get("result"):
                await client.aclose()
                raise ValueError("Deluge authentication failed")
        return client

    async def _call(
        self, client: httpx.AsyncClient, method: str, params: list[Any] | None = None
    ) -> Any:
        self._req_id += 1
        resp = await client.post(
            self.rpc_url,
            json={"method": method, "params": params or [], "id": self._req_id},
        )
        resp.raise_for_status()
        data = resp.json()
        if data.get("error"):
            err = data["error"]
            raise ValueError(f"Deluge RPC error: {err.get('message') if isinstance(err, dict) else err}")
        return data.get("result")

    async def test_connection(self) -> dict[str, Any]:
        client = await self._authed_client()
        try:
            ver = await self._call(client, "daemon.info")
            return {"ok": True, "version": str(ver or "Deluge"), "client_type": "deluge"}
        finally:
            await client.aclose()

    async def add_torrent(self, url: str, category: str = "") -> str | None:
        client = await self._authed_client()
        try:
            opts: dict[str, Any] = {}
            if url.lower().startswith("magnet:"):
                tid = await self._call(client, "core.add_torrent_magnet", [url, opts])
            else:
                tid = await self._call(client, "core.add_torrent_url", [url, opts])
            if category and tid:
                try:
                    await self._call(client, "label.set_torrent", [tid, category])
                except Exception:
                    pass
            return str(tid) if tid else None
        finally:
            await client.aclose()

    async def list_torrents(self, category: str | None = None) -> list[RemoteTorrent]:
        fields = [
            "name",
            "state",
            "progress",
            "total_size",
            "eta",
            "download_payload_rate",
            "save_path",
            "label",
            "num_seeds",
            "num_peers",
            "total_done",
            "message",
        ]
        client = await self._authed_client()
        try:
            res = await self._call(client, "web.update_ui", [fields, {}])
        finally:
            await client.aclose()

        torrents = (res or {}).get("torrents") or {}
        items: list[RemoteTorrent] = []
        for tid, row in torrents.items():
            label = str(row.get("label") or "")
            if category and label and label != category:
                continue
            state = str(row.get("state") or "").lower()
            pct = float(row.get("progress") or 0.0)
            if state == "error":
                mapped = "failed"
            elif state == "paused":
                mapped = "paused"
            elif pct >= 100.0 or state == "seeding":
                mapped = "completed"
            elif state in {"queued", "checking", "allocating"}:
                mapped = "queued"
            else:
                mapped = "downloading"
            name = str(row.get("name") or "Unknown")
            save_dir = str(row.get("save_path") or "")
            save_path = f"{save_dir.rstrip('/')}/{name}" if save_dir else None
            eta_raw = row.get("eta")
            items.append(
                RemoteTorrent(
                    external_id=str(tid),
                    title=name,
                    status=mapped,
                    progress=round(pct, 1),
                    size_bytes=int(row.get("total_size") or 0),
                    eta_seconds=int(eta_raw) if eta_raw is not None and int(eta_raw) >= 0 else None,
                    download_speed=int(row.get("download_payload_rate") or 0),
                    save_path=save_path,
                    category=label,
                    error_message=str(row.get("message") or "") or None if mapped == "failed" else None,
                    seeders=int(row.get("num_seeds") or 0) if row.get("num_seeds") is not None else None,
                    leechers=int(row.get("num_peers") or 0) if row.get("num_peers") is not None else None,
                    downloaded_bytes=(
                        int(row.get("total_done") or 0) if row.get("total_done") is not None else None
                    ),
                )
            )
        return items

    async def remove_torrent(self, external_id: str, delete_files: bool = False) -> None:
        client = await self._authed_client()
        try:
            await self._call(client, "core.remove_torrent", [external_id, delete_files])
        finally:
            await client.aclose()

    async def pause_torrent(self, external_id: str) -> None:
        client = await self._authed_client()
        try:
            await self._call(client, "core.pause_torrent", [[external_id]])
        finally:
            await client.aclose()

    async def resume_torrent(self, external_id: str) -> None:
        client = await self._authed_client()
        try:
            await self._call(client, "core.resume_torrent", [[external_id]])
        finally:
            await client.aclose()


class Aria2Client:
    """Async client for aria2 JSON-RPC 2.0 API."""

    def __init__(self, config: DownloadClient, timeout: float = 12.0) -> None:
        self.config = config
        prefix = (config.url_base or "").strip("/")
        scheme = "https" if config.use_ssl else "http"
        suffix = f"/{prefix}" if prefix else "/jsonrpc"
        self.rpc_url = f"{scheme}://{config.host}:{config.port}{suffix}"
        self.timeout = timeout

    async def _rpc(self, method: str, params: list[Any] | None = None) -> Any:
        args: list[Any] = []
        if self.config.password:
            args.append(f"token:{self.config.password}")
        if params:
            args.extend(params)
        async with httpx.AsyncClient(timeout=self.timeout) as client:
            resp = await client.post(
                self.rpc_url,
                json={"jsonrpc": "2.0", "id": "rendarr", "method": method, "params": args},
            )
            resp.raise_for_status()
            data = resp.json()
        if data.get("error"):
            err = data["error"]
            raise ValueError(f"aria2 RPC error: {err.get('message') if isinstance(err, dict) else err}")
        return data.get("result")

    async def test_connection(self) -> dict[str, Any]:
        res = await self._rpc("aria2.getVersion")
        return {
            "ok": True,
            "version": str((res or {}).get("version") or "aria2"),
            "client_type": "aria2",
        }

    async def add_torrent(self, url: str, category: str = "") -> str | None:
        gid = await self._rpc("aria2.addUri", [[url]])
        return str(gid) if gid else None

    async def list_torrents(self, category: str | None = None) -> list[RemoteTorrent]:
        fields = [
            "gid",
            "status",
            "totalLength",
            "completedLength",
            "downloadSpeed",
            "dir",
            "files",
            "bittorrent",
            "errorMessage",
            "numSeeders",
        ]
        active = await self._rpc("aria2.tellActive", [fields]) or []
        waiting = await self._rpc("aria2.tellWaiting", [0, 100, fields]) or []
        stopped = await self._rpc("aria2.tellStopped", [0, 100, fields]) or []

        items: list[RemoteTorrent] = []
        for row in [*active, *waiting, *stopped]:
            raw_status = str(row.get("status") or "").lower()
            total = int(row.get("totalLength") or 0)
            done = int(row.get("completedLength") or 0)
            speed = int(row.get("downloadSpeed") or 0)
            pct = round((done / total) * 100, 1) if total > 0 else 0.0
            if raw_status == "error":
                mapped = "failed"
            elif raw_status == "paused":
                mapped = "paused"
            elif raw_status == "complete":
                mapped = "completed"
                pct = 100.0
            elif raw_status == "waiting":
                mapped = "queued"
            else:
                mapped = "downloading"
            bt_info = (row.get("bittorrent") or {}).get("info") or {}
            files = row.get("files") or []
            first_path = str(files[0].get("path") or "") if files else ""
            title = str(bt_info.get("name") or (Path(first_path).name if first_path else "aria2-task"))
            eta = int((total - done) / speed) if speed > 0 and total > done else None
            items.append(
                RemoteTorrent(
                    external_id=str(row.get("gid") or ""),
                    title=title,
                    status=mapped,
                    progress=pct,
                    size_bytes=total,
                    eta_seconds=eta,
                    download_speed=speed,
                    save_path=first_path or row.get("dir"),
                    error_message=row.get("errorMessage") or None,
                    seeders=int(row["numSeeders"]) if row.get("numSeeders") is not None else None,
                    downloaded_bytes=done,
                )
            )
        return items

    async def remove_torrent(self, external_id: str, delete_files: bool = False) -> None:
        try:
            await self._rpc("aria2.remove", [external_id])
        except Exception:
            await self._rpc("aria2.removeDownloadResult", [external_id])

    async def pause_torrent(self, external_id: str) -> None:
        await self._rpc("aria2.pause", [external_id])

    async def resume_torrent(self, external_id: str) -> None:
        await self._rpc("aria2.unpause", [external_id])


class RTorrentClient:
    """Async client for rTorrent XML-RPC API."""

    def __init__(self, config: DownloadClient, timeout: float = 12.0) -> None:
        self.config = config
        scheme = "https" if config.use_ssl else "http"
        prefix = (config.url_base or "").strip("/")
        suffix = f"/{prefix}" if prefix else "/RPC2"
        self.rpc_url = f"{scheme}://{config.host}:{config.port}{suffix}"
        self.timeout = timeout

    def _auth(self) -> tuple[str, str] | None:
        if self.config.username or self.config.password:
            return (self.config.username, self.config.password)
        return None

    async def _xmlrpc(self, method: str, params: list[str] | None = None) -> list[Any]:
        param_xml = "".join(
            f"<param><value><string>{xml_escape(p)}</string></value></param>"
            for p in (params or [])
        )
        body = (
            '<?xml version="1.0"?><methodCall>'
            f"<methodName>{xml_escape(method)}</methodName>"
            f"<params>{param_xml}</params></methodCall>"
        )
        async with httpx.AsyncClient(timeout=self.timeout, auth=self._auth()) as client:
            resp = await client.post(
                self.rpc_url,
                content=body.encode("utf-8"),
                headers={"Content-Type": "text/xml"},
            )
            resp.raise_for_status()
        root = ET.fromstring(resp.text)
        fault = root.find(".//fault")
        if fault is not None:
            raise ValueError("rTorrent XML-RPC fault")
        return [self._parse_value(v) for v in root.findall("./params/param/value")]

    def _parse_value(self, elem: ET.Element) -> Any:
        child = next(iter(elem), None)
        if child is None:
            return elem.text or ""
        tag = child.tag
        if tag in {"i4", "i8", "int"}:
            return int(child.text or 0)
        if tag == "double":
            return float(child.text or 0.0)
        if tag == "boolean":
            return (child.text or "0") == "1"
        if tag == "array":
            data = child.find("data")
            return [self._parse_value(v) for v in (data.findall("value") if data is not None else [])]
        return child.text or ""

    async def test_connection(self) -> dict[str, Any]:
        res = await self._xmlrpc("system.client_version")
        return {"ok": True, "version": str(res[0] if res else "rTorrent"), "client_type": "rtorrent"}

    async def add_torrent(self, url: str, category: str = "") -> str | None:
        await self._xmlrpc("load.start", ["", url])
        return _extract_magnet_meta(url)[0]

    async def list_torrents(self, category: str | None = None) -> list[RemoteTorrent]:
        rows = await self._xmlrpc(
            "d.multicall2",
            [
                "",
                "main",
                "d.hash=",
                "d.name=",
                "d.complete=",
                "d.state=",
                "d.size_bytes=",
                "d.completed_bytes=",
                "d.down.rate=",
                "d.base_path=",
                "d.custom1=",
                "d.message=",
            ],
        )
        raw_list = rows[0] if rows and isinstance(rows[0], list) else []
        items: list[RemoteTorrent] = []
        for row in raw_list:
            if not isinstance(row, list) or len(row) < 8:
                continue
            label = str(row[8] if len(row) > 8 else "")
            if category and label and label != category:
                continue
            complete = bool(int(row[2] or 0))
            state = int(row[3] or 0)
            size_bytes = int(row[4] or 0)
            done_bytes = int(row[5] or 0)
            speed = int(row[6] or 0)
            pct = (
                round((done_bytes / size_bytes) * 100, 1)
                if size_bytes > 0
                else (100.0 if complete else 0.0)
            )
            msg = str(row[9] if len(row) > 9 else "")
            if msg:
                mapped = "failed"
            elif complete:
                mapped = "completed"
            elif state == 0:
                mapped = "paused"
            else:
                mapped = "downloading"
            eta_sec = (
                int((size_bytes - done_bytes) / speed)
                if speed > 0 and size_bytes > done_bytes
                else None
            )
            items.append(
                RemoteTorrent(
                    external_id=str(row[0]),
                    title=str(row[1] or "Unknown"),
                    status=mapped,
                    progress=pct,
                    size_bytes=size_bytes,
                    eta_seconds=eta_sec,
                    download_speed=speed,
                    save_path=str(row[7] or "") or None,
                    category=label,
                    error_message=msg or None,
                    downloaded_bytes=done_bytes,
                )
            )
        return items

    async def remove_torrent(self, external_id: str, delete_files: bool = False) -> None:
        await self._xmlrpc("d.erase", [external_id])

    async def pause_torrent(self, external_id: str) -> None:
        await self._xmlrpc("d.stop", [external_id])

    async def resume_torrent(self, external_id: str) -> None:
        await self._xmlrpc("d.start", [external_id])


class SabnzbdClient:
    """Async client for SABnzbd HTTP API (Usenet)."""

    def __init__(self, config: DownloadClient, timeout: float = 12.0) -> None:
        self.config = config
        self.api_url = f"{_base_url(config)}/api"
        self.timeout = timeout

    async def _get(self, mode: str, **extra: Any) -> dict[str, Any]:
        params: dict[str, Any] = {"mode": mode, "output": "json"}
        if self.config.password:
            params["apikey"] = self.config.password
        params.update(extra)
        async with httpx.AsyncClient(timeout=self.timeout) as client:
            resp = await client.get(self.api_url, params=params)
            resp.raise_for_status()
            data = resp.json()
        if isinstance(data, dict) and data.get("status") is False and data.get("error"):
            raise ValueError(f"SABnzbd error: {data['error']}")
        return data if isinstance(data, dict) else {}

    async def test_connection(self) -> dict[str, Any]:
        data = await self._get("version")
        return {"ok": True, "version": str(data.get("version") or "SABnzbd"), "client_type": "sabnzbd"}

    async def add_torrent(self, url: str, category: str = "") -> str | None:
        extra: dict[str, Any] = {"name": url}
        if category:
            extra["cat"] = category
        data = await self._get("addurl", **extra)
        nzo_ids = data.get("nzo_ids") or []
        return str(nzo_ids[0]) if nzo_ids else None

    async def list_torrents(self, category: str | None = None) -> list[RemoteTorrent]:
        q_data = await self._get("queue")
        h_data = await self._get("history", limit=30)
        items: list[RemoteTorrent] = []

        for slot in (q_data.get("queue") or {}).get("slots") or []:
            cat = str(slot.get("cat") or "")
            if category and cat and cat != category:
                continue
            status_raw = str(slot.get("status") or "").lower()
            if status_raw == "paused":
                mapped = "paused"
            elif status_raw == "queued":
                mapped = "queued"
            else:
                mapped = "downloading"
            mb = float(slot.get("mb") or 0)
            mbleft = float(slot.get("mbleft") or 0)
            total = int(mb * 1024 * 1024)
            done = int(max(0.0, mb - mbleft) * 1024 * 1024)
            pct = float(slot.get("percentage") or 0.0)
            items.append(
                RemoteTorrent(
                    external_id=str(slot.get("nzo_id") or ""),
                    title=str(slot.get("filename") or "Unknown"),
                    status=mapped,
                    progress=round(pct, 1),
                    size_bytes=total,
                    eta_seconds=None,
                    download_speed=0,
                    save_path=None,
                    category=cat,
                    downloaded_bytes=done,
                )
            )

        for slot in (h_data.get("history") or {}).get("slots") or []:
            cat = str(slot.get("category") or "")
            if category and cat and cat != category:
                continue
            status_raw = str(slot.get("status") or "").lower()
            mapped = "failed" if status_raw == "failed" else "completed"
            items.append(
                RemoteTorrent(
                    external_id=str(slot.get("nzo_id") or ""),
                    title=str(slot.get("name") or "Unknown"),
                    status=mapped,
                    progress=100.0 if mapped == "completed" else 0.0,
                    size_bytes=int(slot.get("bytes") or 0),
                    eta_seconds=0 if mapped == "completed" else None,
                    download_speed=0,
                    save_path=slot.get("storage") or None,
                    category=cat,
                    error_message=slot.get("fail_message") or None,
                )
            )
        return items

    async def remove_torrent(self, external_id: str, delete_files: bool = False) -> None:
        await self._get("queue", name="delete", value=external_id, del_files=1 if delete_files else 0)

    async def pause_torrent(self, external_id: str) -> None:
        await self._get("queue", name="pause", value=external_id)

    async def resume_torrent(self, external_id: str) -> None:
        await self._get("queue", name="resume", value=external_id)


class NzbgetClient:
    """Async client for NZBGet JSON-RPC API (Usenet)."""

    def __init__(self, config: DownloadClient, timeout: float = 12.0) -> None:
        self.config = config
        self.rpc_url = f"{_base_url(config)}/jsonrpc"
        self.timeout = timeout

    async def _rpc(self, method: str, params: list[Any] | None = None) -> Any:
        auth = (
            (self.config.username, self.config.password)
            if (self.config.username or self.config.password)
            else None
        )
        async with httpx.AsyncClient(timeout=self.timeout, auth=auth) as client:
            resp = await client.post(
                self.rpc_url,
                json={"version": "1.1", "id": 1, "method": method, "params": params or []},
            )
            resp.raise_for_status()
            data = resp.json()
        if data.get("error"):
            err = data["error"]
            raise ValueError(f"NZBGet RPC error: {err.get('message') if isinstance(err, dict) else err}")
        return data.get("result")

    async def test_connection(self) -> dict[str, Any]:
        ver = await self._rpc("version")
        return {"ok": True, "version": str(ver or "NZBGet"), "client_type": "nzbget"}

    async def add_torrent(self, url: str, category: str = "") -> str | None:
        nzb_id = await self._rpc("append", ["", url, category, 0, False, False, "", 0, "SCORE"])
        return str(nzb_id) if nzb_id else None

    async def list_torrents(self, category: str | None = None) -> list[RemoteTorrent]:
        groups = await self._rpc("listgroups", [0]) or []
        history = await self._rpc("history", [False]) or []
        items: list[RemoteTorrent] = []

        for g in groups:
            cat = str(g.get("Category") or "")
            if category and cat and cat != category:
                continue
            status_raw = str(g.get("Status") or "").upper()
            if "PAUSED" in status_raw:
                mapped = "paused"
            elif status_raw == "QUEUED":
                mapped = "queued"
            else:
                mapped = "downloading"
            total = int(g.get("FileSizeMB") or 0) * 1024 * 1024
            rem = int(g.get("RemainingSizeMB") or 0) * 1024 * 1024
            done = max(0, total - rem)
            pct = round((done / total) * 100, 1) if total > 0 else 0.0
            items.append(
                RemoteTorrent(
                    external_id=str(g.get("NZBID") or ""),
                    title=str(g.get("NZBName") or "Unknown"),
                    status=mapped,
                    progress=pct,
                    size_bytes=total,
                    eta_seconds=None,
                    download_speed=0,
                    save_path=g.get("DestDir") or None,
                    category=cat,
                    downloaded_bytes=done,
                )
            )

        for h in history[:30]:
            cat = str(h.get("Category") or "")
            if category and cat and cat != category:
                continue
            status_raw = str(h.get("Status") or "").upper()
            mapped = "failed" if "FAILURE" in status_raw else "completed"
            items.append(
                RemoteTorrent(
                    external_id=str(h.get("NZBID") or ""),
                    title=str(h.get("Name") or "Unknown"),
                    status=mapped,
                    progress=100.0 if mapped == "completed" else 0.0,
                    size_bytes=int(h.get("FileSizeMB") or 0) * 1024 * 1024,
                    eta_seconds=0 if mapped == "completed" else None,
                    download_speed=0,
                    save_path=h.get("DestDir") or None,
                    category=cat,
                )
            )
        return items

    async def remove_torrent(self, external_id: str, delete_files: bool = False) -> None:
        action = "GroupFinalDelete" if delete_files else "GroupDelete"
        await self._rpc("editqueue", [action, "", [int(external_id)]])

    async def pause_torrent(self, external_id: str) -> None:
        await self._rpc("editqueue", ["GroupPause", "", [int(external_id)]])

    async def resume_torrent(self, external_id: str) -> None:
        await self._rpc("editqueue", ["GroupResume", "", [int(external_id)]])


def get_download_client(config: DownloadClient) -> TorrentClientProtocol:
    """Instantiate the appropriate download client wrapper."""
    if config.client_type == "builtin":
        return BuiltinTorrentClient(config)
    if config.client_type == "qbittorrent":
        return QBittorrentClient(config)
    if config.client_type == "transmission":
        return TransmissionClient(config)
    if config.client_type == "deluge":
        return DelugeClient(config)
    if config.client_type == "aria2":
        return Aria2Client(config)
    if config.client_type == "rtorrent":
        return RTorrentClient(config)
    if config.client_type == "sabnzbd":
        return SabnzbdClient(config)
    if config.client_type == "nzbget":
        return NzbgetClient(config)
    raise ValueError(f"Unsupported download client type: {config.client_type}")
