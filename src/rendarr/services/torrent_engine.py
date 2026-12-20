"""Pure-Python async BitTorrent downloader engine (BEP 3, 5, 9, 10, 15)."""

from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import os
import random
import re
import socket
import struct
import sys
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, quote_from_bytes, unquote_plus, urlparse

import httpx

from rendarr.services.release_parser import is_suspicious_release_title

BLOCK_SIZE = 16_384
MAX_PIPELINED_BLOCKS = 32
MAX_PEER_CONNECTIONS = 64
METADATA_PIECE_SIZE = 16_384
BT_PROTOCOL_HEADER = b"\x13BitTorrent protocol"

DEFAULT_TRACKERS: tuple[str, ...] = (
    "udp://tracker.opentrackr.org:1337/announce",
    "udp://open.stealth.si:80/announce",
    "udp://tracker.torrent.eu.org:451/announce",
    "udp://exodus.desync.com:6969/announce",
    "udp://tracker.tiny-vps.com:6969/announce",
    "https://tracker.tamersunion.org:443/announce",
)

DHT_BOOTSTRAP_NODES: tuple[tuple[str, int], ...] = (
    ("router.bittorrent.com", 6881),
    ("router.utorrent.com", 6881),
    ("dht.transmissionbt.com", 6881),
    ("dht.aelitis.com", 6881),
)


def bdecode_with_span(data: bytes, idx: int = 0) -> tuple[Any, int]:
    """Decode one bencoded value from data starting at idx and return (value, next_idx)."""
    if idx >= len(data):
        raise ValueError("Unexpected end of bencoded data")
    ch = data[idx : idx + 1]
    if ch == b"i":
        end = data.index(b"e", idx + 1)
        return int(data[idx + 1 : end]), end + 1
    if ch == b"l":
        items: list[Any] = []
        pos = idx + 1
        while data[pos : pos + 1] != b"e":
            val, pos = bdecode_with_span(data, pos)
            items.append(val)
        return items, pos + 1
    if ch == b"d":
        mapping: dict[bytes, Any] = {}
        pos = idx + 1
        while data[pos : pos + 1] != b"e":
            key, pos = bdecode_with_span(data, pos)
            if not isinstance(key, bytes):
                raise ValueError("Bencoded dictionary keys must be bytes")
            val, pos = bdecode_with_span(data, pos)
            mapping[key] = val
        return mapping, pos + 1
    if ch.isdigit():
        colon = data.index(b":", idx)
        length = int(data[idx:colon])
        start = colon + 1
        end = start + length
        if end > len(data):
            raise ValueError("Truncated bencoded byte string")
        return data[start:end], end
    raise ValueError(f"Invalid bencode token at {idx}: {ch!r}")


def bdecode(data: bytes) -> Any:
    """Decode a bencoded payload."""
    val, _ = bdecode_with_span(data, 0)
    return val


def bencode(obj: Any) -> bytes:
    """Encode Python primitives into bencode bytes."""
    if isinstance(obj, bool):
        return b"i1e" if obj else b"i0e"
    if isinstance(obj, int):
        return f"i{obj}e".encode("ascii")
    if isinstance(obj, bytes):
        return f"{len(obj)}:".encode("ascii") + obj
    if isinstance(obj, str):
        raw = obj.encode("utf-8")
        return f"{len(raw)}:".encode("ascii") + raw
    if isinstance(obj, list):
        return b"l" + b"".join(bencode(item) for item in obj) + b"e"
    if isinstance(obj, dict):
        items: list[bytes] = []
        for k, v in sorted(obj.items(), key=lambda kv: kv[0] if isinstance(kv[0], bytes) else kv[0].encode()):
            kb = k if isinstance(k, bytes) else k.encode("utf-8")
            items.append(bencode(kb) + bencode(v))
        return b"d" + b"".join(items) + b"e"
    raise TypeError(f"Unsupported type for bencode: {type(obj).__name__}")


def parse_btih(raw_btih: str) -> bytes | None:
    """Convert 40-char hex or 32-char base32 btih to a 20-byte info_hash."""
    token = raw_btih.strip()
    if len(token) == 40:
        try:
            return bytes.fromhex(token)
        except ValueError:
            return None
    if len(token) == 32:
        try:
            return base64.b32decode(token.upper())
        except Exception:
            return None
    return None


@dataclass(slots=True)
class MagnetInfo:
    info_hash: bytes
    info_hash_hex: str
    display_name: str
    trackers: list[str]


def parse_magnet_uri(uri: str) -> MagnetInfo | None:
    """Parse a magnet URI into 20-byte info_hash, display name, and tracker URLs."""
    parsed = urlparse(uri)
    if parsed.scheme != "magnet":
        return None
    params = parse_qs(parsed.query)
    info_hash: bytes | None = None
    for xt in params.get("xt", []):
        if xt.lower().startswith("urn:btih:"):
            info_hash = parse_btih(xt.split(":")[-1])
            if info_hash:
                break
    if not info_hash:
        return None
    dn = unquote_plus((params.get("dn") or [""])[0]).strip() or info_hash.hex().upper()
    trackers = list(dict.fromkeys([*params.get("tr", []), *DEFAULT_TRACKERS]))
    return MagnetInfo(
        info_hash=info_hash,
        info_hash_hex=info_hash.hex().upper(),
        display_name=dn,
        trackers=trackers,
    )


@dataclass(slots=True)
class FileSlice:
    rel_path: Path
    offset: int
    length: int


@dataclass(slots=True)
class TorrentMetadata:
    info_hash: bytes
    name: str
    piece_length: int
    pieces: list[bytes]
    total_size: int
    files: list[FileSlice]
    is_multi_file: bool


