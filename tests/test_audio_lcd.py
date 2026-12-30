# Copyright (C) 2026 Krzysztof Suchcicki
# SPDX-License-Identifier: AGPL-3.0-or-later

"""Audio-mode LCD layout tests — no hardware needed.

The display is a fixed 256x64 1bpp framebuffer, so the transport row
can be asserted pixel-perfectly: the play/pause glyph owns the left
corner, elapsed sits right of it, total hugs the right edge, and the
bar flexes in between — for a 3-minute song or a 24-hour file alike.
"""

import time
import unittest
from unittest import mock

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


def tickable(playing: bool, raw: list[float]) -> audio.AudioMode:
    """A mode wired just enough for tick()'s reel path: the metadata
    poll must NOT fire (it would re-read the real mpris state), so
    _meta_at is pinned to the present."""
    m = audio.AudioMode.__new__(audio.AudioMode)
    m._vol_steps = 0
    m._watch_track_until = 0.0
    # pinned in the future: the metadata poll never comes due, so
    # tick() can neither re-read real mpris state nor touch the eq
    m._meta_at = time.time() + 9999.0
    m._playing = playing
    m._flip_to = None
    m._reel_al = 0.0
    m._reel_ar = 0.0
    m._reel_vl = 0.0
    m._reel_vr = 0.0
    m._reel_at = 0.0
    m._tape = 0.15
    m._side = "A"
    spec = type("S", (), {})()
    spec.raw = raw
    m.spectrum = spec
    return m


class TestTapeGate(unittest.TestCase):
    def test_rolls_when_playing_even_in_silence(self):
        # a quiet passage is still playback: spectrum energy must
        # NOT enter the question
        m = tickable(True, [0.0, 0.0, 0.0, 0.0])
        t = time.time()
        for i in range(20):
            m.tick(t + i * 0.05)
        self.assertGreater(m._reel_vl, 1.0)

    def test_stopped_when_paused_even_if_loud(self):
        # the inverse: noise on the monitor (another app, a loud
        # notification) must not roll a paused player's tape
        m = tickable(False, [1.0, 1.0, 1.0, 1.0])
        t = time.time()
        for i in range(20):
            m.tick(t + i * 0.05)
        self.assertLess(m._reel_vl, 0.01)

    def test_tape_position_advances_only_while_playing(self):
        m = tickable(True, [0.0] * 4)
        t = time.time()
        tape0 = None
        for i in range(40):
            m.tick(t + i * 0.05)
            if tape0 is None and i == 10:
                tape0 = m._tape
        moved = m._tape - tape0
        self.assertGreater(moved, 0.001)
        # now pause it: the drift must die out
        m._playing = False
        v_before = m._reel_vl
        for i in range(40):
            m.tick(t + 2.0 + i * 0.05)
        self.assertLess(m._reel_vl, v_before)
        self.assertLess(m._reel_vl, 0.2)

    def test_flip_still_fast_spins_regardless(self):
        # a side flip is a rewind: fast spin even while paused
        m = tickable(False, [0.0] * 4)
        m._flip_to = 0.85
        t = time.time()
        peak = 0.0
        for i in range(20):
            m.tick(t + i * 0.05)
            peak = max(peak, m._reel_vl)  # the flip ends mid-run and
                                          # the reels decay back —
                                          # the peak is the evidence
        self.assertGreater(peak, 5.0)


class TestReelPhysics(unittest.TestCase):
    def test_real_cassette_speed_range(self):
        # measured on real decks (Tunerva/tapeheads data): full pack
        # ~19 rpm, bare hub ~41 rpm — 2.0 and 4.3 rad/s
        wl_start, wr_start = audio.reel_omegas(0.0)
        wl_end, wr_end = audio.reel_omegas(1.0)
        self.assertAlmostEqual(wl_start, 2.0, delta=0.15)   # full supply
        self.assertAlmostEqual(wr_end, 2.0, delta=0.15)     # full takeup
        self.assertAlmostEqual(wr_start, 4.3, delta=0.15)   # bare takeup
        self.assertAlmostEqual(wl_end, 4.3, delta=0.15)     # bare supply

    def test_speed_ratio_inverts_over_the_side(self):
        # the differential IS the cassette look: take-up starts
        # clearly faster, the ratio inverts as the side plays
        wl0, wr0 = audio.reel_omegas(0.15)
        wl1, wr1 = audio.reel_omegas(0.9)
        self.assertGreater(wr0 / wl0, 1.4)
        self.assertGreater(wl1 / wr1, 1.4)
        # and the crossover sits at the middle of the wind
        wl5, wr5 = audio.reel_omegas(0.5)
        self.assertAlmostEqual(wl5, wr5, delta=0.01)

    def test_supply_reel_only_accelerates(self):
        # a real supply reel never slows while its pack empties
        speeds = [audio.reel_omegas(t / 20)[0] for t in range(21)]
        for a, b in zip(speeds, speeds[1:]):
            self.assertLessEqual(a, b + 1e-9)

    def test_reels_integrate_independently_when_playing(self):
        m = tickable(True, [0.0] * 4)
        m._tape = 0.2      # early side: right reel clearly faster
        t = time.time()
        for i in range(60):
            m.tick(t + i * 0.05)
        # after 3s of play the right reel has visibly out-turned
        # the left — one shared angle can never produce this
        self.assertGreater(m._reel_ar - m._reel_al, 1.0)

    def test_tape_drifts_only_while_playing(self):
        m = tickable(True, [0.0] * 4)
        t = time.time()
        tape0 = m._tape
        for i in range(20):
            m.tick(t + i * 0.05)
        self.assertGreater(m._tape, tape0)
        m._playing = False
        tape1 = m._tape
        for i in range(20):
            m.tick(t + 2.0 + i * 0.05)
        self.assertAlmostEqual(m._tape, tape1, places=5)


