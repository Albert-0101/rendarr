"""Zero-dependency pure-Python QR Code SVG generator and LAN URL discovery."""

from __future__ import annotations

import html
import ipaddress
import socket
from typing import Final

# QR Code Level L (1-block for V1..V5, 2-block for V6): (size, data_cw, ecc_per_block, blocks, align_centers)
_VERSION_SPECS: Final[dict[int, tuple[int, int, int, int, tuple[int, ...]]]] = {
    1: (21, 19, 7, 1, ()),
    2: (25, 34, 10, 1, (6, 18)),
    3: (29, 55, 15, 1, (6, 22)),
    4: (33, 80, 20, 1, (6, 26)),
    5: (37, 108, 26, 1, (6, 30)),
    6: (41, 136, 18, 2, (6, 34)),
}

# Precomputed format info strings for ECC Level L (01) and masks 0..7 (15 bits, MSB first)
_FORMAT_INFO_L: Final[tuple[int, ...]] = (
    0x77C4,
    0x72F3,
    0x7DAA,
    0x789D,
    0x662F,
    0x6318,
    0x6C41,
    0x6976,
)


def _gf_mul(x: int, y: int) -> int:
    """Multiply two bytes in GF(256) with primitive polynomial 0x11D."""
    r = 0
    while y:
        if y & 1:
            r ^= x
        x <<= 1
        if x & 0x100:
            x ^= 0x11D
        y >>= 1
    return r


def _rs_generator_poly(degree: int) -> list[int]:
    """Build Reed-Solomon generator polynomial of given degree."""
    poly = [1]
    root = 1
    for _ in range(degree):
        nxt = [0] * (len(poly) + 1)
        for i, coeff in enumerate(poly):
            nxt[i] ^= coeff
            nxt[i + 1] ^= _gf_mul(coeff, root)
        poly = nxt
        root = _gf_mul(root, 2)
    return poly


def _rs_remainder(data: list[int], ecc_len: int) -> list[int]:
    """Compute Reed-Solomon ECC remainder bytes for data."""
    gen = _rs_generator_poly(ecc_len)
    res = [0] * ecc_len
    for b in data:
        factor = b ^ res[0]
        res = res[1:] + [0]
        for i in range(ecc_len):
            res[i] ^= _gf_mul(gen[i + 1], factor)
    return res


def _encode_data_bits(payload: bytes) -> tuple[int, list[int]]:
    """Choose smallest QR version (1..6, Level L) and encode payload in Byte mode."""
    length = len(payload)
    chosen_version = None
    for ver, (_, data_cw, _, _, _) in _VERSION_SPECS.items():
        # 4-bit mode (0100) + 8-bit char count + 8*length bits + up to 4-bit terminator
        if 4 + 8 + 8 * length <= data_cw * 8:
            chosen_version = ver
            break
    if chosen_version is None:
        raise ValueError("Payload too long for QR versions 1-6")

    _, data_cw, ecc_per_block, blocks, _ = _VERSION_SPECS[chosen_version]
    bits: list[int] = []

    def push_bits(val: int, count: int) -> None:
        for shift in range(count - 1, -1, -1):
            bits.append((val >> shift) & 1)

    push_bits(0b0100, 4)  # Byte mode
    push_bits(length, 8)
    for byte in payload:
        push_bits(byte, 8)

    total_data_bits = data_cw * 8
    terminator = min(4, total_data_bits - len(bits))
    push_bits(0, terminator)
    while len(bits) % 8 != 0:
        bits.append(0)

    pad_bytes = (0xEC, 0x11)
    pad_idx = 0
    while len(bits) < total_data_bits:
        push_bits(pad_bytes[pad_idx % 2], 8)
        pad_idx += 1

    codewords = [
        int("".join(str(b) for b in bits[i : i + 8]), 2) for i in range(0, len(bits), 8)
    ]

    block_size = data_cw // blocks
    data_blocks = [codewords[i * block_size : (i + 1) * block_size] for i in range(blocks)]
    ecc_blocks = [_rs_remainder(blk, ecc_per_block) for blk in data_blocks]

    interleaved: list[int] = []
    for i in range(block_size):
        for blk in data_blocks:
            interleaved.append(blk[i])
    for i in range(ecc_per_block):
        for ecc in ecc_blocks:
            interleaved.append(ecc[i])

    return chosen_version, interleaved