def parse_info_dict(info_hash: bytes, raw_info: bytes) -> TorrentMetadata:
    """Parse a raw bencoded info dictionary into TorrentMetadata."""
    info = bdecode(raw_info)
    if not isinstance(info, dict):
        raise ValueError("Invalid torrent info dict")
    raw_name = info.get(b"name")
    name = raw_name.decode("utf-8", errors="replace") if isinstance(raw_name, bytes) else info_hash.hex()
    name = name.strip().replace("/", "_").replace("\\", "_") or info_hash.hex()
    piece_length = int(info[b"piece length"])
    pieces_blob = info[b"pieces"]
    if not isinstance(pieces_blob, bytes) or len(pieces_blob) % 20 != 0:
        raise ValueError("Invalid pieces hash array in torrent metadata")
    pieces = [pieces_blob[i : i + 20] for i in range(0, len(pieces_blob), 20)]

    files: list[FileSlice] = []
    offset = 0
    if b"files" in info:
        for entry in info[b"files"]:
            length = int(entry[b"length"])
            parts = [
                p.decode("utf-8", errors="replace").replace("..", "_")
                for p in entry[b"path"]
                if isinstance(p, bytes)
            ]
            rel_path = Path(*parts) if parts else Path("file.bin")
            files.append(FileSlice(rel_path=rel_path, offset=offset, length=length))
            offset += length
        is_multi = True
    else:
        length = int(info[b"length"])
        files.append(FileSlice(rel_path=Path(name), offset=0, length=length))
        offset = length
        is_multi = False

    return TorrentMetadata(
        info_hash=info_hash,
        name=name,
        piece_length=piece_length,
        pieces=pieces,
        total_size=offset,
        files=files,
        is_multi_file=is_multi,
    )


def _decode_compact_peers(blob: bytes) -> list[tuple[str, int]]:
    peers: list[tuple[str, int]] = []
    for i in range(0, len(blob) - (len(blob) % 6), 6):
        ip = socket.inet_ntoa(blob[i : i + 4])
        port = struct.unpack("!H", blob[i + 4 : i + 6])[0]
        if port > 0:
            peers.append((ip, port))
    return peers


def _decode_compact_nodes(blob: bytes) -> list[tuple[str, int]]:
    nodes: list[tuple[str, int]] = []
    for i in range(0, len(blob) - (len(blob) % 26), 26):
        ip = socket.inet_ntoa(blob[i + 20 : i + 24])
        port = struct.unpack("!H", blob[i + 24 : i + 26])[0]
        if port > 0:
            nodes.append((ip, port))
    return nodes


async def announce_http_tracker_detail(
    tracker_url: str,
    info_hash: bytes,
    peer_id: bytes,
    port: int = 6881,
    left: int = 0,
    timeout: float = 5.0,
) -> tuple[list[tuple[str, int]], int, int]:
    """Query an HTTP/HTTPS BitTorrent tracker and return (peers, seeders, leechers)."""
    sep = "&" if "?" in tracker_url else "?"
    url = (
        f"{tracker_url}{sep}"
        f"info_hash={quote_from_bytes(info_hash)}"
        f"&peer_id={quote_from_bytes(peer_id)}"
        f"&port={port}&uploaded=0&downloaded=0&left={max(0, left)}&compact=1&numwant=200"
    )
    try:
        async with httpx.AsyncClient(timeout=timeout, follow_redirects=True) as client:
            resp = await client.get(url)
            resp.raise_for_status()
        decoded = bdecode(resp.content)
        if not isinstance(decoded, dict):
            return [], 0, 0
        seeders = int(decoded.get(b"complete") or 0)
        leechers = int(decoded.get(b"incomplete") or 0)
        raw_peers = decoded.get(b"peers")
        if isinstance(raw_peers, bytes):
            return _decode_compact_peers(raw_peers), max(0, seeders), max(0, leechers)
        if isinstance(raw_peers, list):
            out: list[tuple[str, int]] = []
            for p in raw_peers:
                if isinstance(p, dict) and b"ip" in p and b"port" in p:
                    out.append((p[b"ip"].decode("ascii", errors="ignore"), int(p[b"port"])))
            return out, max(0, seeders), max(0, leechers)
        return [], max(0, seeders), max(0, leechers)
    except Exception:
        return [], 0, 0


async def announce_http_tracker(
    tracker_url: str,
    info_hash: bytes,
    peer_id: bytes,
    port: int = 6881,
    left: int = 0,
    timeout: float = 5.0,
) -> list[tuple[str, int]]:
    """Query an HTTP/HTTPS BitTorrent tracker and return (ip, port) peers."""
    peers, _, _ = await announce_http_tracker_detail(
        tracker_url, info_hash, peer_id, port=port, left=left, timeout=timeout
    )
    return peers


class _UdpResponseProtocol(asyncio.DatagramProtocol):
    def __init__(self) -> None:
        self.queue: asyncio.Queue[tuple[bytes, tuple[str, int]]] = asyncio.Queue()

    def datagram_received(self, data: bytes, addr: tuple[str, int]) -> None:
        self.queue.put_nowait((data, addr))


async def announce_udp_tracker_detail(
    tracker_url: str,
    info_hash: bytes,
    peer_id: bytes,
    port: int = 6881,
    left: int = 0,
    timeout: float = 4.0,
) -> tuple[list[tuple[str, int]], int, int]:
    """Query a BEP 15 UDP tracker and return (peers, seeders, leechers)."""
    parsed = urlparse(tracker_url)
    host = parsed.hostname
    tracker_port = parsed.port or 80
    if not host:
        return [], 0, 0

    loop = asyncio.get_running_loop()
    transport = None
    try:
        transport, proto = await asyncio.wait_for(
            loop.create_datagram_endpoint(_UdpResponseProtocol, remote_addr=(host, tracker_port)),
            timeout=timeout,
        )
        tx_id = random.randint(0, 0x7FFFFFFF)
        connect_req = struct.pack("!QII", 0x41727101980, 0, tx_id)
        transport.sendto(connect_req)
        data, _ = await asyncio.wait_for(proto.queue.get(), timeout=timeout)
        if len(data) < 16:
            return [], 0, 0
        action, resp_tx, conn_id = struct.unpack("!IIQ", data[:16])
        if action != 0 or resp_tx != tx_id:
            return [], 0, 0

        tx_id2 = random.randint(0, 0x7FFFFFFF)
        key = random.randint(0, 0x7FFFFFFF)
        announce_req = struct.pack(
            "!QII20s20sQQQIIIiH",
            conn_id,
            1,
            tx_id2,
            info_hash,
            peer_id,
            0,
            max(0, left),
            0,
            2,
            0,
            key,
            200,
            port,
        )
        transport.sendto(announce_req)
        data2, _ = await asyncio.wait_for(proto.queue.get(), timeout=timeout)
        if len(data2) < 20:
            return [], 0, 0
        action2, resp_tx2, _interval, leechers, seeders = struct.unpack("!IIIII", data2[:20])
        if action2 != 1 or resp_tx2 != tx_id2:
            return [], 0, 0
        return _decode_compact_peers(data2[20:]), max(0, seeders), max(0, leechers)
    except Exception:
        return [], 0, 0
    finally:
        if transport is not None:
            transport.close()


