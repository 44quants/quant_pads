# Copyright (C) 2026 Krzysztof Suchcicki
# SPDX-License-Identifier: AGPL-3.0-or-later

"""Every knob steps by how far it turns, at the same pace in every mode."""

from collections import deque
import threading
import types
import unittest
from unittest import mock

from quant_pads import app as app_mod, hypr, knobs

TURN = 1024


class KnobsTest(unittest.TestCase):
    def turn(self, step, ticks, seconds, start=100.0):
        sign = 1 if ticks > 0 else -1
        return sum(step(sign, start + i*seconds/abs(ticks))
                   for i in range(abs(ticks)))

    def test_speed_does_not_matter(self):
        k = knobs.Knobs()
        value = lambda d, now: k.value(1, d, 10, now)
        choice = lambda d, now: k.choice(2, d, now)
        for n, seconds in enumerate((0.1, 1, 5)):
            for sign in (1, -1):
                at = 100 + 100*n + 50*(sign < 0)
                self.assertEqual(self.turn(value, sign*300, seconds, at), sign*30)
                self.assertEqual(self.turn(choice, sign*288, seconds, at), sign*3)

    def test_one_big_report_equals_many_small_ones(self):
        k = knobs.Knobs()
        self.assertEqual(k.choice(1, 288, 100), 3)
        self.assertEqual(k.choice(1, -288, 200), -3)
        self.assertEqual(k.value(1, -35, 10, 300), -3)

    def test_touch_and_shaking_do_nothing(self):
        k = knobs.Knobs()
        for i in range(50):
            self.assertEqual(k.value(1, (4, -4)[i % 2], 10, 100 + i/100), 0)
            self.assertEqual(k.value(3, 4, 10, 100 + i), 0)   # separate touches
        self.assertEqual(k.choice(2, 64, 100), 1)
        for i in range(10):
            self.assertEqual(k.choice(2, (-20, 20)[i % 2], 100 + i/100), 0)

    def test_partial_turn_stays_with_its_target(self):
        k = knobs.Knobs()
        self.assertEqual(k.value(1, 9, 10, 100, "pad 1"), 0)
        self.assertEqual(k.value(1, 9, 10, 100, "pad 2"), 0)