def _build_matrix(version: int, codewords: list[int]) -> list[list[int]]:
    """Build and mask the QR matrix, returning 0/1 module values."""
    size, _, _, _, align_centers = _VERSION_SPECS[version]
    grid: list[list[int | None]] = [[None] * size for _ in range(size)]
    is_func: list[list[bool]] = [[False] * size for _ in range(size)]

    def set_func(r: int, c: int, val: int) -> None:
        grid[r][c] = val
        is_func[r][c] = True

    def place_finder(top: int, left: int) -> None:
        for dr in range(-1, 8):
            for dc in range(-1, 8):
                r, c = top + dr, left + dc
                if not (0 <= r < size and 0 <= c < size):
                    continue
                if 0 <= dr <= 6 and 0 <= dc <= 6:
                    on = dr in (0, 6) or dc in (0, 6) or (2 <= dr <= 4 and 2 <= dc <= 4)
                    set_func(r, c, 1 if on else 0)
                else:
                    set_func(r, c, 0)

    place_finder(0, 0)
    place_finder(0, size - 7)
    place_finder(size - 7, 0)

    # Timing patterns
    for i in range(8, size - 8):
        bit = 1 if i % 2 == 0 else 0
        set_func(6, i, bit)
        set_func(i, 6, bit)

    # Alignment patterns
    for cr in align_centers:
        for cc in align_centers:
            if is_func[cr][cc]:
                continue
            for dr in range(-2, 3):
                for dc in range(-2, 3):
                    on = max(abs(dr), abs(dc)) != 1
                    set_func(cr + dr, cc + dc, 1 if on else 0)

    # Dark module + reserve format info cells
    set_func(size - 8, 8, 1)
    for i in range(9):
        if not is_func[8][i]:
            set_func(8, i, 0)
        if not is_func[i][8]:
            set_func(i, 8, 0)
    for i in range(size - 8, size):
        if not is_func[8][i]:
            set_func(8, i, 0)
    for i in range(size - 7, size):
        if not is_func[i][8]:
            set_func(i, 8, 0)

    # Place data bits in zigzag
    data_bits: list[int] = []
    for cw in codewords:
        for shift in range(7, -1, -1):
            data_bits.append((cw >> shift) & 1)

    bit_idx = 0
    col = size - 1
    upward = True
    while col > 0:
        if col == 6:
            col -= 1
        rows = range(size - 1, -1, -1) if upward else range(size)
        for r in rows:
            for c in (col, col - 1):
                if not is_func[r][c]:
                    grid[r][c] = data_bits[bit_idx] if bit_idx < len(data_bits) else 0
                    bit_idx += 1
        upward = not upward
        col -= 2

    def mask_cond(mask: int, r: int, c: int) -> bool:
        if mask == 0:
            return (r + c) % 2 == 0
        if mask == 1:
            return r % 2 == 0
        if mask == 2:
            return c % 3 == 0
        if mask == 3:
            return (r + c) % 3 == 0
        if mask == 4:
            return (r // 2 + c // 3) % 2 == 0
        if mask == 5:
            return (r * c) % 2 + (r * c) % 3 == 0
        if mask == 6:
            return ((r * c) % 2 + (r * c) % 3) % 2 == 0
        return ((r + c) % 2 + (r * c) % 3) % 2 == 0

    def apply_mask(mask: int) -> list[list[int]]:
        mat = [
            [
                (grid[r][c] ^ (1 if (not is_func[r][c] and mask_cond(mask, r, c)) else 0))  # type: ignore[operator]
                for c in range(size)
            ]
            for r in range(size)
        ]
        fmt = _FORMAT_INFO_L[mask]
        for i in range(15):
            bit = (fmt >> (14 - i)) & 1
            # Top-left horizontal & vertical
            if i < 6:
                mat[8][i] = bit
            elif i < 8:
                mat[8][i + 1] = bit
            else:
                mat[14 - i][8] = bit

            if i < 7:
                mat[size - 1 - i][8] = bit
            else:
                mat[8][size - 15 + i] = bit
        return mat

    def penalty(mat: list[list[int]]) -> int:
        score = 0
        for line in mat + [[mat[r][c] for r in range(size)] for c in range(size)]:
            run = 1
            for i in range(1, size):
                if line[i] == line[i - 1]:
                    run += 1
                else:
                    if run >= 5:
                        score += 3 + (run - 5)
                    run = 1
            if run >= 5:
                score += 3 + (run - 5)
        for r in range(size - 1):
            for c in range(size - 1):
                v = mat[r][c]
                if v == mat[r][c + 1] == mat[r + 1][c] == mat[r + 1][c + 1]:
                    score += 3
        return score

    best_mat = min((apply_mask(m) for m in range(8)), key=penalty)
    return best_mat


def render_qr_svg(text: str, *, quiet_zone: int = 2) -> str:
    """Render a crisp, self-contained SVG QR code for the given text."""
    version, codewords = _encode_data_bits(text.encode("utf-8"))
    matrix = _build_matrix(version, codewords)
    n = len(matrix)
    vb = n + quiet_zone * 2
    rects: list[str] = []
    for r, row in enumerate(matrix):
        for c, val in enumerate(row):
            if val:
                rects.append(f'<rect x="{c + quiet_zone}" y="{r + quiet_zone}" width="1" height="1"/>')
    safe_label = html.escape(text, quote=True)
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {vb} {vb}" '
        f'shape-rendering="crispEdges" role="img" aria-label="QR code for {safe_label}">'
        f'<rect width="{vb}" height="{vb}" fill="#ffffff"/>'
        f'<g fill="#0b0c0e">{"".join(rects)}</g>'
        f"</svg>"
    )