async def announce_udp_tracker(
    tracker_url: str,
    info_hash: bytes,
    peer_id: bytes,
    port: int = 6881,
    left: int = 0,
    timeout: float = 4.0,
) -> list[tuple[str, int]]:
    """Query a BEP 15 UDP tracker and return (ip, port) peers."""
    peers, _, _ = await announce_udp_tracker_detail(
        tracker_url, info_hash, peer_id, port=port, left=left, timeout=timeout
    )
    return peers


async def discover_dht_peers(
    info_hash: bytes,
    *,
    max_peers: int = 40,
    timeout: float = 3.5,
) -> list[tuple[str, int]]:
    """Query Mainline DHT (BEP 5) bootstrap nodes for peers sharing info_hash."""
    node_id = os.urandom(20)
    loop = asyncio.get_running_loop()
    transport = None
    found_peers: list[tuple[str, int]] = []
    seen_peers: set[tuple[str, int]] = set()
    queried_nodes: set[tuple[str, int]] = set()
    candidate_nodes: list[tuple[str, int]] = []

    try:
        transport, proto = await loop.create_datagram_endpoint(
            _UdpResponseProtocol,
            local_addr=("0.0.0.0", 0),
        )
        for host, port in DHT_BOOTSTRAP_NODES:
            try:
                infos = await loop.getaddrinfo(host, port, family=socket.AF_INET, type=socket.SOCK_DGRAM)
                if infos:
                    candidate_nodes.append((infos[0][4][0], port))
            except Exception:
                continue

        async def _query_wave(nodes: list[tuple[str, int]]) -> list[tuple[str, int]]:
            next_nodes: list[tuple[str, int]] = []
            for addr in nodes:
                if addr in queried_nodes:
                    continue
                queried_nodes.add(addr)
                tx = os.urandom(2)
                payload = bencode(
                    {
                        b"t": tx,
                        b"y": b"q",
                        b"q": b"get_peers",
                        b"a": {b"id": node_id, b"info_hash": info_hash},
                    }
                )
                try:
                    transport.sendto(payload, addr)
                except Exception:
                    continue

            deadline = loop.time() + timeout
            while loop.time() < deadline and len(found_peers) < max_peers:
                remaining = max(0.05, deadline - loop.time())
                try:
                    raw, _ = await asyncio.wait_for(proto.queue.get(), timeout=remaining)
                    msg = bdecode(raw)
                except Exception:
                    break
                if not isinstance(msg, dict) or msg.get(b"y") != b"r":
                    continue
                r = msg.get(b"r")
                if not isinstance(r, dict):
                    continue
                values = r.get(b"values")
                if isinstance(values, list):
                    for item in values:
                        if isinstance(item, bytes) and len(item) == 6:
                            for p in _decode_compact_peers(item):
                                if p not in seen_peers:
                                    seen_peers.add(p)
                                    found_peers.append(p)
                nodes_blob = r.get(b"nodes")
                if isinstance(nodes_blob, bytes):
                    for n in _decode_compact_nodes(nodes_blob):
                        if n not in queried_nodes:
                            next_nodes.append(n)
            return next_nodes

        wave1 = candidate_nodes[:8]
        wave2 = await _query_wave(wave1)
        if len(found_peers) < max_peers and wave2:
            await _query_wave(wave2[:24])
    except Exception:
        pass
    finally:
        if transport is not None:
            transport.close()
    return found_peers[:max_peers]


async def discover_swarm(
    magnet: MagnetInfo, peer_id: bytes
) -> tuple[list[tuple[str, int]], int, int]:
    """Gather peers and swarm seeder/leecher counts from trackers and Mainline DHT."""
    tracker_tasks: list[Any] = []
    for tr in magnet.trackers[:16]:
        if tr.startswith("udp://"):
            tracker_tasks.append(announce_udp_tracker_detail(tr, magnet.info_hash, peer_id))
        elif tr.startswith(("http://", "https://")):
            tracker_tasks.append(announce_http_tracker_detail(tr, magnet.info_hash, peer_id))
    dht_task = discover_dht_peers(magnet.info_hash, max_peers=120)

    results = await asyncio.gather(*tracker_tasks, dht_task, return_exceptions=True)
    peers: list[tuple[str, int]] = []
    seen: set[tuple[str, int]] = set()
    max_seeders = 0
    max_leechers = 0

    for res in results[:-1]:
        if not isinstance(res, tuple) or len(res) != 3:
            continue
        batch, tr_seeders, tr_leechers = res
        max_seeders = max(max_seeders, int(tr_seeders or 0))
        max_leechers = max(max_leechers, int(tr_leechers or 0))
        for addr in batch:
            if addr not in seen:
                seen.add(addr)
                peers.append(addr)

    dht_res = results[-1]
    if isinstance(dht_res, list):
        for addr in dht_res:
            if addr not in seen:
                seen.add(addr)
                peers.append(addr)

    return peers, max_seeders, max_leechers


async def discover_peers(magnet: MagnetInfo, peer_id: bytes) -> list[tuple[str, int]]:
    """Gather peers from trackers and Mainline DHT concurrently."""
    peers, _, _ = await discover_swarm(magnet, peer_id)
    return peers


_ORIGINAL_DISCOVER_PEERS = discover_peers


