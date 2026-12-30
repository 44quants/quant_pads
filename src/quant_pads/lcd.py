# Copyright (C) 2026 Krzysztof Suchcicki
# SPDX-License-Identifier: AGPL-3.0-or-later

"""256x64 1bpp canvas for the MK2 displays + PSF console font rendering.

Pixel format (from shaduzlabs/cabl GDisplayMaschineMK2): row-major,
32 bytes/row, MSB-first (bit 7 = leftmost pixel of the byte).
"""

from __future__ import annotations

import glob
import gzip
import struct
import unicodedata

WIDTH = 256
HEIGHT = 64
ROW_BYTES = WIDTH // 8
_FULL = (1 << WIDTH) - 1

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


# Typographic punctuation -> ASCII. Single characters only here —
# multi-char expansions (…, ß, æ) can't go through a one-glyph lookup,
# they are translated string-wise in text(). Titles in the wild are
# full of these: curly quotes, dashes, bullets (YouTube especially).
_PUNCT = {
    "\u2018": "'", "\u2019": "'", "\u201a": "'", "\u201b": "'",
    "\u2032": "'", "\u2035": "'", "\u2039": "'", "\u203a": "'",
    "\u201c": '"', "\u201d": '"', "\u201e": '"', "\u201f": '"',
    "\u2033": '"', "\u00ab": '"', "\u00bb": '"',
    "\u2010": "-", "\u2011": "-", "\u2012": "-", "\u2013": "-",
    "\u2014": "-", "\u2015": "-", "\u2212": "-",
    "\u00b7": "*", "\u2022": "*", "\u2027": "-",
    "\u00a0": " ", "\u2007": " ", "\u202f": " ",
}
# letters without a canonical decomposition — NFKD can't strip these
# to ASCII, so they need explicit singles. ł is the big one: the only
# Polish letter NFKD doesn't decompose, in the language most titles
# here arrive in.
_LETTERS = {
    "\u0142": "l", "\u0141": "L",       # ł Ł
    "\u00f8": "o", "\u00d8": "O",       # ø Ø
    "\u0111": "d", "\u0110": "D",       # đ Đ
    "\u0127": "h", "\u0126": "H",       # ħ Ħ
    "\u0131": "i",                       # dotless i
    "\u014b": "n", "\u014a": "N",       # eng
    "\u00f0": "d", "\u00d0": "D",       # eth
}
# string-level expansions, applied before per-glyph lookup — one
# source char becomes several ASCII chars
_EXPAND = str.maketrans({
    "\u2026": "...",                     # ellipsis
    "\u00df": "ss", "\u1e9e": "SS",     # ß
    "\u00e6": "ae", "\u00c6": "AE",     # æ
    "\u0153": "oe", "\u0152": "OE",     # œ
    "\u00fe": "th", "\u00de": "TH",     # thorn
})


def _uc_table(raw: bytes, off: int, length: int, wide: bool) -> dict:
    """Reverse unicode map: codepoint -> glyph index. PSF2 entries are
    UTF-8 fragments per glyph terminated by 0xFF (0xFE joins combining
    sequences); PSF1 entries are uint16-LE values, 0xFFFF terminating,
    0xFFFE joining. A fragment decoding to several independent chars
    (space variants) maps each; a base+combining sequence maps only its
    NFC-composed single char — mapping the bare base letter would put
    accents on every unaccented rendering of it."""
    uc = {}
    idx = 0
    pos = off
    while idx < length and pos < len(raw):
        if wide:  # PSF2: utf-8 bytes, 0xff terminates
            end = raw.index(0xff, pos) if 0xff in raw[pos:] else len(raw)
            frags = raw[pos:end].split(b"\xfe")
            pos = end + 1
            seqs = []
            for f in frags:
                try:
                    s = f.decode("utf-8")
                    if s:
                        seqs.append(s)
                except UnicodeDecodeError:
                    pass
        else:      # PSF1: uint16-le, 0xffff terminates
            seqs, cur = [], []
            while pos + 1 < len(raw):
                val = struct.unpack_from("<H", raw, pos)[0]
                pos += 2
                if val == 0xFFFF:
                    break
                if val == 0xFFFE:
                    seqs.append(cur)
                    cur = []
                else:
                    cur.append(val)
            seqs.append(cur)
            seqs = ["".join(chr(c) for c in s) for s in seqs if s]
        for s in seqs:
            if len(s) == 1:
                uc.setdefault(ord(s), idx)
            elif any(unicodedata.combining(c) for c in s):
                comp = unicodedata.normalize("NFC", s)
                if len(comp) == 1:
                    uc.setdefault(ord(comp), idx)
            else:
                for c in s:
                    uc.setdefault(ord(c), idx)
        idx += 1
    return uc


