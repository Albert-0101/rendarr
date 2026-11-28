"""Download client integrations for qBittorrent and Transmission."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Protocol

import httpx

from rentarr.models import DownloadClient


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


class TorrentClientProtocol(Protocol):
    async def test_connection(self) -> dict[str, Any]: ...
    async def add_torrent(self, url: str, category: str = "") -> str | None: ...
    async def list_torrents(self, category: str | None = None) -> list[RemoteTorrent]: ...
    async def remove_torrent(self, external_id: str, delete_files: bool = False) -> None: ...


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
                )
            )
        return items

    async def remove_torrent(self, external_id: str, delete_files: bool = False) -> None:
        await self._rpc(
            "torrent-remove",
            {"ids": [external_id], "delete-local-data": delete_files},
        )


def get_download_client(config: DownloadClient) -> TorrentClientProtocol:
    """Instantiate the appropriate download client wrapper."""
    if config.client_type == "qbittorrent":
        return QBittorrentClient(config)
    if config.client_type == "transmission":
        return TransmissionClient(config)
    raise ValueError(f"Unsupported download client type: {config.client_type}")
