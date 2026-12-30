# Copyright (C) 2026 Krzysztof Suchcicki
# SPDX-License-Identifier: AGPL-3.0-or-later

"""Text rendering degrades gracefully from full Unicode to a few
hundred console-font glyphs — never straight to '?'. The chain:
exact unicode-table match, ASCII translation for typographic
punctuation and undecomposable letters, NFKD base stripping, then
and only then '?'. User regression: a YouTube title with a curly
apostrophe rendered "I?m 22 years old"."""

import unittest

from quant_pads import lcd


def fake_font(ucmap=None):
    """256 distinct one-byte-per-row glyphs (8x16, 16 bytes each) —
    glyph i is byte i repeated, so identity is index equality."""
    glyphs = [bytes([i % 256]) * 16 for i in range(256)]
    return lcd.Font(glyphs, 8, 16, ucmap)


def ascii_ucmap():
    # every tabled console font maps ASCII identity
    return {ord(c): ord(c) for c in
            "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ"
            "0123456789 ?!\"'-*"}


class GlyphResolutionTest(unittest.TestCase):
    def test_curly_apostrophe_falls_back_to_ascii(self):
        # THE user regression: U+2019 has no glyph in any latin console
        # font — it must render as ASCII ', not '?'
        f = fake_font(ascii_ucmap())
        self.assertEqual(f.glyph("\u2019"), f.glyph("'"))
        self.assertNotEqual(f.glyph("\u2019"), f.glyph("?"))

    def test_exact_glyph_wins_over_translation(self):
        # curly doublequotes DO exist in lat4-16 (glyph 209) — an exact
        # rendering beats the ASCII fallback, so the table is consulted
        # before the punctuation map
        uc = ascii_ucmap() | {0x201C: 209, 0x201D: 210}
        f = fake_font(uc)
        self.assertEqual(f.glyph("\u201c"), f.glyphs[209])
        self.assertNotEqual(f.glyph("\u201c"), f.glyph('"'))

    def test_exact_extended_glyph_beyond_256(self):
        # Polish ą sits at glyph 177 in lat4 — ord('ą')=261 indexed
        # straight past the 256-glyph table before, rendering '?'
        uc = ascii_ucmap() | {0x105: 177}
        f = fake_font(uc)
        self.assertEqual(f.glyph("\u0105"), f.glyphs[177])

    def test_nfkd_strips_accents(self):
        # ś has no glyph in a Latin-4 font — but it decomposes
        # canonically to s+acute, and 's' beats '?' every time
        f = fake_font(ascii_ucmap())
        self.assertEqual(f.glyph("\u015b"), f.glyph("s"))
        self.assertEqual(f.glyph("\u017c"), f.glyph("z"))   # ż
        self.assertEqual(f.glyph("\u00e9"), f.glyph("e"))   # é
        self.assertEqual(f.glyph("\u00fc"), f.glyph("u"))   # ü

    def test_l_stroke_needs_the_manual_map(self):
        # ł is the one Polish letter with NO canonical decomposition —
        # without the explicit letter map it would be '?'
        f = fake_font(ascii_ucmap())
        self.assertEqual(f.glyph("\u0142"), f.glyph("l"))
        self.assertEqual(f.glyph("\u0141"), f.glyph("L"))

    def test_dashes_bullets_translate(self):
        f = fake_font(ascii_ucmap())
        for ch in "\u2013\u2014\u2010\u2212":
            self.assertEqual(f.glyph(ch), f.glyph("-"), hex(ord(ch)))
        self.assertEqual(f.glyph("\u2022"), f.glyph("*"))

    def test_nbsp_is_a_space(self):
        f = fake_font(ascii_ucmap())
        self.assertEqual(f.glyph("\u00a0"), f.glyph(" "))

    def test_unmappable_symbol_is_honestly_unknown(self):
        # arrows, notes, emoji — no ASCII meaning, '?' is the truth
        f = fake_font(ascii_ucmap())
        self.assertEqual(f.glyph("\u2192"), f.glyph("?"))

    def test_tableless_font_keeps_legacy_indexing(self):
        # fonts without a unicode table index directly — ASCII correct,
        # extended falls into translation/decomposition as before
        f = fake_font(ucmap=None)
        self.assertEqual(f.glyph("A"), f.glyphs[ord("A")])
        self.assertEqual(f.glyph("\u2019"), f.glyphs[ord("'")])

    def test_combining_sequence_never_accents_the_bare_base(self):
        # a font may encode é as e+U+0301 — reverse-mapping the bare
        # 'e' to that glyph would put accents on every plain e. Only
        # the NFC-composed codepoint may claim it
        uc = ascii_ucmap() | {0xE9: 200}     # é composed -> glyph 200
        f = fake_font(uc)
        self.assertEqual(f.glyph("e"), f.glyphs[ord("e")])
        self.assertEqual(f.glyph("\u00e9"), f.glyphs[200])


class TableParseTest(unittest.TestCase):
    def test_space_variants_map_each_alternative(self):
        # glyph 32's real table entry concatenates space, nbsp and the
        # em/en spaces with no separators — independent alternatives,
        # every one must resolve
        raw_entries = " \u00a0\u2000\u2001".encode("utf-8") + b"\xff"
        raw = bytearray(b"\x00" * 64)
        raw.extend(raw_entries)
        # craft: entry for glyph 32 only — pad preceding entries empty
        body = b"\xff" * 32 + raw_entries
        uc = lcd._uc_table(bytes(body), 0, 256, wide=True)
        self.assertEqual(uc.get(0x20), 32)
        self.assertEqual(uc.get(0xA0), 32)
        self.assertEqual(uc.get(0x2000), 32)

    def test_combining_fragment_maps_composed_only(self):
        # glyph 100's entry is e+combining-acute: U+00E9 must map,
        # bare 'e' must NOT
        frag = "e\u0301".encode("utf-8")
        body = b"\xff" * 100 + frag + b"\xff"
        uc = lcd._uc_table(bytes(body), 0, 256, wide=True)
        self.assertEqual(uc.get(0xE9), 100)
        self.assertNotEqual(uc.get(ord("e")), 100)


class StringLevelTest(unittest.TestCase):
    def _rendered(self, s, f):
        c = lcd.Canvas()
        c.text(0, 0, s, f)
        return bytes(c.buf)

    def test_ellipsis_expands_to_three_dots(self):
        f = fake_font(ascii_ucmap())
        self.assertEqual(self._rendered("\u2026", f),
                         self._rendered("...", f))

    def test_sharp_s_expands(self):
        f = fake_font(ascii_ucmap())
        self.assertEqual(self._rendered("\u00df", f),
                         self._rendered("ss", f))

    def test_nfc_composes_before_lookup(self):
        # decomposed e+U+0301 input must find é's exact glyph just
        # like the precomposed form — titles arrive in both
        uc = ascii_ucmap() | {0xE9: 200}
        f = fake_font(uc)
        self.assertEqual(self._rendered("e\u0301", f),
                         self._rendered("\u00e9", f))

    def test_the_users_title(self):
        # the regression verbatim — every char resolves, none to '?'
        f = lcd.load_font()
        if f.ucmap is None:
            self.skipTest("system font has no unicode table")
        s = "I\u2019m 22 years old with no friends"
        f.glyph("?")
        for ch in s:
            f.glyph(ch)   # prime cache
        bad = [c for c in set(s)
               if f._cache[c] == f._cache["?"] and c != "?"]
        self.assertEqual(bad, [], f"unresolved: {bad}")


if __name__ == "__main__":
    unittest.main()
