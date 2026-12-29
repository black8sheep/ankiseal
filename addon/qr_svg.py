"""Pure-stdlib ISO/IEC 18004 QR Code encoder (Byte mode, ECC Level M, Versions 1–6).

Handles URLs up to 106 UTF-8 bytes with zero external dependencies.
Exposes:
  - encode_qr_matrix(data: str) -> list[list[bool]]  (True = dark module)
  - qr_svg(data: str, border: int = 4) -> str
"""

from __future__ import annotations

from typing import List, Tuple

# GF(256) with primitive polynomial 0x11d
_GF_EXP = [0] * 512
_GF_LOG = [0] * 256
_x = 1
for _i in range(255):
    _GF_EXP[_i] = _x
    _GF_LOG[_x] = _i
    _x <<= 1
    if _x & 0x100:
        _x ^= 0x11D
for _i in range(255, 512):
    _GF_EXP[_i] = _GF_EXP[_i - 255]


def _gf_mul(a: int, b: int) -> int:
    if a == 0 or b == 0:
        return 0
    return _GF_EXP[_GF_LOG[a] + _GF_LOG[b]]


def _rs_gen_poly(degree: int) -> List[int]:
    g = [1]
    for i in range(degree):
        ng = [0] * (len(g) + 1)
        root = _GF_EXP[i]
        for j, coef in enumerate(g):
            ng[j] ^= coef
            ng[j + 1] ^= _gf_mul(coef, root)
        g = ng
    return g


def _rs_remainder(data: List[int], ec_len: int) -> List[int]:
    gen = _rs_gen_poly(ec_len)
    buf = list(data) + [0] * ec_len
    for i in range(len(data)):
        coef = buf[i]
        if coef != 0:
            for j in range(1, len(gen)):
                buf[i + j] ^= _gf_mul(gen[j], coef)
    return buf[len(data) :]


# Version specs for ECC Level M: (version, data_codewords, ec_per_block, num_blocks, alignment_centers)
_VERSION_SPECS_M: List[Tuple[int, int, int, int, Tuple[int, ...]]] = [
    (1, 16, 10, 1, ()),
    (2, 28, 16, 1, (6, 18)),
    (3, 44, 26, 1, (6, 22)),
    (4, 64, 18, 2, (6, 26)),
    (5, 86, 24, 2, (6, 30)),
    (6, 108, 16, 4, (6, 34)),
]


def _pick_version(byte_len: int) -> Tuple[int, int, int, int, Tuple[int, ...]]:
    for spec in _VERSION_SPECS_M:
        _, data_cw, _, _, _ = spec
        # Byte mode header: 4 bits mode + 8 bits len (for versions 1-9) + 8*byte_len + up to 4 terminator bits
        needed_bits = 4 + 8 + 8 * byte_len
        if needed_bits <= data_cw * 8:
            return spec
    raise ValueError(f"QR payload too long ({byte_len} bytes; max 106).")


def _build_codewords(payload: bytes, spec: Tuple[int, int, int, int, Tuple[int, ...]]) -> List[int]:
    _, data_cw, ec_per_block, num_blocks, _ = spec
    bits: List[int] = []

    def push(val: int, width: int) -> None:
        for i in range(width - 1, -1, -1):
            bits.append((val >> i) & 1)

    push(0b0100, 4)  # Byte mode
    push(len(payload), 8)
    for b in payload:
        push(b, 8)

    total_bits = data_cw * 8
    term = min(4, total_bits - len(bits))
    push(0, term)
    while len(bits) % 8 != 0:
        bits.append(0)

    data_bytes = []
    for i in range(0, len(bits), 8):
        v = 0
        for j in range(8):
            v = (v << 1) | bits[i + j]
        data_bytes.append(v)

    pad_idx = 0
    while len(data_bytes) < data_cw:
        data_bytes.append(0xEC if pad_idx % 2 == 0 else 0x11)
        pad_idx += 1

    # Split into equal blocks (Versions 1-6 ECC-M all divide evenly!)
    block_size = data_cw // num_blocks
    data_blocks = [data_bytes[i * block_size : (i + 1) * block_size] for i in range(num_blocks)]
    ec_blocks = [_rs_remainder(blk, ec_per_block) for blk in data_blocks]

    interleaved: List[int] = []
    for i in range(block_size):
        for blk in data_blocks:
            interleaved.append(blk[i])
    for i in range(ec_per_block):
        for ec in ec_blocks:
            interleaved.append(ec[i])
    return interleaved


def _format_bits_m(mask: int) -> int:
    # ECC M indicator = 0b00
    data = (0b00 << 3) | (mask & 0b111)
    rem = data << 10
    gen = 0b10100110111
    for i in range(14, 9, -1):
        if rem & (1 << i):
            rem ^= gen << (i - 10)
    return ((data << 10) | rem) ^ 0b101010000010010


def _mask_fn(mask: int, r: int, c: int) -> bool:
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


