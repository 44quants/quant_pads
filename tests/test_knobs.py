# SPDX-License-Identifier: GPL-3.0-or-later

"""Knob 7 picks a workspace slot by how far it turns."""

import threading
import unittest
from unittest import mock

from quant_pads import app as app_mod, hypr


class SlotKnobTest(unittest.TestCase):
    def setUp(self):
        a = self.a = app_mod.App.__new__(app_mod.App)
        a._mode, a._screens_off = "control", False
        a._enc_accum, a._enc_last_tick = {}, {}
        a._look, a._wake = mock.Mock(), threading.Event()
        self.now = 100.0
        self.enterContext(mock.patch.object(
            app_mod.clock, "now", lambda: self.now))

    def turn(self, ticks, seconds):
        """Turn at an even speed and return the slots that asks for."""
        before = self.a._slot_steps
        for _ in range(abs(ticks)):
            self.now += seconds / abs(ticks)
            self.a._on_encoder(7, 1 if ticks > 0 else -1)
        return self.a._slot_steps - before

    def test_speed_does_not_matter(self):
        for seconds in (0.1, 1, 5):
            self.now += 1
            self.assertEqual(self.turn(3*96, seconds), 3)
            self.now += 1
            self.assertEqual(self.turn(-3*96, seconds), -3)

    def test_small_touch_and_shaking_do_nothing(self):
        self.assertEqual(self.turn(40, 0.2), 0)
        self.now += 1
        self.assertEqual(self.turn(64, 0.2), 1)
        for _ in range(5):
            self.assertEqual(self.turn(-20, 0.1), 0)
            self.assertEqual(self.turn(20, 0.1), 0)

    def move(self, steps, ws=9, active="0xa"):
        state = hypr.State(clients=[hypr.Client("0xa", 1, ws, "foot", "")],
                           active_win=active)
        with mock.patch.object(hypr, "poll", return_value=state), \
                mock.patch.object(hypr, "move_window_slot") as sent:
            self.a._move_window_ws(steps)
        return sent

    def test_several_slots_are_one_move(self):
        self.move(3).assert_called_once_with(2)     # 9, 10, 1, 2
        self.assertEqual(self.a._notice[0], "Window in slot 2")
        self.move(-2, ws=11).assert_called_once_with(9)

    def test_says_why_nothing_moved(self):
        self.move(1, active="").assert_not_called()
        self.assertEqual(self.a._notice[0], "No window focused")


if __name__ == "__main__":
    unittest.main()
