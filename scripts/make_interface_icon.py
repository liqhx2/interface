"""Generate assets/interface.png and assets/interface.ico (stdlib only).

The mark is Interface's own: a dark rounded tile, a teal window glyph, and a
coral status light.
"""
from __future__ import annotations

import struct
import zlib
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "assets"
SIZES = (16, 24, 32, 48, 64, 128, 256)

TILE = (18, 16, 24, 255)       # #121018, the Interface window background
TEAL = (45, 212, 191, 255)     # window frame
BODY = (28, 24, 40, 255)
INK = (231, 229, 239, 255)
CORAL = (251, 113, 133, 255)   # the kill-switch light


def _png(w: int, h: int, pixels: list[tuple[int, int, int, int]]) -> bytes:
    def chunk(tag: bytes, data: bytes) -> bytes:
        crc = zlib.crc32(tag + data) & 0xFFFFFFFF
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", crc)

    raw = bytearray()
    for y in range(h):
        raw.append(0)
        for x in range(w):
            raw.extend(pixels[y * w + x])
    ihdr = struct.pack(">IIBBBBB", w, h, 8, 6, 0, 0, 0)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(b"IDAT", zlib.compress(bytes(raw), 9)) + chunk(b"IEND", b"")


def _lerp(a, b, t):
    return tuple(int(a[i] + (b[i] - a[i]) * t) for i in range(4))


def _inside_round_rect(nx: float, ny: float, left: float, top: float, right: float, bottom: float, rad: float) -> bool:
    if nx < left or nx > right or ny < top or ny > bottom:
        return False
    if nx < left + rad and ny < top + rad:
        dx, dy = nx - (left + rad), ny - (top + rad)
        return dx * dx + dy * dy <= rad * rad
    if nx > right - rad and ny < top + rad:
        dx, dy = nx - (right - rad), ny - (top + rad)
        return dx * dx + dy * dy <= rad * rad
    if nx < left + rad and ny > bottom - rad:
        dx, dy = nx - (left + rad), ny - (bottom - rad)
        return dx * dx + dy * dy <= rad * rad
    if nx > right - rad and ny > bottom - rad:
        dx, dy = nx - (right - rad), ny - (bottom - rad)
        return dx * dx + dy * dy <= rad * rad
    return True


def _dot(nx: float, ny: float, cx: float, cy: float, r: float) -> bool:
    dx, dy = nx - cx, ny - cy
    return dx * dx + dy * dy <= r * r


def _layer(nx: float, ny: float) -> tuple[int, int, int, int] | None:
    """Return the topmost opaque color at a unit coordinate, or None."""
    if not _inside_round_rect(nx, ny, 0.06, 0.06, 0.94, 0.94, 0.20):
        return None
    # Coral status light, top-right, drawn over the tile.
    if _dot(nx, ny, 0.74, 0.30, 0.055):
        return CORAL
    if _dot(nx, ny, 0.74, 0.30, 0.085):
        return _lerp(TEAL, CORAL, 0.45)
    # Window frame, then the body inset from it.
    if _inside_round_rect(nx, ny, 0.22, 0.24, 0.78, 0.78, 0.08):
        if not _inside_round_rect(nx, ny, 0.255, 0.275, 0.745, 0.745, 0.055):
            return TEAL
        # Title bar.
        if ny < 0.40:
            return TEAL
        # The I: a bar with short serifs, centered in the body.
        in_bar = 0.46 <= nx <= 0.54 and 0.48 <= ny <= 0.70
        in_serif = 0.40 <= nx <= 0.60 and (0.48 <= ny <= 0.53 or 0.65 <= ny <= 0.70)
        if in_bar or in_serif:
            return INK
        return BODY
    return TILE


def _draw(size: int) -> list[tuple[int, int, int, int]]:
    pixels: list[tuple[int, int, int, int]] = []
    samples = ((0.25, 0.25), (0.25, 0.75), (0.75, 0.25), (0.75, 0.75))
    for y in range(size):
        for x in range(size):
            acc = [0, 0, 0, 0]
            hits = 0
            for ox, oy in samples:
                col = _layer((x + ox) / size, (y + oy) / size)
                if col is None:
                    continue
                hits += 1
                for i in range(4):
                    acc[i] += col[i]
            if hits == 0:
                pixels.append((0, 0, 0, 0))
            else:
                pixels.append(tuple(int(v / hits) for v in acc))
    return pixels


def _ico(pngs: list[tuple[int, bytes]]) -> bytes:
    count = len(pngs)
    header = struct.pack("<HHH", 0, 1, count)
    offset = 6 + 16 * count
    entries = b""
    payload = b""
    for size, data in pngs:
        w = 0 if size >= 256 else size
        h = 0 if size >= 256 else size
        entries += struct.pack("<BBBBHHII", w, h, 0, 0, 1, 32, len(data), offset)
        payload += data
        offset += len(data)
    return header + entries + payload


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    pngs = [(size, _png(size, size, _draw(size))) for size in SIZES]
    (OUT / "interface.png").write_bytes(pngs[-1][1])
    (OUT / "interface.ico").write_bytes(_ico(pngs))
    print(f"wrote {OUT / 'interface.png'} and {OUT / 'interface.ico'} ({len(SIZES)} sizes)")


if __name__ == "__main__":
    main()