class Font:
    def __init__(self, glyphs: list[bytes], width: int, height: int,
                 ucmap: dict | None = None):
        self.glyphs = glyphs
        self.width = width
        self.height = height
        self.bpr = (width + 7) // 8  # bytes per glyph row
        self.ucmap = ucmap
        self._cache = {}
        self._rows = {}

    def _index(self, cp: int) -> int | None:
        """Glyph index for a codepoint: the font's unicode table when
        it has one, else the legacy direct index (ASCII-correct for
        table-less fonts, as before)."""
        if self.ucmap is not None:
            return self.ucmap.get(cp)
        return cp if cp < len(self.glyphs) else None

    def glyph(self, ch: str) -> bytes:
        """The glyph for one character, degrading gracefully: exact
        table match, then ASCII translation for typographic punctuation
        and undecomposable letters, then NFKD base-letter stripping
        (é->e, ś->s — all Polish letters but ł decompose), then '?'.
        A console font covers a few hundred codepoints at best; titles
        arrive in full Unicode. '?' is the failure, not the plan."""
        i = self._cache.get(ch)
        if i is not None:
            return self.glyphs[i]
        cp = ord(ch)
        idx = self._index(cp)
        if idx is None and ch in _PUNCT:
            idx = self._index(ord(_PUNCT[ch]))
        if idx is None and ch in _LETTERS:
            idx = self._index(ord(_LETTERS[ch]))
        if idx is None and cp > 127:
            base = unicodedata.normalize("NFKD", ch)
            base = "".join(c for c in base if not unicodedata.combining(c))
            if len(base) == 1 and base != ch:
                idx = self._index(ord(base))
        if idx is None:
            idx = self._index(ord("?"))
        if idx is None:
            idx = 0
        self._cache[ch] = idx
        return self.glyphs[idx]

    def rows(self, ch: str) -> tuple[int, ...]:
        """One integer per scanline, short glyphs padded with blanks."""
        rows = self._rows.get(ch)
        if rows is None:
            size = self.bpr * self.height
            data = self.glyph(ch)[:size].ljust(size, b"\0")
            rows = self._rows[ch] = tuple(
                int.from_bytes(data[i:i + self.bpr], "big")
                for i in range(0, size, self.bpr))
        return rows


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
        ucmap = _uc_table(raw, hdrsize + length * charsize, length,
                          wide=True) if flags & 1 else None
        return Font(glyphs, width, height, ucmap)

    if magic & 0xFFFF == PSF1_MAGIC:
        mode, charsize = raw[2], raw[3]
        length = 512 if mode & 1 else 256
        height = charsize
        glyphs = [
            raw[4 + i * charsize:4 + (i + 1) * charsize] for i in range(length)
        ]
        has_uc = mode & 4 or mode & 2
        ucmap = _uc_table(raw, 4 + length * charsize, length,
                          wide=False) if has_uc else None
        return Font(glyphs, 8, height, ucmap)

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


