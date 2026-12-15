# Copyright (C) 2025 Krzysztof Suchcicki
# SPDX-License-Identifier: GPL-3.0-or-later

"""256x64 1bpp canvas for the MK2 displays + PSF console font rendering.

Pixel format (from shaduzlabs/cabl GDisplayMaschineMK2): row-major,
32 bytes/row, MSB-first (bit 7 = leftmost pixel of the byte).
"""

from __future__ import annotations

import glob
import gzip
import struct

WIDTH = 256
HEIGHT = 64
ROW_BYTES = WIDTH // 8

PSF2_MAGIC = 0x864AB572
PSF1_MAGIC = 0x0436

FONT_CANDIDATES = (
    "/usr/share/kbd/consolefonts/Lat15-TerminusBold16.psf.gz",
    "/usr/share/kbd/consolefonts/Lat15-Terminus16.psf.gz",
    "/usr/share/kbd/consolefonts/lat4-16.psfu.gz",
    "/usr/share/kbd/consolefonts/default8x16.psfu.gz",
    "/usr/share/kbd/consolefonts/lat4-14.psfu.gz",
    "/usr/share/kbd/consolefonts/lat4-08.psfu.gz",
    "/usr/share/kbd/consolefonts/cp850-8x8.psfu.gz",
    "/usr/share/kbd/consolefonts/default8x9.psfu.gz",
    "/usr/share/kbd/consolefonts/*.psf*",
)


class Font:
    def __init__(self, glyphs: list[bytes], width: int, height: int):
        self.glyphs = glyphs
        self.width = width
        self.height = height
        self.bpr = (width + 7) // 8  # bytes per glyph row

    def glyph(self, ch: str) -> bytes:
        i = ord(ch)
        if i >= len(self.glyphs):
            i = ord("?")
        return self.glyphs[i]


def _load_psf(path: str) -> Font | None:
    try:
        raw = path.endswith(".gz") and gzip.open(path, "rb").read() \
            or open(path, "rb").read()
    except OSError:
        return None
    if len(raw) < 4:
        return None

    magic = struct.unpack_from("<I", raw, 0)[0]
    if magic == PSF2_MAGIC:
        _, ver, hdrsize, flags, length, charsize, height, width = struct.unpack_from(
            "<8I", raw, 0
        )
        glyphs = [
            raw[hdrsize + i * charsize:hdrsize + (i + 1) * charsize]
            for i in range(length)
        ]
        if flags & 1 and width > 8:
            pass  # unicode table follows; glyphs already indexed correctly
        return Font(glyphs, width, height)

    if magic & 0xFFFF == PSF1_MAGIC:
        mode, charsize = raw[2], raw[3]
        length = 512 if mode & 1 else 256
        height = charsize
        glyphs = [
            raw[4 + i * charsize:4 + (i + 1) * charsize] for i in range(length)
        ]
        return Font(glyphs, 8, height)

    return None


def load_font(max_height: int | None = None) -> Font:
    """First valid console font, optionally constrained to <= max_height px."""
    for pattern in FONT_CANDIDATES:
        for path in sorted(glob.glob(pattern)):
            font = _load_psf(path)
            if (
                font
                and font.width <= 16
                and font.height <= 32
                and (max_height is None or font.height <= max_height)
            ):
                return font
    # last resort: blank font
    return Font([bytes(8)] * 256, 8, 8)


class Canvas:
    def __init__(self) -> None:
        self.buf = bytearray(ROW_BYTES * HEIGHT)

    def clear(self) -> None:
        self.buf[:] = b"\x00" * len(self.buf)

    def set(self, x: int, y: int, on: bool = True) -> None:
        if 0 <= x < WIDTH and 0 <= y < HEIGHT:
            i = ROW_BYTES * y + (x >> 3)
            if on:
                self.buf[i] |= 0x80 >> (x & 7)
            else:
                self.buf[i] &= ~(0x80 >> (x & 7)) & 0xFF

    def text(self, x: int, y: int, s: str, font: Font,
             on: bool = True) -> None:
        for ch in s:
            g = font.glyph(ch)
            for row in range(font.height):
                for b in range(font.bpr):
                    byte = g[row * font.bpr + b] if row * font.bpr + b < len(g) else 0
                    for bit in range(8):
                        if byte >> (7 - bit) & 1:
                            self.set(x + b * 8 + bit, y + row, on)
            x += font.width + 1

    def fill_rect(self, x: int, y: int, w: int, h: int,
                  on: bool = True) -> None:
        for yy in range(max(0, y), min(y + h, HEIGHT)):
            for xx in range(max(0, x), min(x + w, WIDTH)):
                self.set(xx, yy, on)

    def hbar(self, x: int, y: int, w: int, h: int, frac: float) -> None:
        """Horizontal bar, frac 0..1."""
        fill = int(w * max(0.0, min(1.0, frac)))
        for yy in range(y, y + h):
            for xx in range(x, x + fill):
                self.set(xx, yy)

    def frame_rect(self, x: int, y: int, w: int, h: int) -> None:
        for xx in range(x, x + w):
            self.set(xx, y)
            self.set(xx, y + h - 1)
        for yy in range(y, y + h):
            self.set(x, yy)
            self.set(x + w - 1, yy)