def _penalty(m: List[List[bool]]) -> int:
    n = len(m)
    score = 0

    # Rule 1: runs of 5+ same color in rows and columns
    for r in range(n):
        run = 1
        for c in range(1, n):
            if m[r][c] == m[r][c - 1]:
                run += 1
            else:
                if run >= 5:
                    score += run - 2
                run = 1
        if run >= 5:
            score += run - 2

    for c in range(n):
        run = 1
        for r in range(1, n):
            if m[r][c] == m[r - 1][c]:
                run += 1
            else:
                if run >= 5:
                    score += run - 2
                run = 1
        if run >= 5:
            score += run - 2

    # Rule 2: 2x2 blocks
    for r in range(n - 1):
        for c in range(n - 1):
            v = m[r][c]
            if m[r][c + 1] == v and m[r + 1][c] == v and m[r + 1][c + 1] == v:
                score += 3

    # Rule 3: finder-like pattern
    p1 = (True, False, True, True, True, False, True, False, False, False, False)
    p2 = (False, False, False, False, True, False, True, True, True, False, True)
    for r in range(n):
        row = m[r]
        for c in range(n - 10):
            seg = tuple(row[c : c + 11])
            if seg == p1 or seg == p2:
                score += 40
    for c in range(n):
        for r in range(n - 10):
            seg = tuple(m[r + k][c] for k in range(11))
            if seg == p1 or seg == p2:
                score += 40

    # Rule 4: dark ratio
    dark = sum(1 for r in range(n) for c in range(n) if m[r][c])
    pct = (dark * 100) / (n * n)
    score += int(abs(pct - 50) / 5) * 10
    return score


def _place_format_bits(m: List[List[bool]], mask: int) -> None:
    n = len(m)
    bits = _format_bits_m(mask)

    def b(i: int) -> bool:
        return bool((bits >> i) & 1)

    # Around top-left finder
    for i in range(6):
        m[8][i] = b(14 - i)
    m[8][7] = b(8)
    m[8][8] = b(7)
    m[7][8] = b(6)
    for i in range(6):
        m[5 - i][8] = b(5 - i)

    # Bottom-left and top-right
    for i in range(7):
        m[n - 1 - i][8] = b(14 - i)
    for i in range(8):
        m[8][n - 8 + i] = b(7 - i)


def encode_qr_matrix(text: str) -> List[List[bool]]:
    """Return a square matrix of booleans (True = dark module) for `text`."""
    payload = text.encode("utf-8")
    spec = _pick_version(len(payload))
    version, _, _, _, align = spec
    size = 17 + 4 * version
    codewords = _build_codewords(payload, spec)

    base: List[List[bool]] = [[False] * size for _ in range(size)]
    reserved: List[List[bool]] = [[False] * size for _ in range(size)]

    def set_mod(r: int, c: int, val: bool) -> None:
        base[r][c] = val
        reserved[r][c] = True

    def place_finder(top: int, left: int) -> None:
        for dr in range(-1, 8):
            for dc in range(-1, 8):
                r, c = top + dr, left + dc
                if 0 <= r < size and 0 <= c < size:
                    if 0 <= dr <= 6 and 0 <= dc <= 6:
                        dark = (
                            dr in (0, 6)
                            or dc in (0, 6)
                            or (2 <= dr <= 4 and 2 <= dc <= 4)
                        )
                        set_mod(r, c, dark)
                    else:
                        set_mod(r, c, False)

    place_finder(0, 0)
    place_finder(0, size - 7)
    place_finder(size - 7, 0)

    # Timing patterns
    for i in range(8, size - 8):
        set_mod(6, i, i % 2 == 0)
        set_mod(i, 6, i % 2 == 0)

    # Alignment patterns
    for ar in align:
        for ac in align:
            if reserved[ar][ac]:
                continue
            for dr in range(-2, 3):
                for dc in range(-2, 3):
                    dark = max(abs(dr), abs(dc)) in (0, 2)
                    set_mod(ar + dr, ac + dc, dark)

    # Reserve format info strips
    for i in range(9):
        reserved[8][i] = True
        reserved[i][8] = True
    for i in range(8):
        reserved[8][size - 1 - i] = True
    for i in range(7):
        reserved[size - 1 - i][8] = True
    # Dark module
    set_mod(size - 8, 8, True)

    # Zig-zag data bit placement
    data_bits: List[bool] = []
    for cw in codewords:
        for i in range(7, -1, -1):
            data_bits.append(bool((cw >> i) & 1))

    idx = 0
    up = True
    col = size - 1
    while col > 0:
        if col == 6:
            col -= 1
        rows = range(size - 1, -1, -1) if up else range(size)
        for r in rows:
            for dc in (0, -1):
                c = col + dc
                if not reserved[r][c]:
                    val = data_bits[idx] if idx < len(data_bits) else False
                    base[r][c] = val
                    idx += 1
        up = not up
        col -= 2

    # Choose lowest-penalty mask
    best_matrix = None
    best_score = None
    for mask in range(8):
        cand = [row[:] for row in base]
        for r in range(size):
            for c in range(size):
                if not reserved[r][c] and _mask_fn(mask, r, c):
                    cand[r][c] = not cand[r][c]
        _place_format_bits(cand, mask)
        sc = _penalty(cand)
        if best_score is None or sc < best_score:
            best_score = sc
            best_matrix = cand

    assert best_matrix is not None
    return best_matrix


def qr_svg(text: str, border: int = 4) -> str:
    """Render a crisp standalone SVG QR code with white quiet zone."""
    matrix = encode_qr_matrix(text)
    n = len(matrix)
    total = n + border * 2
    rects = [
        f'<rect width="{total}" height="{total}" fill="#ffffff"/>',
    ]
    for r in range(n):
        for c in range(n):
            if matrix[r][c]:
                rects.append(f'<rect x="{c + border}" y="{r + border}" width="1" height="1" fill="#0f172a"/>')
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {total} {total}" '
        f'shape-rendering="crispEdges">'
        + "".join(rects)
        + "</svg>"
    )
