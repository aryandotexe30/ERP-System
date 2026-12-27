"""A small QR code encoder (ISO/IEC 18004): byte mode, error correction level M, versions 1 to 10.

It is here so that a printed invoice needs neither an outside library nor the internet.
"""
from __future__ import annotations

from typing import List, Tuple

Grid = List[List[int]]

# version: (error correction bytes in each block, [(blocks, data bytes in each)])
BLOCKS = {
    1: (10, [(1, 16)]), 2: (16, [(1, 28)]), 3: (26, [(1, 44)]), 4: (18, [(2, 32)]), 5: (24, [(2, 43)]),
    6: (16, [(4, 27)]), 7: (18, [(4, 31)]), 8: (22, [(2, 38), (2, 39)]), 9: (22, [(3, 36), (2, 37)]), 10: (26, [(4, 43), (1, 44)]),
}
ALIGNMENT = {1: [], 2: [6, 18], 3: [6, 22], 4: [6, 26], 5: [6, 30], 6: [6, 34], 7: [6, 22, 38], 8: [6, 24, 42], 9: [6, 26, 46], 10: [6, 28, 50]}
MASKS = (
    lambda r, c: (r + c) % 2, lambda r, c: r % 2, lambda r, c: c % 3, lambda r, c: (r + c) % 3,
    lambda r, c: (r // 2 + c // 3) % 2, lambda r, c: r * c % 2 + r * c % 3,
    lambda r, c: (r * c % 2 + r * c % 3) % 2, lambda r, c: ((r + c) % 2 + r * c % 3) % 2,
)  # a square is flipped where its mask gives 0

EXP = [1] * 512
LOG = [0] * 256
for _i in range(1, 512):
    EXP[_i] = EXP[_i - 1] << 1 ^ (0x11D if EXP[_i - 1] & 0x80 else 0)
for _i in range(255):
    LOG[EXP[_i]] = _i


def data_bytes(version: int) -> int:
    return sum(count * size for count, size in BLOCKS[version][1])


def capacity(version: int) -> int:
    """The longest text, in bytes, that fits."""
    return data_bytes(version) - (2 if version < 10 else 3)


def _correction(data: List[int], size: int) -> List[int]:
    generator = [1]
    for i in range(size):
        grown = generator + [0]
        for j, term in enumerate(generator):
            grown[j + 1] ^= EXP[LOG[term] + i]
        generator = grown
    rest = data + [0] * size
    for i in range(len(data)):
        lead = rest[i]
        if lead:
            for j, term in enumerate(generator):
                rest[i + j] ^= EXP[LOG[lead] + LOG[term]]
    return rest[len(data):]


def _codewords(text: bytes, version: int) -> List[int]:
    length_bits = 8 if version < 10 else 16
    bits = "0100" + format(len(text), f"0{length_bits}b") + "".join(format(b, "08b") for b in text) + "0000"
    room = data_bytes(version)
    data = [int(bits[i:i + 8], 2) for i in range(0, len(bits), 8)]
    data += [(0xEC, 0x11)[i % 2] for i in range(room - len(data))]
    correction_size, groups = BLOCKS[version]
    blocks, start = [], 0
    for count, size in groups:
        for _ in range(count):
            blocks.append(data[start:start + size])
            start += size
    checks = [_correction(b, correction_size) for b in blocks]
    longest = max(len(b) for b in blocks)
    return [b[i] for i in range(longest) for b in blocks if i < len(b)] + [c[i] for i in range(correction_size) for c in checks]


def _remainder(value: int, generator: int, bits: int) -> int:
    value <<= bits
    while value.bit_length() > bits:
        value ^= generator << (value.bit_length() - bits - 1)
    return value


def _frame(version: int) -> Tuple[Grid, List[List[bool]]]:
    """The fixed patterns, and which squares they take. Places for format information are taken but left white."""
    size = version * 4 + 17
    grid = [[0] * size for _ in range(size)]
    taken = [[False] * size for _ in range(size)]

    def put(r: int, c: int, dark: int) -> None:
        if 0 <= r < size and 0 <= c < size:
            grid[r][c], taken[r][c] = dark, True

    for i in range(size):
        put(6, i, 1 - i % 2)
        put(i, 6, 1 - i % 2)
    for top, left in ((0, 0), (0, size - 7), (size - 7, 0)):
        for r in range(-1, 8):
            for c in range(-1, 8):
                ring = max(abs(r - 3), abs(c - 3))
                put(top + r, left + c, int(ring not in (2, 4)))
    spots = ALIGNMENT[version]
    for r0 in spots:
        for c0 in spots:
            if (r0, c0) not in ((6, 6), (6, spots[-1]), (spots[-1], 6)):
                for r in range(-2, 3):
                    for c in range(-2, 3):
                        put(r0 + r, c0 + c, int(max(abs(r), abs(c)) != 1))
    for i in range(9):
        for r, c in ((8, i), (i, 8)):
            if not taken[r][c]:
                put(r, c, 0)
    for i in range(8):
        put(8, size - 1 - i, 0)
        put(size - 1 - i, 8, 0)
    put(size - 8, 8, 1)
    if version >= 7:
        info = version << 12 | _remainder(version, 0x1F25, 12)
        for i in range(18):
            put(size - 11 + i % 3, i // 3, info >> i & 1)
            put(i // 3, size - 11 + i % 3, info >> i & 1)
    return grid, taken


def _write_format(grid: Grid, mask: int) -> None:
    size = len(grid)
    info = (mask << 10 | _remainder(mask, 0x537, 10)) ^ 0x5412  # level M is 00
    near = [(0, 8), (1, 8), (2, 8), (3, 8), (4, 8), (5, 8), (7, 8), (8, 8), (8, 7), (8, 5), (8, 4), (8, 3), (8, 2), (8, 1), (8, 0)]
    far = [(8, size - 1 - i) for i in range(8)] + [(size - 7 + i, 8) for i in range(7)]
    for i in range(15):
        for r, c in (near[i], far[i]):
            grid[r][c] = info >> i & 1


def _penalty(grid: Grid) -> int:
    size = len(grid)
    score = 0
    lines = ["".join(map(str, row)) for row in grid] + ["".join(map(str, col)) for col in zip(*grid)]
    for line in lines:
        run = 1
        for i in range(1, size + 1):
            if i < size and line[i] == line[i - 1]:
                run += 1
                continue
            score += run - 2 if run >= 5 else 0
            run = 1
        for i in range(size - 10):
            score += 40 * (line[i:i + 11] in ("10111010000", "00001011101"))
    score += 3 * sum(grid[r][c] == grid[r][c + 1] == grid[r + 1][c] == grid[r + 1][c + 1] for r in range(size - 1) for c in range(size - 1))
    dark = sum(map(sum, grid))
    return score + 10 * int(abs(dark * 20 - size * size * 10) / (size * size))


def encode(text: str) -> Grid:
    """The QR code as rows of 0 (white) and 1 (black), without the white border it needs around it."""
    raw = text.encode("utf-8")
    version = next((v for v in BLOCKS if capacity(v) >= len(raw)), None)
    if version is None:
        raise ValueError("The text is too long for a QR code")
    base, taken = _frame(version)
    size = len(base)
    bits = "".join(format(b, "08b") for b in _codewords(raw, version))
    path = []
    right, upward = size - 1, True
    while right > 0:
        if right == 6:
            right -= 1
        for r in range(size - 1, -1, -1) if upward else range(size):
            path += [(r, c) for c in (right, right - 1) if not taken[r][c]]
        right, upward = right - 2, not upward
    best: Tuple[int, Grid] = (-1, [])
    for number, mask in enumerate(MASKS):
        grid = [row[:] for row in base]
        for i, (r, c) in enumerate(path):
            grid[r][c] = (int(bits[i]) if i < len(bits) else 0) ^ int(mask(r, c) == 0)
        _write_format(grid, number)
        score = _penalty(grid)
        if best[0] < 0 or score < best[0]:
            best = (score, grid)
    return best[1]
