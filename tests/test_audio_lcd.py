# Copyright (C) 2025 Krzysztof Suchcicki
# SPDX-License-Identifier: GPL-3.0-or-later

"""Audio-mode LCD layout tests — no hardware needed.

The display is a fixed 256x64 1bpp framebuffer, so the transport row
can be asserted pixel-perfectly: the play/pause glyph owns the left
corner, elapsed sits right of it, total hugs the right edge, and the
bar flexes in between — for a 3-minute song or a 24-hour file alike.
"""

import unittest

from quant_pads import audio, lcd

FONT = lcd.load_font()
FONT_S = lcd.load_font(max_height=9)

ROW_Y0, ROW_Y1 = 44, 56          # transport row pixel span
GLYPH_X1 = 17                    # glyph zone: pixels left of this
EDGE_X0 = 252                    # right margin: must stay blank


def render(pos: float, dur: float, playing: bool = True) -> lcd.Canvas:
    m = audio.AudioMode.__new__(audio.AudioMode)
    m.font, m.font_s = FONT, FONT_S
    m._eq_at = -99.0
    m._meta = {"title": "TRACK", "artist": "ARTIST", "album": "",
               "length": dur}
    m._playing = playing
    m._pos, m._pos_at = pos, 0.0
    c = lcd.Canvas()
    m.draw_left(c, 0.0)
    return c


def px(c: lcd.Canvas, x: int, y: int) -> int:
    return c.buf[lcd.ROW_BYTES * y + (x >> 3)] >> (7 - (x & 7)) & 1


def region(c: lcd.Canvas, x0: int, x1: int) -> list[int]:
    return [px(c, x, y) for y in range(ROW_Y0, ROW_Y1)
            for x in range(x0, x1)]


class TestMmss(unittest.TestCase):
    def test_minutes_seconds(self):
        self.assertEqual(audio.AudioMode._mmss(0), "0:00")
        self.assertEqual(audio.AudioMode._mmss(84), "1:24")
        self.assertEqual(audio.AudioMode._mmss(3599.9), "59:59")

    def test_rolls_to_hours(self):
        self.assertEqual(audio.AudioMode._mmss(3600), "1:00:00")
        self.assertEqual(audio.AudioMode._mmss(4353), "1:12:33")
        self.assertEqual(audio.AudioMode._mmss(86400), "24:00:00")

    def test_clamps_negative(self):
        self.assertEqual(audio.AudioMode._mmss(-5), "0:00")


class TestTransportRow(unittest.TestCase):
    # (pos, dur): song, the reported 21:24/24:00 bug, hour boundary,
    # podcast, absurd file, live stream (dur=0)
    CASES = [(84, 225), (1284, 1440), (3598, 3600), (4353, 9910),
             (35999, 86400), (727, 0)]

    def test_glyph_zone_never_overlapped(self):
        """Elapsed text must never bleed into the glyph zone — the
        original bug (21:24 drawn on top of the > triangle)."""
        ref = render(0.0, 225.0)
        glyph = region(ref, 0, GLYPH_X1)
        for pos, dur in self.CASES:
            with self.subTest(pos=pos, dur=dur):
                self.assertEqual(region(render(pos, dur), 0, GLYPH_X1),
                                 glyph)
        ref_p = render(0.0, 225.0, playing=False)
        glyph_p = region(ref_p, 0, GLYPH_X1)
        for pos, dur in self.CASES:
            with self.subTest(pos=pos, dur=dur, playing=False):
                self.assertEqual(
                    region(render(pos, dur, playing=False),
                           0, GLYPH_X1), glyph_p)

    def test_total_stays_on_screen(self):
        """Right-aligned total keeps a blank margin — no clipping
        for long durations."""
        for pos, dur in self.CASES:
            with self.subTest(pos=pos, dur=dur):
                self.assertEqual(region(render(pos, dur), EDGE_X0,
                                        lcd.WIDTH),
                                 [0] * ((ROW_Y1 - ROW_Y0)
                                        * (lcd.WIDTH - EDGE_X0)))

    def test_elapsed_is_drawn_left_anchored(self):
        """Something must occupy the elapsed zone (right of the glyph)
        in every case — the strip never collapses to empty."""
        for pos, dur in self.CASES:
            with self.subTest(pos=pos, dur=dur):
                self.assertTrue(any(
                    region(render(pos, dur), 18, 40)))


if __name__ == "__main__":
    unittest.main()