def get_lan_ipv4_addresses() -> list[str]:
    """Return non-loopback local IPv4 addresses sorted with primary route first."""
    candidates: list[str] = []

    # Primary outbound interface IP (no packets sent for UDP connect)
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            sock.settimeout(0.2)
            sock.connect(("192.0.2.1", 80))
            primary = sock.getsockname()[0]
            if primary and not primary.startswith("127."):
                candidates.append(primary)
    except OSError:
        pass

    try:
        hostname = socket.gethostname()
        for info in socket.getaddrinfo(hostname, None, socket.AF_INET, socket.SOCK_STREAM):
            ip = str(info[4][0])
            try:
                addr = ipaddress.IPv4Address(ip)
            except ValueError:
                continue
            if addr.is_loopback or addr.is_link_local or addr.is_unspecified:
                continue
            if ip not in candidates:
                candidates.append(ip)
    except OSError:
        pass

    return candidates


def get_mobile_access_info(
    *,
    port: int,
    scheme: str = "http",
    request_host: str | None = None,
    bind_host: str = "0.0.0.0",
) -> dict[str, object]:
    """Build LAN URLs and QR SVG for opening Rendarr on Android/mobile."""
    ips = get_lan_ipv4_addresses()
    default_port = 80 if scheme == "http" else 443
    port_suffix = "" if port == default_port else f":{port}"

    lan_urls: list[str] = []
    if request_host and request_host not in ("127.0.0.1", "localhost", "::1", "testserver"):
        lan_urls.append(f"{scheme}://{request_host}{port_suffix}")

    for ip in ips:
        url = f"http://{ip}:{port}" if port != 80 else f"http://{ip}"
        if url not in lan_urls:
            lan_urls.append(url)

    recommended_url = lan_urls[0] if lan_urls else f"{scheme}://localhost{port_suffix}"
    qr_svg = render_qr_svg(recommended_url)

    return {
        "recommended_url": recommended_url,
        "lan_urls": lan_urls,
        "qr_svg": qr_svg,
        "bind_host": bind_host,
        "localhost_only": bind_host in ("127.0.0.1", "localhost", "::1"),
        "is_https": scheme == "https",
    }