class TestCassetteChanges(unittest.TestCase):
    def setUp(self):
        self.m = audio.AudioMode(None, FONT_S, FONT)
        self.m._playing = True
        self.observe("One", 2)

    def test_erase_twice_flattens_the_eq(self):
        m = self.m
        m.dev = mock.Mock(brightness=1)
        m.eq = mock.Mock()
        self.enterContext(mock.patch.object(audio.jobs, "submit", lambda lane, key, job, owner=None: job()))
        now = self.enterContext(mock.patch.object(audio.clock, "now", return_value=100))
        m.on_button("erase", True)
        self.assertFalse(m._erase_until)         # already flat, nothing to ask
        m._gains[:3] = [3.0, 0.0, -5.0]
        m.on_button("erase", True)
        asking = lcd.Canvas()
        m.draw_left(asking, 100)
        m.on_encoder(2, 1)                       # touching a knob withdraws it
        m.on_button("erase", True)
        now.return_value = 103                   # and so does waiting
        m.on_button("erase", True)
        self.assertEqual(m._gains[:3], [3.0, 0.0, -5.0])
        m.on_button("erase", True)
        self.assertEqual(m._gains[:7], [0.0]*7)
        self.assertEqual([c.args for c in m.eq.set_band.call_args_list],
                         [(band, 0.0) for band in range(7)])

    @mock.patch.object(audio, "mpris")
    def test_seeks_add_up_instead_of_racing(self, player):
        waiting = []
        self.enterContext(mock.patch.object(
            audio.jobs, "submit", lambda lane, key, job, owner=None: waiting.append(job)))
        self.m._seek = mock.Mock()
        for name in ("transport_right", "master_right", "transport_right", "master_left"):
            self.m.on_button(name, True)
        for job in waiting:
            job()
        self.m._seek.assert_called_once_with(10.0)

    def observe(self, title, count=1, source="browser", **meta):
        for _ in range(count):
            self.m._observe_track(source, dict(meta, title=title))
        return self.m._side

    @mock.patch.object(audio, "mpris")
    def test_tick_uses_one_audible_source_per_poll(self, player):
        self.m.eq = mock.Mock()
        self.enterContext(mock.patch.object(audio.jobs, "submit", lambda lane, key, job, owner=None: job()))
        player.pick_player.return_value = "other"
        player.metadata.return_value = {"title": "One"}
        player.position.return_value = 10
        player.audible.side_effect = [False, False, True, True]
        sides = []
        for t in range(10, 14):
            self.m.tick(t)
            sides.append(self.m._side)
        self.assertEqual(sides, ["A", "A", "A", "B"])
        self.assertEqual(player.pick_player.call_count, 4)
        for query in (player.metadata, player.audible, player.position):
            self.assertEqual(query.call_args_list, [mock.call("other")]*4)

    def test_staggered_skip_flips_once(self):
        self.assertEqual(self.observe("Two", artist="Old"), "A")
        self.assertEqual(self.observe("Two", artist="New"), "B")
        self.assertEqual(self.observe("Two", 3, artist="New", length=90), "B")
        self.assertEqual(self.observe("One", 2), "A")

    def test_no_flip_for_late_metadata_or_one_poll_glitches(self):
        self.assertEqual(self.observe("Other", artist="Other artist"), "A")
        self.assertEqual(self.observe("  ONE ", 2, artist="New", trackid="/2"), "A")
        self.assertEqual(self.observe("", 3, album="Album", length=200), "A")
        self.assertEqual(self.observe("One", 2), "A")
        self.assertEqual(self.observe("One", source="other"), "A")
        self.assertEqual(self.observe("One"), "A")

    def test_source_with_same_title_and_delayed_stream_metadata(self):
        self.assertEqual(self.observe("One", 2, source="other"), "B")
        self.assertEqual(self.observe("mpv", 2, source="stream:mpv"), "A")
        self.assertEqual(self.observe("Movie", 3, source="stream:mpv"), "A")
        self.assertEqual(self.observe("Next", 2, source="stream:mpv"), "B")

    def test_paused_or_missing_source_cannot_confirm(self):
        self.observe("Two")
        self.m._playing = False
        self.assertEqual(self.observe("Two", 3), "A")
        self.assertEqual(self.observe("Two", 3, source="other"), "A")
        self.m._playing = True
        self.assertEqual(self.observe("One", 2), "A")
        self.assertEqual(self.observe("Two"), "A")
        self.assertEqual(self.observe("", source=None), "A")
        self.assertEqual(self.observe("Two"), "A")
        self.assertEqual(self.observe("Two"), "B")

    def test_long_playback_never_flips_or_wraps(self):
        m = tickable(True, [0.0]*4)
        m._tape = .999
        for i in range(7200):
            m.tick(1 + i*.5)
        self.assertEqual(m._side, "A")
        self.assertTrue(.999 < m._tape <= 1)
        self.assertGreater(m._reel_vl, 1)

    def test_reels_hold_dense_windings_that_swap(self):
        def winding(tape, cx):
            self.m._tape = tape
            canvas = lcd.Canvas()
            self.m.draw_right(canvas, 100)
            return sum(px(canvas, cx+x, 33+y)
                       for x in range(-19, 20) for y in range(-19, 20)
                       if 121 < x*x + y*y <= 361)
        for cx, start in ((74, 0), (182, 1)):
            full, empty = winding(start, cx), winding(1-start, cx)
            self.assertGreater(full, 520)
            self.assertGreater(empty, 175)
            self.assertGreater(full, 2*empty)
