# Copyright (C) 2025 Krzysztof Suchcicki
# SPDX-License-Identifier: GPL-3.0-or-later

"""Mode-cycle direction tests — CONTROL cycles forward, SHIFT+CONTROL
backward. App is far too heavy to construct (device, hyprland, MPRIS),
so _switch_mode runs unbound against a stub namespace — the method's
whole world is a handful of attributes."""

import types
import unittest

sys_path_hack = __import__("sys").path.insert(0, "src")

from quant_pads import app as app_mod


def make_stub(mode="control", modes=("control", "audio", "jam")):
    st = types.SimpleNamespace(
        _mode=mode, _modes=list(modes),
        _pad_held={}, _jog_dir=0, _jog_down=False, _jog_dirty=False,
        _dictation=False,
    )
    st._mode_q = types.SimpleNamespace(put=lambda item: None)
    return st


def switch(st, direction=1):
    app_mod.App._switch_mode(st, direction)
    return st._mode


class ModeCycleDirectionTest(unittest.TestCase):
    def test_forward_cycle_order(self):
        st = make_stub()
        self.assertEqual(switch(st), "audio")
        self.assertEqual(switch(st), "jam")
        self.assertEqual(switch(st), "control")   # wraps around

    def test_backward_cycle_order(self):
        st = make_stub()
        self.assertEqual(switch(st, -1), "jam")   # backward wraps first
        self.assertEqual(switch(st, -1), "audio")
        self.assertEqual(switch(st, -1), "control")

    def test_backward_from_middle(self):
        st = make_stub(mode="audio")
        self.assertEqual(switch(st, -1), "control")
        st = make_stub(mode="audio")
        self.assertEqual(switch(st), "jam")

    def test_forward_backward_cancel(self):
        st = make_stub(mode="audio")
        switch(st)
        switch(st, -1)
        self.assertEqual(st._mode, "audio")

    def test_unknown_mode_falls_to_cycle_ends(self):
        # a mode disabled while active: forward restarts at the first,
        # backward at the last — symmetric ends of the same cycle
        st = make_stub(mode="ghost")
        self.assertEqual(switch(st), "control")
        st = make_stub(mode="ghost")
        self.assertEqual(switch(st, -1), "jam")

    def test_shift_chord_routes_direction(self):
        # the button wiring: shift held at CONTROL press = backward.
        # Exercises the real _on_button branch, not just the arithmetic
        dev = types.SimpleNamespace(shift_held=lambda: True)
        st = make_stub(mode="audio")
        st.dev = dev
        st._screens_off = False
        st._jam = None
        st._switch_mode = lambda direction=1:             app_mod.App._switch_mode(st, direction)
        app_mod.App._on_button(st, "control", True)
        self.assertEqual(st._mode, "control")
        dev.shift_held = lambda: False
        app_mod.App._on_button(st, "control", True)
        self.assertEqual(st._mode, "audio")


if __name__ == "__main__":
    unittest.main()


class SplashPrecedenceTest(unittest.TestCase):
    """Splash beats peek: SHIFT+CONTROL switches backward while shift
    is HELD — the mode-name splash is exactly the feedback that gesture
    needs; hiding it behind the peek screen leaves the switch
    unconfirmed. Regression: the peek branch originally won because it
    was evaluated first."""

    def _stub(self, splash_active, shift):
        import time as _time
        calls = []
        dev = types.SimpleNamespace(
            shift_held=lambda: shift,
            send_display=lambda disp, buf: None)
        st = types.SimpleNamespace(
            use_screens=True, _screens_off=False,
            _splash_until=(_time.time() + 1.5) if splash_active else 0.0,
            dev=dev, _mode="control",
            _draw_splash=lambda l, r, t: calls.append("splash"),
            draw_info=lambda l, s: calls.append("peek"),
            draw_stats=lambda l: calls.append("stats"),
            draw_right=lambda r, t: calls.append("right"),
            _screen_hash={0: None, 1: None}, _disp_at={0: 0.0, 1: 0.0},
            _audio=None, _jam=None)
        return st, calls

    def test_splash_beats_peek(self):
        st, calls = self._stub(splash_active=True, shift=True)
        app_mod.App.update_screens(st)
        self.assertIn("splash", calls)
        self.assertNotIn("peek", calls)

    def test_peek_when_splash_expired(self):
        st, calls = self._stub(splash_active=False, shift=True)
        app_mod.App.update_screens(st)
        self.assertIn("peek", calls)
        self.assertNotIn("splash", calls)

    def test_normal_draw_when_neither(self):
        st, calls = self._stub(splash_active=False, shift=False)
        app_mod.App.update_screens(st)
        self.assertIn("stats", calls)
        self.assertNotIn("splash", calls)