LOGO_FONT = {
    "X": ("10001", "10001", "01010", "00100", "01010", "10001", "10001"),
    "0": ("01110", "10001", "10011", "10101", "11001", "10001", "01110"),
    "1": ("00100", "01100", "00100", "00100", "00100", "00100", "01110"),
    "2": ("01110", "10001", "00001", "00110", "01000", "10000", "11111"),
    "3": ("11110", "00001", "00001", "01110", "00001", "00001", "11110"),
    "4": ("00010", "00110", "01010", "10010", "11111", "00010", "00010"),
    "5": ("11111", "10000", "11110", "00001", "00001", "10001", "01110"),
    "6": ("01110", "10000", "10000", "11110", "10001", "10001", "01110"),
    "7": ("11111", "00001", "00010", "00100", "01000", "01000", "01000"),
    "8": ("01110", "10001", "10001", "01110", "10001", "10001", "01110"),
    "9": ("01110", "10001", "10001", "01111", "00001", "00001", "01110"),
    "A": ("01110", "10001", "10001", "11111", "10001", "10001", "10001"),
    "B": ("11110", "10001", "10001", "11110", "10001", "10001", "11110"),
    "C": ("01110", "10001", "10000", "10000", "10000", "10001", "01110"),
    "D": ("11110", "10001", "10001", "10001", "10001", "10001", "11110"),
    "E": ("11111", "10000", "10000", "11110", "10000", "10000", "11111"),
    "G": ("01110", "10001", "10000", "10111", "10001", "10001", "01110"),
    "H": ("10001", "10001", "10001", "11111", "10001", "10001", "10001"),
    "I": ("01110", "00100", "00100", "00100", "00100", "00100", "01110"),
    "J": ("00111", "00010", "00010", "00010", "00010", "10010", "01100"),
    "L": ("10000", "10000", "10000", "10000", "10000", "10000", "11111"),
    "M": ("10001", "11011", "10101", "10101", "10001", "10001", "10001"),
    "N": ("10001", "11001", "10101", "10011", "10001", "10001", "10001"),
    "O": ("01110", "10001", "10001", "10001", "10001", "10001", "01110"),
    "P": ("11110", "10001", "10001", "11110", "10000", "10000", "10000"),
    "Q": ("01110", "10001", "10001", "10001", "10101", "10010", "01101"),
    "R": ("11110", "10001", "10001", "11110", "10100", "10010", "10001"),
    "S": ("01111", "10000", "10000", "01110", "00001", "00001", "11110"),
    "T": ("11111", "00100", "00100", "00100", "00100", "00100", "00100"),
    "U": ("10001", "10001", "10001", "10001", "10001", "10001", "01110"),
    "Y": ("10001", "10001", "01010", "00100", "00100", "00100", "00100"),
}


def logo_text(c: lcd.Canvas, s: str, x: int, y: int,
              sx: int = 6, sy: int = 4, on: bool = True) -> None:
    """Fixed-pitch block letters for the power and mode titles."""
    for i, ch in enumerate(s):
        for row, bits in enumerate(LOGO_FONT.get(ch, ())):
            for col, bit in enumerate(bits):
                if bit == "1":
                    c.fill_rect(x + (6*i + col)*sx, y + row*sy, sx, sy, on)


def display_text(text: str) -> str:
    """One character per displayed glyph for both measurement and drawing."""
    return unicodedata.normalize("NFC", text).translate(_EXPAND)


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

    def _blit(self, y: int, mask: int, on: bool) -> None:
        """Merge one full-width row. Bit 255 is the leftmost pixel."""
        i = ROW_BYTES * y
        row = int.from_bytes(self.buf[i:i + ROW_BYTES], "big")
        row = row | mask if on else row & ~mask
        self.buf[i:i + ROW_BYTES] = row.to_bytes(ROW_BYTES, "big")

    def text(self, x: int, y: int, s: str, font: Font,
             on: bool = True) -> None:
        # NFC composes e+combining-accent sequences back into single
        # codepoints so the font's exact glyphs can claim them; the
        # expansions turn what one glyph never could (… ß æ) into ASCII
        s = display_text(s)
        if not s:
            return
        # Compose each scanline as one integer and touch the framebuffer
        # once per row. Pixel-by-pixel text held the GIL for most of a
        # frame, right next to Jam's mixer.
        rows = [font.rows(ch) for ch in s]
        step = font.width + 1
        glyph_w = 8 * font.bpr
        # Position of the last glyph's right edge, counted from the
        # panel's right edge. Negative values run off the screen.
        shift = WIDTH - x - step * (len(s) - 1) - glyph_w
        for dy in range(max(0, -y), min(font.height, HEIGHT - y)):
            line = 0
            for glyph in rows:
                line = line << step | glyph[dy]
            line = line << shift if shift >= 0 else line >> -shift
            if line:
                self._blit(y + dy, line & _FULL, on)

    def fill_rect(self, x: int, y: int, w: int, h: int,
                  on: bool = True) -> None:
        left, right = max(0, x), min(x + w, WIDTH)
        if left >= right:
            return
        mask = (1 << right - left) - 1 << WIDTH - right
        for yy in range(max(0, y), min(y + h, HEIGHT)):
            self._blit(yy, mask, on)

    def hbar(self, x: int, y: int, w: int, h: int, frac: float) -> None:
        """Horizontal bar, frac 0..1."""
        self.fill_rect(x, y, int(w * max(0.0, min(1.0, frac))), h)

    def frame_rect(self, x: int, y: int, w: int, h: int) -> None:
        self.fill_rect(x, y, w, 1)
        self.fill_rect(x, y + h - 1, w, 1)
        self.fill_rect(x, y, 1, h)
        self.fill_rect(x + w - 1, y, 1, h)