class ControlKnobTest(unittest.TestCase):
    def setUp(self):
        a = self.a = app_mod.App.__new__(app_mod.App)
        a._mode, a._screens_off, a.use_screens = "control", False, False
        a._knobs, a._turned, a._vol_steps = knobs.Knobs(), deque(), 0
        a._pad_held, a._jam, a._dictation = {}, None, False
        a._group_held = {}
        a._look, a._wake, a.dev = mock.Mock(), threading.Event(), mock.Mock()
        a.dev.shift_held.return_value = False
        a.dev.contrast, a.dev.backlight = 25, 35
        self.now = 100.0
        self.enterContext(mock.patch.object(
            app_mod.clock, "now", lambda: self.now))
        self.enterContext(mock.patch("builtins.print"))
        self.state = hypr.State(
            monitors=[hypr.Monitor(n, i, i*10 + 1, not i, group="ABC"[i])
                      for i, n in enumerate(("DP-1", "DP-2", "DP-3"))],
            clients=[hypr.Client("0xa", 1, 1, "foot", "")], active_win="0xa")
        self.enterContext(mock.patch.object(
            hypr, "poll", lambda: self.state))
        self.slot = self.enterContext(mock.patch.object(hypr, "move_window_slot"))
        self.mon = self.enterContext(mock.patch.object(hypr, "move_window_monitor"))
        self.key = self.enterContext(mock.patch.object(hypr, "send_key"))

    def turn(self, idx, ticks):
        self.now += 1
        for _ in range(abs(ticks)):
            self.now += 0.001
            self.a._on_encoder(idx, 1 if ticks > 0 else -1)

    def test_volume_takes_a_turn_and_brightness_less_than_half(self):
        self.a.dev.brightness = 1.0
        self.turn(8, -200)
        self.assertEqual(self.a.dev.brightness, 0.5)
        self.assertFalse(self.a._screens_off)
        self.turn(8, -200)
        self.assertTrue(self.a._screens_off)    # 0% is dark and locks
        self.assertTrue(self.a._locked)
        self.turn(8, 8)
        self.assertFalse(self.a._screens_off)   # lit from the first step
        self.assertEqual(self.a._screen_hash, [None, None])
        self.turn(8, 384)
        self.assertTrue(self.a._locked)         # but locked until the end
        self.turn(7, 200)
        self.assertFalse(self.a._turned)
        self.assertIn("Locked", self.a._notice[0])
        self.turn(8, 8)
        self.assertEqual(self.a.dev.brightness, 1)
        self.assertFalse(self.a._locked)
        self.turn(1, TURN)
        self.assertEqual(self.a._vol_steps, 102)

    def test_shift_and_knob_7_set_the_contrast(self):
        self.a.dev.shift_held.return_value = True
        self.turn(7, 80)
        self.assertEqual((self.a.dev.contrast, self.a.dev.backlight), (35, 35))
        self.assertEqual(self.a._notice[0], "Contrast 35")
        self.assertFalse(self.a._turned)                # no window moves
        for ticks, end in ((-2000, 15), (2000, 65)):
            self.turn(7, ticks)
            self.assertEqual(self.a.dev.contrast, end)

    def test_shift_and_knob_8_match_the_screens(self):
        self.a.dev.brightness = 1.0
        self.a.dev.shift_held.return_value = True
        self.turn(8, -80)
        self.assertEqual(self.a.dev.backlight, 25)
        self.assertEqual(self.a.dev.brightness, 1.0)
        self.assertEqual(self.a._notice[0], "Screen light 25")
        self.turn(8, -2000)
        self.assertEqual(self.a.dev.backlight, 10)      # never dark
        self.a._locked = True
        self.a.dev.brightness = 0.5
        self.turn(8, 8)                                 # SHIFT can't block unlocking
        self.assertEqual(self.a.dev.brightness, 0.52)

    def test_a_far_turn_is_one_move(self):
        self.turn(7, 3*96)
        self.slot.assert_not_called()           # not on the HID reader
        self.a._drain_knobs()
        self.slot.assert_called_once_with(4)
        self.assertEqual(self.a._notice[0], "Window in slot 4")
        self.turn(6, 2*96)
        self.a._drain_knobs()
        self.mon.assert_called_once_with("DP-3")
        self.assertEqual(self.a._notice[0], "Window on monitor C")

    def test_there_and_back_moves_nothing(self):
        self.turn(6, 64)
        self.turn(6, -64)
        self.a._drain_knobs()
        self.turn(6, 3*96)                      # a whole round
        self.a._drain_knobs()
        self.mon.assert_not_called()
        self.assertEqual(self.a._notice[0], "Window on monitor A")

    def test_says_why_nothing_moved(self):
        self.state.active_win = ""
        for idx in (6, 7):
            self.a._notice = ("", 0)
            self.turn(idx, 96)
            self.a._drain_knobs()
            self.assertEqual(self.a._notice[0], "No window focused")
        self.state.monitors = self.state.monitors[:1]
        self.turn(6, 96)
        self.a._drain_knobs()
        self.assertEqual(self.a._notice[0], "Only one monitor")
        self.slot.assert_not_called()
        self.mon.assert_not_called()

    def test_youtube_seeks_only_in_its_window(self):
        self.a.state = self.state
        self.turn(2, 96)
        self.a._drain_knobs()
        self.key.assert_not_called()
        self.state.clients[0].title = "Song - YouTube"
        self.turn(2, -2*96)
        self.a._drain_knobs()
        self.assertEqual(self.key.call_args_list, [mock.call("Left")]*2)

    def test_games_get_choices_and_raw_jog_clicks(self):
        self.a._mode, self.a._games = "games", mock.Mock()
        self.turn(1, 3*96)
        self.assertEqual(self.a._games.on_encoder.call_args_list,
                         [mock.call(1, 1)]*3)
        self.a._on_encoder(0, 2)
        self.a._games.on_encoder.assert_called_with(0, 2)


class EqKnobTest(unittest.TestCase):
    def test_the_range_takes_about_a_turn_and_touches_are_ignored(self):
        from quant_pads import audio
        m = types.SimpleNamespace(_knobs=knobs.Knobs(), _gains=[-12.0]*8)
        with mock.patch.object(audio.jobs, "submit") as send, \
                mock.patch.object(audio.clock, "now") as now:
            for i in range(20):
                now.return_value = 100 + i
                audio.AudioMode.on_encoder(m, 3, 4)
            send.assert_not_called()
            now.return_value = 200
            for _ in range(24*audio.EQ_STEP_TICKS):
                audio.AudioMode.on_encoder(m, 3, 1)
        self.assertEqual(m._gains[2], 12)
        self.assertLess(abs(24*audio.EQ_STEP_TICKS - TURN), 100)


if __name__ == "__main__":
    unittest.main()
