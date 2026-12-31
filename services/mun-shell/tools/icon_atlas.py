#!/usr/bin/env python3
"""Build the interface's icon atlas from the SVG sources in icons/.

Every icon is one colour, so the atlas keeps coverage only: an 8-bit grey
PNG (images/stage/icons.png) the shell tints as it draws, and an index
(images/stage/icons.json) with each icon's rectangle and the SHA-256 of the
SVG it was made from. The atlas is committed: building the shell needs no
SVG renderer, and tests/sources_test.py refuses an index whose hashes differ
from the sources.

Needs rsvg-convert (Debian: librsvg2-bin). Run after changing an icon:

    python3 tools/icon_atlas.py
"""
import hashlib
import json
import pathlib
import struct
import subprocess
import sys
import zlib

HERE = pathlib.Path(__file__).resolve().parent.parent
SOURCES = HERE / "icons"
ATLAS = HERE / "images" / "stage" / "icons.png"
INDEX = HERE / "images" / "stage" / "icons.json"
# Twice the size the icons are drawn at on a 1080p screen; the two of the
# first start, the largest, are drawn at 84.
HEIGHT = 96
WIDTH = 1024
GAP = 2


def decode_rgba(data):
    """The rows of an 8-bit RGBA PNG without interlacing."""
    if data[:8] != b"\x89PNG\r\n\x1a\n":
        raise ValueError("not a PNG")
    pos, idat, width, height = 8, b"", 0, 0
    while pos < len(data):
        length, kind = struct.unpack(">I4s", data[pos:pos + 8])
        body = data[pos + 8:pos + 8 + length]
        pos += 12 + length
        if kind == b"IHDR":
            width, height, depth, colour, _, _, interlace = struct.unpack(">IIBBBBB", body)
            if (depth, colour, interlace) != (8, 6, 0):
                raise ValueError("expected 8-bit RGBA without interlacing")
        elif kind == b"IDAT":
            idat += body
    raw = zlib.decompress(idat)
    stride = width * 4
    rows, previous = [], bytearray(stride)
    for y in range(height):
        start = y * (stride + 1)
        kind, line = raw[start], bytearray(raw[start + 1:start + 1 + stride])
        for i in range(stride):
            left = line[i - 4] if i >= 4 else 0
            up = previous[i]
            corner = previous[i - 4] if i >= 4 else 0
            if kind == 1:
                line[i] = (line[i] + left) & 255
            elif kind == 2:
                line[i] = (line[i] + up) & 255
            elif kind == 3:
                line[i] = (line[i] + (left + up) // 2) & 255
            elif kind == 4:
                p = left + up - corner
                pa, pb, pc = abs(p - left), abs(p - up), abs(p - corner)
                nearest = left if pa <= pb and pa <= pc else up if pb <= pc else corner
                line[i] = (line[i] + nearest) & 255
        rows.append(bytes(line))
        previous = line
    return width, height, rows


def encode_grey(width, rows):
    def chunk(kind, body):
        return struct.pack(">I", len(body)) + kind + body + struct.pack(">I", zlib.crc32(kind + body))
    raw = b"".join(b"\x00" + bytes(row) for row in rows)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", width, len(rows), 8, 0, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw, 9)) + chunk(b"IEND", b""))


def main():
    sources = sorted(SOURCES.glob("*.svg"))
    if not sources:
        sys.exit(f"no SVG in {SOURCES}")
    rendered = []
    for source in sources:
        png = subprocess.run(["rsvg-convert", "--height", str(HEIGHT), "--keep-aspect-ratio", str(source)],
                             check=True, capture_output=True).stdout
        width, height, rows = decode_rgba(png)
        # Coverage is the alpha channel: the icons are drawn in one colour.
        rows = [row[3::4] for row in rows]
        rendered.append((source, width, height, rows))
    # Shelves: every picture has the same height.
    index, x, y = {}, 0, 0
    for source, width, height, _ in rendered:
        if width > WIDTH:
            sys.exit(f"{source.name} is wider than the atlas")
        if x + width > WIDTH:
            x, y = 0, y + HEIGHT + GAP
        index[source.stem] = {"x": x, "y": y, "w": width, "h": height,
                              "sha256": hashlib.sha256(source.read_bytes()).hexdigest()}
        x += width + GAP
    canvas = [bytearray(WIDTH) for _ in range(y + HEIGHT)]
    for source, width, height, rows in rendered:
        at = index[source.stem]
        for row in range(height):
            canvas[at["y"] + row][at["x"]:at["x"] + width] = rows[row]
    ATLAS.write_bytes(encode_grey(WIDTH, canvas))
    INDEX.write_text(json.dumps(index, indent=1, sort_keys=True) + "\n")
    print(f"{len(index)} icons, {WIDTH}x{len(canvas)}, {ATLAS.stat().st_size} bytes")


if __name__ == "__main__":
    main()
