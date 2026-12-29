# SPDX-License-Identifier: GPL-3.0-or-later

"""The wheel visits every window once, in screen order, also after moves."""

import json
import unittest
from unittest import mock

from quant_pads import app as app_mod, hypr


class JogTest(unittest.TestCase):
    def setUp(self):
        a = self.a = app_mod.App.__new__(app_mod.App)
        a._jog_win, a._jog_step_at, a._follow = None, 0.0, []
        a._wake, a._boot_at = mock.Mock(), None
        a._screens_off, a._mode, a._last_pad_tap, a._pad_held = False, "control", {}, {}
        self.now = 1000.0
        self.enterContext(mock.patch.object(app_mod.clock, "now", lambda: self.now))
        self.enterContext(mock.patch("builtins.print"))
        # B is on the right but owns the first block, like on the real desk
        self.st = hypr.State(monitors=[hypr.Monitor("L", 1, 11, True, group="A"),
                                       hypr.Monitor("R", 0, 1, False, group="B")])
        self.enterContext(mock.patch.object(hypr, "poll", lambda: self.st))
        self.enterContext(mock.patch.object(hypr, "focus_window", self.focus))
        self.enterContext(mock.patch.object(hypr, "move_window_slot", self.to_slot))
        self.enterContext(mock.patch.object(hypr, "move_window_monitor", self.to_monitor))

    def window(self, name, ws, x=0):
        self.st.clients.append(hypr.Client(name, 1, ws, "foot", "", x=x))

    def focus(self, address):
        self.st.active_win = address

    def active(self):
        return next(c for c in self.st.clients if c.address == self.st.active_win)

    def to_slot(self, slot):
        c = self.active()
        c.workspace_id = (c.workspace_id - 1)//10*10 + slot

    def to_monitor(self, name):
        self.active().workspace_id = next(
            m.active_ws for m in self.st.monitors if m.name == name)

    def jog(self, *steps, gap=1.0):
        seen = ""
        for step in steps:
            self.now += gap
            self.a._jog_cycle(step)
            seen += self.st.active_win
        return seen

    def test_a_window_moved_to_an_empty_slot_is_in_its_place(self):
        for name, ws in zip("abcd", (11, 12, 14, 1)):
            self.window(name, ws)
        self.focus("d")
        self.assertEqual(self.jog(1), "a")
        self.a._move_window_ws(2)               # a: 11 -> 13, between b and c
        self.assertEqual(self.jog(1, 1, 1, 1), "cdba")
        self.assertEqual(self.jog(-1, -1, -1, -1), "bdca")
        self.a._move_window_ws(-1)              # next to b
        self.a._move_window_ws(-1)              # and before it
        self.assertEqual(self.jog(1, 1, 1, 1), "bcda")

    def test_two_windows_moved_to_new_slots_keep_the_slot_order(self):
        self.window("a", 11)
        self.window("b", 12, x=5)
        self.window("c", 13)
        self.focus("c")
        self.assertEqual(self.jog(1), "a")
        self.a._move_window_ws(5)               # slot 6
        self.jog(1)
        self.a._move_window_ws(3)               # b to slot 5, further right
        self.assertEqual(self.jog(1, 1, 1), "acb")

    def test_the_other_monitor(self):
        self.window("a", 11)
        self.window("b", 12)
        self.window("c", 2)
        self.focus("c")
        self.assertEqual(self.jog(1), "a")
        self.a._move_window_mon(1)              # to slot 1 there, before c
        self.assertEqual(self.jog(1, 1, 1), "cba")

    def test_the_wheel_starts_from_the_moved_window(self):
        self.window("a", 11)
        self.window("b", 12)
        self.window("c", 13)
        self.window("d", 14)
        self.focus("d")
        self.jog(1)
        self.focus("c")                         # the mouse picks another
        self.a._move_window_ws(2)               # 13 -> 15, at once
        self.assertEqual(self.jog(1, gap=0.1), "a")
        self.a._move_window_ws(1)               # joins b
        self.focus("b")                         # the pointer steals the focus
        self.assertEqual(self.jog(1), "b")
        self.focus("a")
        self.assertEqual(self.jog(1), "d")

    def test_a_pad_takes_the_wheel_along(self):
        for name, ws in zip("abc", (11, 12, 13)):
            self.window(name, ws)
        self.focus("c")
        self.jog(1)
        with mock.patch.object(self.a, "focused_monitor", lambda: self.st.monitors[0]), \
                mock.patch.object(self.a, "_look"), \
                mock.patch.object(hypr, "focus_workspace", lambda *_: self.focus("b")):
            self.a._on_pad(1, True, 0.5)
        self.assertEqual(self.jog(1, gap=0.1), "c")

    def test_guests_and_the_scratchpad_come_last(self):
        self.window("s", 0)
        self.window("g", 25)                    # its monitor is unplugged
        self.window("h", 24, x=9)
        self.window("a", 19)
        self.window("b", 1)
        self.st.ws_monitor = {24: "L", 25: "L"}
        self.focus("s")
        self.assertEqual(self.jog(1, 1, 1, 1, 1), "ahgbs")

    def test_closing_goes_to_the_neighbor_that_takes_its_place(self):
        for names in ("abc", "bac"):            # an address must not decide
            self.st.clients.clear()
            for i, name in enumerate(names):
                self.window(name, 11, x=100*i)
            self.focus(names[0])
            self.a._follow = self.a._after_active()
            del self.st.clients[0]
            self.st.clients[0].x = 0
            self.st.active_win = ""
            self.a._jog_after_close()
            self.assertEqual(self.st.active_win, names[1])
            self.assertEqual(self.jog(1), "c")


class FullscreenTest(unittest.TestCase):
    def poll(self, *clients):
        rows = [{"address": n, "workspace": {"id": 1}, "at": [x, 0], "size": [9, 9],
                 "fullscreen": full} for n, x, full in clients]
        mon = [{"name": "L", "activeWorkspace": {"id": 1}}]
        with mock.patch.object(hypr, "_query", return_value=[
                json.dumps(mon), "[]", json.dumps(rows), "{}"]):
            return {c.address: (c.x, c.spot[0]) for c in hypr.poll().clients}

    def test_a_fullscreen_window_keeps_its_place(self):
        """At 0, 0 it sorted first, and the wheel bounced between two windows."""
        with mock.patch.object(hypr, "_spots", {}), \
                mock.patch.object(hypr, "_blocks", return_value={}):
            self.poll(("a", 10, 0), ("b", 50, 0))
            self.assertEqual(self.poll(("a", 10, 0), ("b", 0, 2)),
                             {"a": (10, 10), "b": (0, 50)})
            self.assertEqual(self.poll(("a", 10, 0), ("b", 70, 0))["b"], (70, 70))
            self.assertEqual(self.poll(("n", 0, 2))["n"], (0, 0))   # never seen before
            self.assertEqual(self.poll(("b", 0, 2))["b"], (0, 0))   # forgotten when gone


if __name__ == "__main__":
    unittest.main()