def _atomic_write_bytes(path: Path, data: bytes) -> None:
    """Write bytes atomically via a temporary sibling file and os.replace."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(f"{path.suffix}.tmp")
    tmp.write_bytes(data)
    os.replace(tmp, path)


def _atomic_write_text(path: Path, content: str) -> None:
    """Write UTF-8 text atomically via a temporary sibling file and os.replace."""
    _atomic_write_bytes(path, content.encode("utf-8"))


def _safe_resume_key(external_id: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]", "_", external_id).strip("._") or "torrent"


def _iter_piece_file_overlaps(base_dir: Path, meta: TorrentMetadata, piece_idx: int, piece_len: int):
    """Yield (target_path, file_offset, piece_offset, overlap_len) for a piece."""
    piece_start = piece_idx * meta.piece_length
    piece_end = piece_start + piece_len
    for fslice in meta.files:
        f_start = fslice.offset
        f_end = f_start + fslice.length
        overlap_start = max(piece_start, f_start)
        overlap_end = min(piece_end, f_end)
        if overlap_start >= overlap_end:
            continue
        target = (
            (base_dir / meta.name / fslice.rel_path)
            if meta.is_multi_file
            else (base_dir / fslice.rel_path)
        )
        yield target, overlap_start - f_start, overlap_start - piece_start, overlap_end - overlap_start


def _write_piece_to_disk(base_dir: Path, meta: TorrentMetadata, piece_idx: int, data: bytes) -> Path:
    """Write verified piece bytes into the target file(s) and return root save path."""
    root_path = (base_dir / meta.name) if meta.is_multi_file else (base_dir / meta.files[0].rel_path)
    for target, file_offset, piece_offset, overlap_len in _iter_piece_file_overlaps(
        base_dir, meta, piece_idx, len(data)
    ):
        target.parent.mkdir(parents=True, exist_ok=True)
        mode = "r+b" if target.exists() else "w+b"
        with open(target, mode) as fh:
            fh.seek(file_offset)
            fh.write(data[piece_offset : piece_offset + overlap_len])
    return root_path


def _read_piece_from_disk(
    base_dir: Path,
    meta: TorrentMetadata,
    piece_idx: int,
    piece_len: int,
) -> bytes | None:
    """Read a piece from disk if all overlapping file slices exist and cover its byte range."""
    buf = bytearray(piece_len)
    covered = 0
    for target, file_offset, piece_offset, overlap_len in _iter_piece_file_overlaps(
        base_dir, meta, piece_idx, piece_len
    ):
        if not target.is_file():
            return None
        try:
            if target.stat().st_size < file_offset + overlap_len:
                return None
            with open(target, "rb") as fh:
                fh.seek(file_offset)
                chunk = fh.read(overlap_len)
        except OSError:
            return None
        if len(chunk) != overlap_len:
            return None
        buf[piece_offset : piece_offset + overlap_len] = chunk
        covered += overlap_len
    return bytes(buf) if covered == piece_len else None


class _TorrentDownloadJob:
    """Downloads metadata (BEP 9) and verified pieces (BEP 3) for a single magnet/torrent."""

    def __init__(
        self,
        *,
        external_id: str,
        url: str,
        category_dir: Path,
        on_update: Callable[[str, dict[str, Any]], None],
        resume_dir: Path | None = None,
        initial_progress: float = 0.0,
        initial_size_bytes: int = 0,
        initial_save_path: str | None = None,
    ) -> None:
        self.external_id = external_id
        self.url = url
        self.category_dir = category_dir
        self.on_update = on_update
        self.resume_dir = Path(resume_dir) if resume_dir is not None else (self.category_dir / ".resume")
        self.peer_id = b"-RN0100-" + os.urandom(12)
        self.meta: TorrentMetadata | None = None
        self.metadata_pieces: dict[int, bytes] = {}
        self.metadata_total_size: int | None = None
        self.completed_pieces: set[int] = set()
        self.in_flight_pieces: set[int] = set()
        self.downloaded_bytes = 0
        self.speed_bytes = 0
        self._window_bytes = 0
        self._window_start = time.monotonic()
        self._last_emit = 0.0
        self._last_resume_save = 0.0
        self._initial_progress = float(initial_progress or 0.0)
        self._initial_size_bytes = int(initial_size_bytes or 0)
        self.save_path: str | None = initial_save_path
        self.trackers: list[str] = []
        self.discovered_peers = 0
        self.active_peers = 0
        self.connected_peers = 0
        self.connected_seeders = 0
        self.tracker_seeders = 0
        self.tracker_leechers = 0
        self.good_peers: list[tuple[str, int]] = []
        self.status = "queued"
        self.error_message: str | None = None

    def _resume_paths(self) -> tuple[Path, Path]:
        key = _safe_resume_key(self.external_id)
        return self.resume_dir / f"{key}.info", self.resume_dir / f"{key}.json"

    def _compute_save_path(self) -> Path:
        assert self.meta is not None
        if self.meta.is_multi_file:
            return (self.category_dir / self.meta.name).resolve()
        return (self.category_dir / self.meta.files[0].rel_path).resolve()

    def _save_resume_info(self, raw_info: bytes) -> None:
        info_path, _ = self._resume_paths()
        _atomic_write_bytes(info_path, raw_info)

    def _save_resume_state(self) -> None:
        if self.meta is None and not self.trackers:
            return
        _, state_path = self._resume_paths()
        payload = {
            "completed_pieces": sorted(self.completed_pieces),
            "trackers": self.trackers,
        }
        _atomic_write_text(state_path, json.dumps(payload))

    def _load_saved_state(self) -> tuple[set[int], list[str]]:
        _, state_path = self._resume_paths()
        if not state_path.exists():
            return set(), []
        try:
            data = json.loads(state_path.read_text(encoding="utf-8"))
            if not isinstance(data, dict):
                return set(), []
            pieces = {int(i) for i in (data.get("completed_pieces") or [])}
            trackers = [str(t) for t in (data.get("trackers") or []) if isinstance(t, str)]
            return pieces, trackers
        except Exception:
            return set(), []

    def _restore_from_disk(self, expected_info_hash: bytes | None = None) -> None:
        info_path, _ = self._resume_paths()
        saved_pieces, saved_trackers = self._load_saved_state()
        if saved_trackers and not self.trackers:
            self.trackers = saved_trackers

        if self.meta is None and info_path.exists():
            try:
                raw_info = info_path.read_bytes()
                digest = hashlib.sha1(raw_info).digest()
                if expected_info_hash is None or digest == expected_info_hash:
                    self.meta = parse_info_dict(digest, raw_info)
                    self.save_path = str(self._compute_save_path())
            except Exception:
                self.meta = None

        if self.meta is None:
            return

        verified: set[int] = set()
        zero_hashes: dict[int, bytes] = {}
        for idx in range(len(self.meta.pieces)):
            plen = self._piece_length(idx)
            chunk = _read_piece_from_disk(self.category_dir, self.meta, idx, plen)
            if chunk is None:
                continue
            digest = hashlib.sha1(chunk).digest()
            if digest != self.meta.pieces[idx]:
                continue
            if idx not in saved_pieces:
                zhash = zero_hashes.get(plen)
                if zhash is None:
                    zhash = hashlib.sha1(b"\x00" * plen).digest()
                    zero_hashes[plen] = zhash
                if digest == zhash:
                    continue
            verified.add(idx)

        self.completed_pieces = verified
        self.downloaded_bytes = sum(self._piece_length(i) for i in verified)
        if verified:
            self._save_resume_state()

    def _emit(self, force: bool = False) -> None:
        now = time.monotonic()
        if not force and (now - self._last_emit) < 1.0:
            return
        elapsed = max(0.05, now - self._window_start)
        if elapsed >= 1.0 or force:
            self.speed_bytes = int(self._window_bytes / elapsed)
            self._window_bytes = 0
            self._window_start = now
        self._last_emit = now

        if self.meta is not None:
            total = self.meta.total_size
            progress = round((self.downloaded_bytes / total) * 100, 1) if total > 0 else 0.0
        else:
            total = self._initial_size_bytes
            progress = self._initial_progress

        if self.status == "completed":
            progress = 100.0
            self.speed_bytes = 0
        eta: int | None = None
        if self.status == "downloading" and total > 0 and self.speed_bytes > 0:
            eta = max(0, int((total - self.downloaded_bytes) / self.speed_bytes))

        total_pieces = len(self.meta.pieces) if self.meta is not None else 0
        completed_count = len(self.completed_pieces)
        effective_seeders = max(self.connected_seeders, self.tracker_seeders)
        if effective_seeders == 0 and self.connected_peers > 0:
            effective_seeders = self.connected_peers
        effective_leechers = max(
            self.tracker_leechers,
            max(0, self.discovered_peers - max(self.connected_peers, effective_seeders)),
        )

        if self.status == "completed" or self.connected_peers > 0 or self.tracker_seeders > 0:
            availability = 100.0
        elif total_pieces > 0:
            availability = round((completed_count / total_pieces) * 100, 1)
        else:
            availability = 0.0

        patch: dict[str, Any] = {
            "status": self.status,
            "progress": min(100.0, progress),
            "size_bytes": total,
            "downloaded_bytes": self.downloaded_bytes,
            "download_speed": self.speed_bytes,
            "eta_seconds": eta,
            "seeders": effective_seeders if self.status == "downloading" else 0,
            "leechers": effective_leechers if self.status == "downloading" else 0,
            "availability": availability,
            "pieces_completed": completed_count,
            "pieces_total": total_pieces,
            "error_message": self.error_message,
        }
        if self.save_path:
            patch["save_path"] = self.save_path
        self.on_update(self.external_id, patch)
        if self.meta is not None and (force or (now - self._last_resume_save) >= 10.0):
            self._last_resume_save = now
            self._save_resume_state()

    def _piece_length(self, piece_idx: int) -> int:
        assert self.meta is not None
        if piece_idx == len(self.meta.pieces) - 1:
            rem = self.meta.total_size - (piece_idx * self.meta.piece_length)
            return rem if rem > 0 else self.meta.piece_length
        return self.meta.piece_length

    def _try_assemble_metadata(self, info_hash: bytes) -> bool:
        if self.meta is not None or not self.metadata_total_size:
            return self.meta is not None
        num_pieces = (self.metadata_total_size + METADATA_PIECE_SIZE - 1) // METADATA_PIECE_SIZE
        if len(self.metadata_pieces) < num_pieces:
            return False
        raw = b"".join(self.metadata_pieces[i] for i in range(num_pieces))[: self.metadata_total_size]
        if hashlib.sha1(raw).digest() != info_hash:
            self.metadata_pieces.clear()
            return False
        self.meta = parse_info_dict(info_hash, raw)
        if any(is_suspicious_release_title(str(f.rel_path)) for f in self.meta.files):
            self.meta = None
            self.status = "failed"
            self.error_message = "Rejected torrent containing executable or disguised files"
            self._emit(force=True)
            return False
        self.save_path = str(self._compute_save_path())
        self._save_resume_info(raw)
        self._restore_from_disk(info_hash)
        if len(self.completed_pieces) >= len(self.meta.pieces):
            self.status = "completed"
            self.error_message = None
            self.speed_bytes = 0
        else:
            self.status = "downloading"
            self.error_message = None
        self._emit(force=True)
        return True

    async def _run_peer(
        self, addr: tuple[str, int], info_hash: bytes, sem: asyncio.Semaphore | None = None
    ) -> None:
        if sem is not None:
            async with sem:
                await self._run_peer_inner(addr, info_hash)
            return
        await self._run_peer_inner(addr, info_hash)

    async def _run_peer_inner(self, addr: tuple[str, int], info_hash: bytes) -> None:
        if self.status == "completed":
            return
        writer: asyncio.StreamWriter | None = None
        claimed_piece: int | None = None
        handshaken = False
        counted_seeder = False

        def _mark_seeder() -> None:
            nonlocal counted_seeder
            if not counted_seeder:
                counted_seeder = True
                self.connected_seeders += 1
                if addr not in self.good_peers:
                    self.good_peers.append(addr)
                    if len(self.good_peers) > 100:
                        self.good_peers.pop(0)

        try:
            reader, writer = await asyncio.wait_for(
                asyncio.open_connection(addr[0], addr[1]),
                timeout=3.5,
            )
            reserved = bytearray(8)
            reserved[5] |= 0x10  # BEP 10 Extension Protocol
            handshake = BT_PROTOCOL_HEADER + bytes(reserved) + info_hash + self.peer_id
            writer.write(handshake)
            await writer.drain()

            resp_hs = await asyncio.wait_for(reader.readexactly(68), timeout=5.0)
            if resp_hs[:20] != BT_PROTOCOL_HEADER or resp_hs[28:48] != info_hash:
                return
            handshaken = True
            self.connected_peers += 1
            peer_supports_ext = bool(resp_hs[25] & 0x10)

            if peer_supports_ext:
                ext_hs = bencode({b"m": {b"ut_metadata": 1}, b"v": b"Rendarr 0.1"})
                writer.write(struct.pack("!IBB", len(ext_hs) + 2, 20, 0) + ext_hs)
                await writer.drain()

            writer.write(struct.pack("!IB", 1, 2))  # interested
            await writer.drain()

            peer_choking = True
            peer_bitfield: set[int] = set()
            peer_ut_metadata: int | None = None
            meta_requested: set[int] = set()
            piece_buf: bytearray | None = None
            piece_received = 0
            in_flight_offsets: set[int] = set()
            next_offset = 0
            last_useful_at = time.monotonic()

            async def _send_meta_requests() -> None:
                if self.meta is not None or peer_ut_metadata is None:
                    return
                total_pieces = (
                    ((self.metadata_total_size or 0) + METADATA_PIECE_SIZE - 1) // METADATA_PIECE_SIZE
                ) or 1
                for mp in range(min(total_pieces, 16)):
                    if mp in self.metadata_pieces or mp in meta_requested:
                        continue
                    meta_requested.add(mp)
                    req = bencode({b"msg_type": 0, b"piece": mp})
                    writer.write(struct.pack("!IBB", len(req) + 2, 20, peer_ut_metadata) + req)
                await writer.drain()

            async def _pump_blocks() -> None:
                nonlocal claimed_piece, piece_buf, piece_received, next_offset
                if peer_choking or self.meta is None:
                    return
                if claimed_piece is None:
                    total_count = len(self.meta.pieces)
                    for idx in range(total_count):
                        if (
                            idx not in self.completed_pieces
                            and idx not in self.in_flight_pieces
                            and (not peer_bitfield or idx in peer_bitfield)
                        ):
                            claimed_piece = idx
                            self.in_flight_pieces.add(idx)
                            piece_buf = bytearray(self._piece_length(idx))
                            piece_received = 0
                            next_offset = 0
                            in_flight_offsets.clear()
                            break
                    if claimed_piece is None and (total_count - len(self.completed_pieces)) <= 4:
                        for idx in range(total_count):
                            if idx not in self.completed_pieces and (
                                not peer_bitfield or idx in peer_bitfield
                            ):
                                claimed_piece = idx
                                piece_buf = bytearray(self._piece_length(idx))
                                piece_received = 0
                                next_offset = 0
                                in_flight_offsets.clear()
                                break
                if claimed_piece is None or piece_buf is None:
                    return
                plen = len(piece_buf)
                while len(in_flight_offsets) < MAX_PIPELINED_BLOCKS and next_offset < plen:
                    blk_len = min(BLOCK_SIZE, plen - next_offset)
                    writer.write(
                        struct.pack("!IBIII", 13, 6, claimed_piece, next_offset, blk_len)
                    )
                    in_flight_offsets.add(next_offset)
                    next_offset += blk_len
                await writer.drain()

            while self.status != "completed":
                if self.meta is not None and len(self.completed_pieces) >= len(self.meta.pieces):
                    self.status = "completed"
                    self._emit(force=True)
                    return

                if self.meta is None:
                    await _send_meta_requests()
                else:
                    await _pump_blocks()

                if self.meta is not None:
                    idle_elapsed = time.monotonic() - last_useful_at
                    if peer_choking and idle_elapsed > 10.0:
                        return
                    if not peer_choking and claimed_piece is not None and idle_elapsed > 15.0:
                        return

                read_timeout = 10.0 if (self.meta is not None and peer_choking) else 15.0
                length_raw = await asyncio.wait_for(reader.readexactly(4), timeout=read_timeout)
                msg_len = struct.unpack("!I", length_raw)[0]
                if msg_len == 0:
                    continue
                if msg_len > 2_000_000:
                    return
                payload = await asyncio.wait_for(reader.readexactly(msg_len), timeout=15.0)
                msg_id = payload[0]
                body = payload[1:]

                if msg_id == 0:  # choke
                    peer_choking = True
                elif msg_id == 1:  # unchoke
                    peer_choking = False
                    last_useful_at = time.monotonic()
                    _mark_seeder()
                    await _pump_blocks()
                elif msg_id == 4 and len(body) == 4:  # have
                    idx = struct.unpack("!I", body)[0]
                    peer_bitfield.add(idx)
                    if self.meta is not None and len(peer_bitfield) >= len(self.meta.pieces):
                        _mark_seeder()
                elif msg_id == 5:  # bitfield
                    for byte_idx, byte_val in enumerate(body):
                        for bit in range(8):
                            if byte_val & (1 << (7 - bit)):
                                peer_bitfield.add(byte_idx * 8 + bit)
                    if self.meta is not None and len(peer_bitfield) >= len(self.meta.pieces):
                        _mark_seeder()
                elif msg_id == 7 and len(body) >= 8:  # piece
                    last_useful_at = time.monotonic()
                    _mark_seeder()
                    p_idx, begin = struct.unpack("!II", body[:8])
                    block = body[8:]
                    if claimed_piece == p_idx and piece_buf is not None and begin in in_flight_offsets:
                        in_flight_offsets.discard(begin)
                        end_pos = min(begin + len(block), len(piece_buf))
                        piece_buf[begin:end_pos] = block[: end_pos - begin]
                        piece_received += end_pos - begin
                        self._window_bytes += end_pos - begin
                        if piece_received >= len(piece_buf):
                            assert self.meta is not None
                            if hashlib.sha1(bytes(piece_buf)).digest() == self.meta.pieces[p_idx]:
                                if p_idx not in self.completed_pieces:
                                    self.save_path = str(
                                        _write_piece_to_disk(
                                            self.category_dir, self.meta, p_idx, bytes(piece_buf)
                                        ).resolve()
                                    )
                                    self.completed_pieces.add(p_idx)
                                    self.downloaded_bytes += len(piece_buf)
                                self.error_message = None
                                self.in_flight_pieces.discard(p_idx)
                                claimed_piece = None
                                piece_buf = None
                                if len(self.completed_pieces) >= len(self.meta.pieces):
                                    self.status = "completed"
                                    self._emit(force=True)
                                    return
                                self._emit(force=len(self.completed_pieces) == 1)
                            else:
                                self.in_flight_pieces.discard(p_idx)
                                claimed_piece = None
                                piece_buf = None
                        else:
                            self._emit()
                elif msg_id == 20 and body:  # extended
                    ext_id = body[0]
                    ext_payload = body[1:]
                    if ext_id == 0:
                        hs_dict = bdecode(ext_payload)
                        if isinstance(hs_dict, dict):
                            m_map = hs_dict.get(b"m") or {}
                            if isinstance(m_map, dict) and b"ut_metadata" in m_map:
                                peer_ut_metadata = int(m_map[b"ut_metadata"])
                            if b"metadata_size" in hs_dict and not self.metadata_total_size:
                                self.metadata_total_size = int(hs_dict[b"metadata_size"])
                            await _send_meta_requests()
                    elif ext_id == 1:  # peer reply to our ut_metadata id=1
                        last_useful_at = time.monotonic()
                        dict_val, next_idx = bdecode_with_span(ext_payload, 0)
                        if isinstance(dict_val, dict) and dict_val.get(b"msg_type") == 1:
                            p_num = int(dict_val[b"piece"])
                            if b"total_size" in dict_val and not self.metadata_total_size:
                                self.metadata_total_size = int(dict_val[b"total_size"])
                            self.metadata_pieces[p_num] = ext_payload[next_idx:]
                            if self._try_assemble_metadata(info_hash):
                                await _pump_blocks()
                            else:
                                await _send_meta_requests()
        except asyncio.CancelledError:
            raise
        except Exception:
            return
        finally:
            if handshaken:
                self.connected_peers = max(0, self.connected_peers - 1)
            if counted_seeder:
                self.connected_seeders = max(0, self.connected_seeders - 1)
            if claimed_piece is not None:
                self.in_flight_pieces.discard(claimed_piece)
            if writer is not None:
                writer.close()

    async def _load_http_torrent(self) -> MagnetInfo | None:
        if not self.url.startswith(("http://", "https://")):
            return None
        try:
            async with httpx.AsyncClient(timeout=15.0, follow_redirects=True) as client:
                resp = await client.get(self.url)
                resp.raise_for_status()
            torrent_dict = bdecode(resp.content)
            if not isinstance(torrent_dict, dict) or b"info" not in torrent_dict:
                return None
            raw_info = bencode(torrent_dict[b"info"])
            info_hash = hashlib.sha1(raw_info).digest()
            self.meta = parse_info_dict(info_hash, raw_info)
            self.save_path = str(self._compute_save_path())
            self._save_resume_info(raw_info)
            trackers: list[str] = []
            if isinstance(torrent_dict.get(b"announce"), bytes):
                trackers.append(torrent_dict[b"announce"].decode("utf-8", errors="ignore"))
            if isinstance(torrent_dict.get(b"announce-list"), list):
                for tier in torrent_dict[b"announce-list"]:
                    if isinstance(tier, list):
                        for item in tier:
                            if isinstance(item, bytes):
                                trackers.append(item.decode("utf-8", errors="ignore"))
            trackers.extend(DEFAULT_TRACKERS)
            self.trackers = list(dict.fromkeys(trackers))
            self._save_resume_state()
            return MagnetInfo(
                info_hash=info_hash,
                info_hash_hex=info_hash.hex().upper(),
                display_name=self.meta.name,
                trackers=self.trackers,
            )
        except Exception:
            return None

    async def run(self) -> None:
        """Run peer discovery, metadata exchange, and piece downloads until completion."""
        magnet = parse_magnet_uri(self.url)
        if not magnet and self.url.startswith(("http://", "https://")):
            magnet = await self._load_http_torrent()
            if not magnet:
                self._restore_from_disk()
                if self.meta is not None:
                    magnet = MagnetInfo(
                        info_hash=self.meta.info_hash,
                        info_hash_hex=self.meta.info_hash.hex().upper(),
                        display_name=self.meta.name,
                        trackers=list(dict.fromkeys([*self.trackers, *DEFAULT_TRACKERS])),
                    )
        if not magnet:
            self.status = "failed"
            self.error_message = "Built-in downloader requires a magnet link or valid .torrent URL"
            self._emit(force=True)
            return

        if not self.trackers:
            self.trackers = list(magnet.trackers)
        self._restore_from_disk(magnet.info_hash)

        if self.meta is not None and len(self.completed_pieces) >= len(self.meta.pieces):
            self.status = "completed"
            self.error_message = None
            self.speed_bytes = 0
            self._emit(force=True)
            return

        self.status = "downloading"
        if self.meta is not None and self.completed_pieces:
            self.error_message = (
                f"Resuming ({len(self.completed_pieces)}/{len(self.meta.pieces)} verified pieces)..."
            )
        else:
            self.error_message = "Searching trackers & DHT for peers..."
        self._emit(force=True)

        attempts = 0
        active_tasks: dict[tuple[str, int], asyncio.Task[None]] = {}
        peer_queue: list[tuple[str, int]] = []
        queued_set: set[tuple[str, int]] = set()
        last_discover = 0.0

        async def _discover() -> list[tuple[str, int]]:
            nonlocal attempts, last_discover
            attempts += 1
            last_discover = time.monotonic()
            if discover_peers is not _ORIGINAL_DISCOVER_PEERS:
                peers = await discover_peers(magnet, self.peer_id)
                tr_seeders, tr_leechers = 0, 0
            else:
                peers, tr_seeders, tr_leechers = await discover_swarm(magnet, self.peer_id)

            self.discovered_peers = max(self.discovered_peers, len(peers))
            if tr_seeders > 0 or tr_leechers > 0:
                self.tracker_seeders = tr_seeders
                self.tracker_leechers = tr_leechers
            return peers

        def _enqueue_peers(peers: list[tuple[str, int]]) -> None:
            fresh = [p for p in peers if p not in active_tasks and p not in queued_set]
            if len(fresh) > 1:
                random.shuffle(fresh)
            prioritized = [p for p in self.good_peers if p not in active_tasks and p not in queued_set]
            for p in [*prioritized, *fresh]:
                if p not in queued_set:
                    queued_set.add(p)
                    peer_queue.append(p)

        async def _tracked_peer(addr: tuple[str, int]) -> None:
            self.active_peers += 1
            try:
                await self._run_peer(addr, magnet.info_hash)
            finally:
                self.active_peers = max(0, self.active_peers - 1)

        try:
            while self.status != "completed":
                if not peer_queue and not active_tasks:
                    peers = await _discover()
                    if not peers:
                        self.active_peers = 0
                        self.error_message = (
                            "No active peers found from trackers or DHT yet; retrying..."
                            if attempts < 3
                            else "No peers found from public trackers or DHT"
                        )
                        self._emit(force=True)
                        await asyncio.sleep(5.0)
                        continue
                    _enqueue_peers(peers)
                    self.error_message = (
                        None if self.meta else f"Connecting to {len(peers)} peer(s) for metadata..."
                    )
                    self._emit(force=True)

                while len(active_tasks) < MAX_PEER_CONNECTIONS and peer_queue:
                    addr = peer_queue.pop(0)
                    queued_set.discard(addr)
                    if addr in active_tasks:
                        continue
                    active_tasks[addr] = asyncio.create_task(_tracked_peer(addr))

                if not active_tasks:
                    await asyncio.sleep(1.0)
                    continue

                done, _ = await asyncio.wait(
                    active_tasks.values(),
                    timeout=1.0,
                    return_when=asyncio.FIRST_COMPLETED,
                )
                for task in done:
                    dead_addr = next((a for a, t in active_tasks.items() if t is task), None)
                    if dead_addr is not None:
                        active_tasks.pop(dead_addr, None)
                    if not task.cancelled():
                        task.exception()

                self._emit()

                if self.status == "completed":
                    break

                now = time.monotonic()
                need_more = (
                    (
                        not peer_queue
                        and len(active_tasks) < (MAX_PEER_CONNECTIONS // 2)
                        and (now - last_discover) >= 10.0
                    )
                    or (
                        (now - last_discover) >= 25.0
                        and (self.connected_seeders < 16 or self.speed_bytes < 2_000_000)
                    )
                )
                if need_more:
                    more_peers = await _discover()
                    if more_peers:
                        _enqueue_peers(more_peers)
        except asyncio.CancelledError:
            self._save_resume_state()
            self._window_bytes = 0
            self.speed_bytes = 0
            self._emit(force=True)
            raise
        finally:
            for pt in active_tasks.values():
                if not pt.done():
                    pt.cancel()
            if active_tasks:
                await asyncio.gather(*active_tasks.values(), return_exceptions=True)


class BuiltinTorrentManager:
    """Coordinates active background torrent jobs for a data_dir."""

    def __init__(self, data_dir: Path) -> None:
        self.data_dir = Path(data_dir)
        self.downloads_dir = self.data_dir / "downloads"
        self.resume_dir = self.data_dir / "resume"
        self.state_path = self.data_dir / "builtin_torrents.json"
        self.lock_path = self.data_dir / ".torrent_manager.lock"
        self._lock_fh: Any | None = None
        self._tasks: dict[str, asyncio.Task[None]] = {}

    def _acquire_worker_lock(self) -> bool:
        """Ensure only one server process runs torrent jobs for this data_dir."""
        if self._lock_fh is not None:
            return True
        self.data_dir.mkdir(parents=True, exist_ok=True)
        fh = open(self.lock_path, "a+b")
        try:
            fh.seek(0, os.SEEK_END)
            if fh.tell() == 0:
                fh.write(b"1")
                fh.flush()
            fh.seek(0)
            if sys.platform == "win32":
                import msvcrt

                msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            self._lock_fh = fh
            return True
        except OSError:
            fh.close()
            return False

    def _release_worker_lock(self) -> None:
        fh = self._lock_fh
        if fh is None:
            return
        self._lock_fh = None
        try:
            fh.seek(0)
            if sys.platform == "win32":
                import msvcrt

                msvcrt.locking(fh.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                import fcntl

                fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
        except OSError:
            pass
        finally:
            try:
                fh.close()
            except OSError:
                pass

    def load_entries(self) -> list[dict[str, Any]]:
        if not self.state_path.exists():
            return []
        try:
            data = json.loads(self.state_path.read_text(encoding="utf-8"))
            return data if isinstance(data, list) else []
        except Exception:
            return []

    def save_entries(self, entries: list[dict[str, Any]]) -> None:
        self.data_dir.mkdir(parents=True, exist_ok=True)
        _atomic_write_text(self.state_path, json.dumps(entries, indent=2))

    def _update_entry(self, external_id: str, patch: dict[str, Any]) -> None:
        entries = self.load_entries()
        changed = False
        for entry in entries:
            if entry.get("external_id") == external_id:
                entry.update(patch)
                changed = True
                break
        if changed:
            self.save_entries(entries)

    def delete_resume_data(self, external_id: str) -> None:
        key = _safe_resume_key(external_id)
        for ext in (".info", ".json"):
            (self.resume_dir / f"{key}{ext}").unlink(missing_ok=True)

    def start_job_if_needed(self, entry: dict[str, Any]) -> None:
        ext_id = str(entry.get("external_id") or "")
        url = str(entry.get("url") or "")
        status = str(entry.get("status") or "queued")
        if not ext_id or not url or status not in {"queued", "downloading"}:
            return
        existing = self._tasks.get(ext_id)
        if existing and not existing.done():
            return
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return
        if not self._acquire_worker_lock():
            return

        category = str(entry.get("category") or "default")
        cat_dir = self.downloads_dir / category
        cat_dir.mkdir(parents=True, exist_ok=True)
        job = _TorrentDownloadJob(
            external_id=ext_id,
            url=url,
            category_dir=cat_dir,
            on_update=self._update_entry,
            resume_dir=self.resume_dir,
            initial_progress=float(entry.get("progress") or 0.0),
            initial_size_bytes=int(entry.get("size_bytes") or 0),
            initial_save_path=entry.get("save_path"),
        )
        task = loop.create_task(job.run())
        self._tasks[ext_id] = task
        task.add_done_callback(lambda _t, eid=ext_id: self._tasks.pop(eid, None))

    def ensure_all_started(self) -> None:
        for entry in self.load_entries():
            self.start_job_if_needed(entry)

    def cancel_job(self, external_id: str) -> None:
        task = self._tasks.pop(external_id, None)
        if task and not task.done():
            task.cancel()

    async def shutdown_all(self) -> None:
        tasks = list(self._tasks.values())
        self._tasks.clear()
        for t in tasks:
            if not t.done():
                t.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        self._release_worker_lock()


_MANAGERS: dict[Path, BuiltinTorrentManager] = {}


def get_builtin_manager(data_dir: Path) -> BuiltinTorrentManager:
    key = Path(data_dir).resolve()
    mgr = _MANAGERS.get(key)
    if mgr is None:
        mgr = BuiltinTorrentManager(key)
        _MANAGERS[key] = mgr
    return mgr
