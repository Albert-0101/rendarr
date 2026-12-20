"""Tests for pure-Python BitTorrent engine (bencode, magnet parsing, metadata & piece download)."""

from __future__ import annotations

import asyncio
import hashlib
import struct
from pathlib import Path

import pytest

from rendarr.services.torrent_engine import (
    BT_PROTOCOL_HEADER,
    _TorrentDownloadJob,
    bdecode,
    bdecode_with_span,
    bencode,
    parse_info_dict,
    parse_magnet_uri,
)


def test_bencode_roundtrip_and_magnet_parsing():
    payload = {b"announce": b"http://tracker.local/announce", b"num": 42, b"list": [b"a", 1]}
    encoded = bencode(payload)
    assert bdecode(encoded) == payload

    raw_hash = hashlib.sha1(b"sample").digest()
    hex_hash = raw_hash.hex().upper()
    magnet = parse_magnet_uri(f"magnet:?xt=urn:btih:{hex_hash}&dn=Sample+Movie")
    assert magnet is not None
    assert magnet.info_hash == raw_hash
    assert magnet.info_hash_hex == hex_hash
    assert magnet.display_name == "Sample Movie"
    assert len(magnet.trackers) >= 1


@pytest.mark.asyncio
async def test_torrent_download_job_fetches_metadata_and_verifies_pieces(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    file_bytes = b"RENTARR-TORRENT-TEST-PAYLOAD-" * 1000  # ~29 KB
    piece_len = 16384
    pieces = [
        hashlib.sha1(file_bytes[i : i + piece_len]).digest()
        for i in range(0, len(file_bytes), piece_len)
    ]
    raw_info = bencode(
        {
            b"name": b"Test.Movie.2026.1080p.mkv",
            b"piece length": piece_len,
            b"length": len(file_bytes),
            b"pieces": b"".join(pieces),
        }
    )
    info_hash = hashlib.sha1(raw_info).digest()
    meta = parse_info_dict(info_hash, raw_info)
    assert meta.total_size == len(file_bytes)
    assert len(meta.pieces) == 2

    async def handle_peer(reader: asyncio.StreamReader, writer: asyncio.StreamWriter):
        try:
            hs = await reader.readexactly(68)
            assert hs[:20] == BT_PROTOCOL_HEADER
            assert hs[28:48] == info_hash

            reserved = bytearray(8)
            reserved[5] |= 0x10
            writer.write(BT_PROTOCOL_HEADER + bytes(reserved) + info_hash + b"-TESTPEER00000000000")

            ext_hs = bencode({b"m": {b"ut_metadata": 2}, b"metadata_size": len(raw_info)})
            writer.write(struct.pack("!IBB", len(ext_hs) + 2, 20, 0) + ext_hs)
            writer.write(struct.pack("!IB", 1, 1))  # unchoke
            writer.write(struct.pack("!IBB", 2, 5, 0xC0))  # bitfield for 2 pieces
            await writer.drain()

            while True:
                raw_len = await reader.readexactly(4)
                msg_len = struct.unpack("!I", raw_len)[0]
                if msg_len == 0:
                    continue
                payload = await reader.readexactly(msg_len)
                msg_id = payload[0]
                body = payload[1:]
                if msg_id == 20 and body[0] == 2:  # ut_metadata request
                    req, _ = bdecode_with_span(body[1:], 0)
                    p_num = int(req[b"piece"])
                    chunk = raw_info[p_num * 16384 : (p_num + 1) * 16384]
                    reply = bencode({b"msg_type": 1, b"piece": p_num, b"total_size": len(raw_info)}) + chunk
                    writer.write(struct.pack("!IBB", len(reply) + 2, 20, 1) + reply)
                    await writer.drain()
                elif msg_id == 6 and len(body) == 12:  # request block
                    p_idx, begin, length = struct.unpack("!III", body)
                    start = p_idx * piece_len + begin
                    block = file_bytes[start : start + length]
                    msg = struct.pack("!IBII", len(block) + 9, 7, p_idx, begin) + block
                    writer.write(msg)
                    await writer.drain()
        except Exception:
            pass
        finally:
            writer.close()

    server = await asyncio.start_server(handle_peer, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]

    async def fake_discover_peers(_magnet, _peer_id):
        return [("127.0.0.1", port)]

    monkeypatch.setattr("rendarr.services.torrent_engine.discover_peers", fake_discover_peers)

    updates: list[dict] = []

    def on_update(_ext_id: str, patch: dict) -> None:
        updates.append(dict(patch))

    job = _TorrentDownloadJob(
        external_id=info_hash.hex().upper(),
        url=f"magnet:?xt=urn:btih:{info_hash.hex().upper()}&dn=Test.Movie",
        category_dir=tmp_path,
        on_update=on_update,
    )

    try:
        await asyncio.wait_for(job.run(), timeout=5.0)
    finally:
        server.close()
        await server.wait_closed()

    assert job.status == "completed"
    downloaded_file = tmp_path / "Test.Movie.2026.1080p.mkv"
    assert downloaded_file.exists()
    assert downloaded_file.read_bytes() == file_bytes
    assert updates[-1]["status"] == "completed"
    assert updates[-1]["progress"] == 100.0
    assert updates[-1]["size_bytes"] == len(file_bytes)


@pytest.mark.asyncio
async def test_builtin_manager_auto_resumes_after_close_and_skips_completed_pieces(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    from rendarr.models import DownloadClient
    from rendarr.services.download_client import BuiltinTorrentClient
    from rendarr.services.torrent_engine import BuiltinTorrentManager

    file_bytes = b"AUTO-RESUME-TEST-PAYLOAD-0123456" * 1024  # 32 KB -> 2 pieces of 16 KB
    piece_len = 16384
    pieces = [
        hashlib.sha1(file_bytes[i : i + piece_len]).digest()
        for i in range(0, len(file_bytes), piece_len)
    ]
    raw_info = bencode(
        {
            b"name": b"Resume.Movie.2026.1080p.mkv",
            b"piece length": piece_len,
            b"length": len(file_bytes),
            b"pieces": b"".join(pieces),
        }
    )
    info_hash = hashlib.sha1(raw_info).digest()
    ext_id = info_hash.hex().upper()
    magnet_url = f"magnet:?xt=urn:btih:{ext_id}&dn=Resume.Movie"

    requested_pieces_phase1: list[int] = []
    requested_pieces_phase2: list[int] = []
    phase = {"num": 1}
    piece0_written = asyncio.Event()

    async def handle_peer(reader: asyncio.StreamReader, writer: asyncio.StreamWriter):
        try:
            await reader.readexactly(68)
            reserved = bytearray(8)
            reserved[5] |= 0x10
            writer.write(BT_PROTOCOL_HEADER + bytes(reserved) + info_hash + b"-RESUMEPEER000000000")
            ext_hs = bencode({b"m": {b"ut_metadata": 2}, b"metadata_size": len(raw_info)})
            writer.write(struct.pack("!IBB", len(ext_hs) + 2, 20, 0) + ext_hs)
            writer.write(struct.pack("!IB", 1, 1))  # unchoke
            writer.write(struct.pack("!IBB", 2, 5, 0xC0))  # 2 pieces
            await writer.drain()

            while True:
                raw_len = await reader.readexactly(4)
                msg_len = struct.unpack("!I", raw_len)[0]
                if msg_len == 0:
                    continue
                payload = await reader.readexactly(msg_len)
                msg_id = payload[0]
                body = payload[1:]
                if msg_id == 20 and body[0] == 2:
                    req, _ = bdecode_with_span(body[1:], 0)
                    p_num = int(req[b"piece"])
                    chunk = raw_info[p_num * 16384 : (p_num + 1) * 16384]
                    reply = bencode({b"msg_type": 1, b"piece": p_num, b"total_size": len(raw_info)}) + chunk
                    writer.write(struct.pack("!IBB", len(reply) + 2, 20, 1) + reply)
                    await writer.drain()
                elif msg_id == 6 and len(body) == 12:
                    p_idx, begin, length = struct.unpack("!III", body)
                    if phase["num"] == 1:
                        requested_pieces_phase1.append(p_idx)
                        if p_idx == 1:
                            # Simulate app closing after piece 0 completes, before piece 1 is served
                            piece0_written.set()
                            await asyncio.sleep(5)
                            return
                    else:
                        requested_pieces_phase2.append(p_idx)
                    start = p_idx * piece_len + begin
                    block = file_bytes[start : start + length]
                    msg = struct.pack("!IBII", len(block) + 9, 7, p_idx, begin) + block
                    writer.write(msg)
                    await writer.drain()
        except Exception:
            pass
        finally:
            writer.close()

    server = await asyncio.start_server(handle_peer, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]

    async def fake_discover_peers(_magnet, _peer_id):
        return [("127.0.0.1", port)]

    monkeypatch.setattr("rendarr.services.torrent_engine.discover_peers", fake_discover_peers)

    data_dir = tmp_path / "data"
    mgr1 = BuiltinTorrentManager(data_dir)
    monkeypatch.setattr("rendarr.services.download_client.get_builtin_manager", lambda _d=None: mgr1)

    cfg = DownloadClient(name="Built-in", client_type="builtin", host="localhost", port=6881)
    client1 = BuiltinTorrentClient(cfg, data_dir=data_dir)

    try:
        await client1.add_torrent(magnet_url, category="rendarr-movies")
        await asyncio.wait_for(piece0_written.wait(), timeout=5.0)
        # Wait briefly until entry records 50% progress for piece 0
        for _ in range(40):
            entries = mgr1.load_entries()
            if entries and entries[0]["progress"] >= 50.0:
                break
            await asyncio.sleep(0.05)
        assert mgr1.load_entries()[0]["progress"] >= 50.0
        assert mgr1.load_entries()[0]["status"] == "downloading"

        # Simulate closing Rendarr mid-download
        await mgr1.shutdown_all()

        # Simulate reopening Rendarr with a brand new BuiltinTorrentManager instance
        phase["num"] = 2
        mgr2 = BuiltinTorrentManager(data_dir)
        mgr2.ensure_all_started()
        assert mgr2.load_entries()[0]["progress"] >= 50.0

        # Wait for auto-resumed download to complete
        for _ in range(80):
            entries = mgr2.load_entries()
            if entries and entries[0]["status"] == "completed":
                break
            await asyncio.sleep(0.05)

        entries = mgr2.load_entries()
        assert entries[0]["status"] == "completed"
        assert entries[0]["progress"] == 100.0
        # Piece 0 was already verified on disk and must NOT be re-requested after reopen
        assert 0 not in requested_pieces_phase2
        assert 1 in requested_pieces_phase2

        out_file = data_dir / "downloads" / "rendarr-movies" / "Resume.Movie.2026.1080p.mkv"
        assert out_file.exists()
        assert out_file.read_bytes() == file_bytes
        await mgr2.shutdown_all()
    finally:
        server.close()
        await server.wait_closed()


@pytest.mark.asyncio
async def test_resume_recovers_verified_pieces_from_disk_even_without_json_state(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    from rendarr.services.torrent_engine import BuiltinTorrentManager

    file_bytes = b"CRASH-RECOVERY-BYTES-9876543210!" * 1024  # 32 KB -> 2 pieces
    piece_len = 16384
    pieces = [
        hashlib.sha1(file_bytes[i : i + piece_len]).digest()
        for i in range(0, len(file_bytes), piece_len)
    ]
    raw_info = bencode(
        {
            b"name": b"Crash.Movie.mkv",
            b"piece length": piece_len,
            b"length": len(file_bytes),
            b"pieces": b"".join(pieces),
        }
    )
    info_hash = hashlib.sha1(raw_info).digest()
    ext_id = info_hash.hex().upper()

    data_dir = tmp_path / "data"
    cat_dir = data_dir / "downloads" / "rendarr-movies"
    cat_dir.mkdir(parents=True, exist_ok=True)
    # Write piece 0 directly to disk, leaving piece 1 missing, and NO .json resume file
    (cat_dir / "Crash.Movie.mkv").write_bytes(file_bytes[:piece_len])
    resume_dir = data_dir / "resume"
    resume_dir.mkdir(parents=True, exist_ok=True)
    (resume_dir / f"{ext_id}.info").write_bytes(raw_info)

    requested: list[int] = []

    async def handle_peer(reader: asyncio.StreamReader, writer: asyncio.StreamWriter):
        try:
            await reader.readexactly(68)
            writer.write(BT_PROTOCOL_HEADER + (b"\x00" * 8) + info_hash + b"-CRASHPEER0000000000")
            writer.write(struct.pack("!IB", 1, 1))
            writer.write(struct.pack("!IBB", 2, 5, 0xC0))
            await writer.drain()
            while True:
                raw_len = await reader.readexactly(4)
                msg_len = struct.unpack("!I", raw_len)[0]
                if msg_len == 0:
                    continue
                payload = await reader.readexactly(msg_len)
                if payload[0] == 6 and len(payload) == 13:
                    p_idx, begin, length = struct.unpack("!III", payload[1:])
                    requested.append(p_idx)
                    start = p_idx * piece_len + begin
                    block = file_bytes[start : start + length]
                    writer.write(struct.pack("!IBII", len(block) + 9, 7, p_idx, begin) + block)
                    await writer.drain()
        except Exception:
            pass
        finally:
            writer.close()

    server = await asyncio.start_server(handle_peer, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]

    async def fake_discover_peers(_magnet, _peer_id):
        return [("127.0.0.1", port)]

    monkeypatch.setattr("rendarr.services.torrent_engine.discover_peers", fake_discover_peers)

    mgr = BuiltinTorrentManager(data_dir)
    mgr.save_entries(
        [
            {
                "external_id": ext_id,
                "title": "Crash.Movie",
                "url": f"magnet:?xt=urn:btih:{ext_id}&dn=Crash.Movie",
                "category": "rendarr-movies",
                "status": "downloading",
                "progress": 0.0,
                "size_bytes": 0,
                "eta_seconds": None,
                "download_speed": 0,
                "save_path": str(cat_dir / "Crash.Movie.mkv"),
                "error_message": None,
            }
        ]
    )
    try:
        mgr.ensure_all_started()
        for _ in range(80):
            entries = mgr.load_entries()
            if entries and entries[0]["status"] == "completed":
                break
            await asyncio.sleep(0.05)
        assert mgr.load_entries()[0]["status"] == "completed"
        assert requested == [1]
        assert (cat_dir / "Crash.Movie.mkv").read_bytes() == file_bytes
        await mgr.shutdown_all()
    finally:
        server.close()
        await server.wait_closed()


@pytest.mark.asyncio
async def test_discover_swarm_preserves_tracker_seeders_and_tries_beyond_24_peers(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    import socket

    import httpx

    from rendarr.services import torrent_engine

    file_bytes = b"BEYOND-24-PEERS-SWARM-PAYLOAD---" * 512  # 16 KB -> 1 piece
    piece_len = 16384
    raw_info = bencode(
        {
            b"name": b"Swarm.Movie.mkv",
            b"piece length": piece_len,
            b"length": len(file_bytes),
            b"pieces": hashlib.sha1(file_bytes).digest(),
        }
    )
    info_hash = hashlib.sha1(raw_info).digest()
    ext_id = info_hash.hex().upper()

    # Verify HTTP tracker detail parses complete/incomplete counts
    def handler(request: httpx.Request) -> httpx.Response:
        compact = socket.inet_aton("127.0.0.1") + struct.pack("!H", 59999)
        body = bencode({b"complete": 67, b"incomplete": 14, b"peers": compact})
        return httpx.Response(200, content=body)

    orig_client = httpx.AsyncClient
    transport = httpx.MockTransport(handler)
    monkeypatch.setattr(
        httpx,
        "AsyncClient",
        lambda *args, **kwargs: orig_client(*args, **{**kwargs, "transport": transport}),
    )

    peers, seeders, leechers = await torrent_engine.announce_http_tracker_detail(
        "https://tracker.example/announce",
        info_hash,
        b"-RN0100-012345678901",
    )
    assert peers == [("127.0.0.1", 59999)]
    assert seeders == 67
    assert leechers == 14

    # Verify _TorrentDownloadJob keeps tracker seeders and reaches a working seeder past index 24
    async def handle_peer(reader: asyncio.StreamReader, writer: asyncio.StreamWriter):
        try:
            await reader.readexactly(68)
            reserved = bytearray(8)
            reserved[5] |= 0x10
            writer.write(BT_PROTOCOL_HEADER + bytes(reserved) + info_hash + b"-SWARMPEER0000000000")
            ext_hs = bencode({b"m": {b"ut_metadata": 2}, b"metadata_size": len(raw_info)})
            writer.write(struct.pack("!IBB", len(ext_hs) + 2, 20, 0) + ext_hs)
            writer.write(struct.pack("!IB", 1, 1))
            writer.write(struct.pack("!IBB", 2, 5, 0x80))
            await writer.drain()
            while True:
                raw_len = await reader.readexactly(4)
                msg_len = struct.unpack("!I", raw_len)[0]
                if msg_len == 0:
                    continue
                payload = await reader.readexactly(msg_len)
                if payload[0] == 20 and payload[1] == 2:
                    req, _ = bdecode_with_span(payload[2:], 0)
                    p_num = int(req[b"piece"])
                    reply = (
                        bencode({b"msg_type": 1, b"piece": p_num, b"total_size": len(raw_info)})
                        + raw_info
                    )
                    writer.write(struct.pack("!IBB", len(reply) + 2, 20, 1) + reply)
                    await writer.drain()
                elif payload[0] == 6 and len(payload) == 13:
                    p_idx, begin, length = struct.unpack("!III", payload[1:])
                    block = file_bytes[begin : begin + length]
                    writer.write(struct.pack("!IBII", len(block) + 9, 7, p_idx, begin) + block)
                    await writer.drain()
        except Exception:
            pass
        finally:
            writer.close()

    server = await asyncio.start_server(handle_peer, "127.0.0.1", 0)
    working_port = server.sockets[0].getsockname()[1]

    # Bind and close an unused local socket to get guaranteed dead ports without waiting on public IPs
    dead_ports: list[int] = []
    for _ in range(30):
        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        s.bind(("127.0.0.1", 0))
        dead_ports.append(s.getsockname()[1])
        s.close()

    async def fake_discover_swarm(_magnet, _peer_id):
        return [*[("127.0.0.1", p) for p in dead_ports], ("127.0.0.1", working_port)], 67, 14

    monkeypatch.setattr(torrent_engine, "discover_swarm", fake_discover_swarm)
    monkeypatch.setattr(torrent_engine.random, "shuffle", lambda seq: None)

    updates: list[dict] = []
    job = _TorrentDownloadJob(
        external_id=ext_id,
        url=f"magnet:?xt=urn:btih:{ext_id}&dn=Swarm.Movie",
        category_dir=tmp_path,
        on_update=lambda _eid, patch: updates.append(dict(patch)),
    )
    try:
        await asyncio.wait_for(job.run(), timeout=8.0)
    finally:
        server.close()
        await server.wait_closed()

    assert job.status == "completed"
    assert (tmp_path / "Swarm.Movie.mkv").read_bytes() == file_bytes
    downloading_updates = [u for u in updates if u.get("status") == "downloading"]
    assert any(u.get("seeders") == 67 and u.get("leechers") == 14 for u in downloading_updates)


@pytest.mark.asyncio
async def test_builtin_manager_worker_lock_prevents_duplicate_jobs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    from rendarr.services.torrent_engine import BuiltinTorrentManager

    data_dir = tmp_path / "data"
    mgr1 = BuiltinTorrentManager(data_dir)
    mgr2 = BuiltinTorrentManager(data_dir)

    started: list[int] = []

    async def fake_run(self) -> None:
        started.append(1)
        await asyncio.sleep(5.0)

    monkeypatch.setattr("rendarr.services.torrent_engine._TorrentDownloadJob.run", fake_run)

    entry = {
        "external_id": "ABCDEF1234567890ABCDEF1234567890ABCDEF12",
        "title": "Test.Movie",
        "url": "magnet:?xt=urn:btih:ABCDEF1234567890ABCDEF1234567890ABCDEF12",
        "category": "rendarr-movies",
        "status": "downloading",
        "progress": 10.0,
        "size_bytes": 1000,
    }
    mgr1.save_entries([entry])
    try:
        mgr1.ensure_all_started()
        assert len(mgr1._tasks) == 1

        # Second manager sharing the same data_dir must not spawn a competing download job
        mgr2.ensure_all_started()
        assert len(mgr2._tasks) == 0

        await mgr1.shutdown_all()
        # Once first manager releases its lock, second manager can take over cleanly
        mgr2.ensure_all_started()
        assert len(mgr2._tasks) == 1
    finally:
        await mgr1.shutdown_all()
        await mgr2.shutdown_all()
