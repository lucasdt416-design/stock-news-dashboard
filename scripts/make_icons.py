"""Draw the app icons in pipeline/icons/ from the same mark as the site's favicon.

The PNGs are committed, so this only needs running if the mark changes:

    python scripts/make_icons.py

It needs nothing beyond Python itself: the mark is a dark square with a white pulse line, drawn
with 4x4 supersampling and written as plain PNG.
"""

import math
import os
import struct
import zlib

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(os.path.dirname(HERE), "pipeline", "icons")

BACKGROUND = (0x1D, 0x1D, 0x1F)
LINE = (0xFF, 0xFF, 0xFF)
# The favicon's path on a 32-unit square: M6 19 h6 l3 -9 l3 13 l2 -4 h6
POINTS = [(6, 19), (12, 19), (15, 10), (18, 23), (20, 19), (26, 19)]
STROKE = 2.0


def _distance(px, py, a, b):
    (ax, ay), (bx, by) = a, b
    dx, dy = bx - ax, by - ay
    t = max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / (dx * dx + dy * dy)))
    return math.hypot(px - (ax + t * dx), py - (ay + t * dy))


def draw(size, scale=1.0, rounded=False):
    """RGBA rows. scale shrinks the line toward the middle (maskable icons keep a safe margin);
    rounded cuts the corners as the favicon does, for places that don't round icons themselves."""
    samples = 4
    rows = []
    unit = size / 32.0
    centre = 16.0
    segments = list(zip(POINTS, POINTS[1:]))
    for y in range(size):
        row = bytearray()
        for x in range(size):
            ink = inside = 0
            for sy in range(samples):
                for sx in range(samples):
                    ux = (x + (sx + 0.5) / samples) / unit
                    uy = (y + (sy + 0.5) / samples) / unit
                    if rounded:
                        cx, cy = min(max(ux, 8), 24), min(max(uy, 8), 24)
                        if math.hypot(ux - cx, uy - cy) > 8:
                            continue
                    inside += 1
                    # Undo the scaling so the line is tested in the favicon's own units.
                    lx, ly = centre + (ux - centre) / scale, centre + (uy - centre) / scale
                    if min(_distance(lx, ly, a, b) for a, b in segments) <= STROKE / 2:
                        ink += 1
            total = samples * samples
            share = ink / inside if inside else 0.0
            colour = [round(BACKGROUND[i] + (LINE[i] - BACKGROUND[i]) * share) for i in range(3)]
            row += bytes(colour + [round(255 * inside / total)])
        rows.append(bytes(row))
    return rows


def png(rows, size):
    raw = b"".join(b"\x00" + r for r in rows)

    def chunk(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)

    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", size, size, 8, 6, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw, 9)) + chunk(b"IEND", b""))


def main():
    os.makedirs(OUT, exist_ok=True)
    icons = {
        "icon-192.png": (192, 1.0, True),
        "icon-512.png": (512, 1.0, True),
        # Android crops maskable icons to its own shape, so the mark stays inside the middle 80%.
        "icon-maskable-512.png": (512, 0.75, False),
        # iOS rounds the corners itself and shows transparency as black.
        "apple-touch-icon.png": (180, 0.9, False),
    }
    for name, (size, scale, rounded) in icons.items():
        with open(os.path.join(OUT, name), "wb") as f:
            f.write(png(draw(size, scale, rounded), size))
        print("wrote", name)


if __name__ == "__main__":
    main()
