# Copyright (C) 2026 Krzysztof Suchcicki
# SPDX-License-Identifier: AGPL-3.0-or-later

"""Mode key tests — STEP cycles forward, SHIFT+STEP backward, CONTROL
goes home. App is far too heavy to construct (device, hyprland, MPRIS),
so _switch_mode runs unbound against a stub namespace — the method's
whole world is a handful of attributes."""

import threading
import types
import unittest
from unittest import mock

sys_path_hack = __import__("sys").path.insert(0, "src")

from quant_pads import app as app_mod, lcd, splash


def make_stub(mode="control", modes=("control", "audio", "jam")):
    st = types.SimpleNamespace(
        _mode=mode, _modes=list(modes),
        _pad_held={}, _group_held={}, _jog_dir=0, _jog_down=False, _jog_dirty=False,
        _dictation=False, _dictation_unit=None,
    )
    st._mode_changed = threading.Event()
    st._jam = mock.Mock()
    st._audio = mock.Mock()
    st._wake, st._look = threading.Event(), mock.Mock()
    st._locked, st._splash_until = False, 0.0
    st.dev = mock.Mock()
    st.dev.shift_held.return_value = False
    st.said = []
    st._say = st.said.append
    for name in ("_step_modes", "_enter_mode", "_open_control", "_switch_mode", "_my_take"):
        setattr(st, name, types.MethodType(getattr(app_mod.App, name), st))
    return st


def switch(st, direction=1):
    app_mod.App._switch_mode(st, direction)
    return st._mode


class PlayTransportTest(unittest.TestCase):
    def setUp(self):
        a = self.a = app_mod.App.__new__(app_mod.App)
        a._mode = "jam"
        a._screens_off = False
        a._audio, a._jam, a._games = mock.Mock(), mock.Mock(), mock.Mock()
        a._play_requests = app_mod.deque()
        a.dev = mock.Mock()
        # A real lane would toggle whatever is playing on this desktop.
        self.submit = self.enterContext(mock.patch.object(app_mod.jobs, "submit"))

    @mock.patch.object(app_mod.hypr, "send_media_play")
    def test_one_toggle_per_press_off_the_reader(self, toggle):
        a = self.a
        for mode in ("jam", "audio", "control"):
            a._mode = mode
            a._on_button("play", True)
            a._on_button("play", False)
        toggle.assert_not_called()
        a._jam.on_button.assert_not_called()
        self.assertEqual(self.submit.call_count, 3)
        for _ in range(2):
            a._drain_play()
        self.assertEqual(toggle.call_count, 3)

    def test_game_and_locked_controls(self):
        a = self.a
        a._locked = True
        a._on_button("play", True)
        a._locked = False
        a._mode = "games"
        a._on_button("play", True)
        a._games.on_button.assert_called_once_with("play", True)
        self.assertFalse(a._play_requests)

    def test_jam_play_led(self):
        a = self.a
        a._play_flash_at = 0
        a._has_player = True
        a._player_playing = False
        a.update_buttons()
        a.dev.set_button_led.assert_any_call("play", app_mod.PLAY_LED_IDLE)
        a._on_button("play", True)
        a.update_buttons()
        a.dev.set_button_led.assert_any_call("play", 127)


class ModeCycleDirectionTest(unittest.TestCase):
    def test_forward_cycle_order(self):
        st = make_stub()
        self.assertEqual(switch(st), "audio")
        self.assertEqual(switch(st), "jam")
        self.assertEqual(switch(st), "audio")     # wraps around Control

    def test_backward_cycle_order(self):
        st = make_stub()
        self.assertEqual(switch(st, -1), "jam")   # backward wraps first
        self.assertEqual(switch(st, -1), "audio")
        self.assertEqual(switch(st, -1), "jam")

    def test_forward_backward_cancel(self):
        st = make_stub(mode="audio")
        switch(st)
        switch(st, -1)
        self.assertEqual(st._mode, "audio")

    def test_unknown_mode_falls_to_cycle_ends(self):
        # a mode disabled while active: forward restarts at the first,
        # backward at the last — symmetric ends of the same cycle
        st = make_stub(mode="ghost")
        self.assertEqual(switch(st), "audio")
        st = make_stub(mode="ghost")
        self.assertEqual(switch(st, -1), "jam")

    def test_shift_chord_routes_direction(self):
        # the button wiring: shift held at STEP press = backward.
        # Exercises the real _on_button branch, not just the arithmetic
        st = make_stub(modes=app_mod.MODE_ORDER)
        st.dev.shift_held.return_value = True
        app_mod.App._on_button(st, "step", True)
        app_mod.App._on_button(st, "step", False)
        self.assertEqual(st._mode, "games")
        st.dev.shift_held.return_value = False
        app_mod.App._on_button(st, "step", True)
        self.assertEqual(st._mode, "audio")

    def test_control_goes_home_from_every_mode(self):
        for mode in ("audio", "jam", "games"):
            for shift in (False, True):
                st = make_stub(mode, app_mod.MODE_ORDER)
                st.dev.shift_held.return_value = shift
                app_mod.App._on_button(st, "control", True)
                self.assertEqual((st._mode, st.said), ("control", []))
                self.assertTrue(st._mode_changed.is_set())

    def test_dead_presses_say_why(self):
        for mode, modes, button, text in (
                ("control", app_mod.MODE_ORDER, "control", "You're in Control"),
                ("jam", ("audio", "jam"), "control", "Control is off"),
                ("audio", ("control", "audio"), "step", "No other modes"),
                ("control", ("control",), "step", "No other modes")):
            st = make_stub(mode, modes)
            app_mod.App._on_button(st, button, True)
            self.assertEqual((st._mode, st.said), (mode, [text]))
            self.assertLessEqual(len(text)*9 - 1, 152)       # fits the badge
            self.assertFalse(st._mode_changed.is_set())
            st._audio.end_party.assert_not_called()

    def test_a_bounce_on_control_stays_quiet_during_the_splash(self):
        st = make_stub("jam")
        for _ in range(2):
            app_mod.App._on_button(st, "control", True)
        self.assertEqual((st._mode, st.said), ("control", []))

    def test_both_mode_keys_are_equally_bright_in_every_mode(self):
        for mode in app_mod.MODE_ORDER:
            a = app_mod.App.__new__(app_mod.App)
            a._mode, a._has_player, a._player_playing = mode, False, False
            a._play_flash_at, a._btn_flash, a._btn_starting = 0, {}, set()
            a._button_specs, a._dictation = {}, False
            a._erase_flash_at = a._ports_at = 0
            a._audio, a._jam, a._games = mock.Mock(), mock.Mock(), mock.Mock()
            leds = {}
            a.dev = mock.Mock()
            a.dev.set_button_led.side_effect = leds.__setitem__
            a.update_buttons()
            self.assertEqual((leds["control"], leds["step"]), (30, 30), mode)


class SplashAnimationTest(unittest.TestCase):
    def test_both_panels_animate_in_every_mode(self):
        frames = splash.prepare()
        self.assertEqual(set(frames), {"control", "audio", "jam", "games"})
        for mode, pairs in frames.items():
            self.assertEqual(len(pairs), splash.COUNT)
            for panel in zip(*pairs):
                self.assertGreater(len(set(panel)), 5, mode)
                for image in panel:
                    self.assertIsInstance(image, bytes)
                    self.assertEqual(len(image), lcd.ROW_BYTES * lcd.HEIGHT)
                    self.assertTrue(any(image))

    def test_the_cycle_marks_the_mode_and_skips_disabled_ones(self):
        def strip(frames, mode):
            return frames[mode][0][0][45*lcd.ROW_BYTES:]
        frames = splash.prepare()
        self.assertEqual(len({strip(frames, m) for m in ("audio", "jam", "games")}), 3)
        fewer = splash.prepare(("audio", "games"))
        self.assertNotEqual(strip(frames, "audio"), strip(fewer, "audio"))
        self.assertEqual(frames["control"], fewer["control"])

    def test_rapid_switches_restart_precomputed_frames_without_drawing(self):
        st = make_stub(modes=tuple(splash.SCENES))
        st._splashes = splash.prepare()
        left, right = lcd.Canvas(), lcd.Canvas()
        with mock.patch.object(lcd.Canvas, "set", side_effect=AssertionError):
            for direction in (1, 1, 1, 1, -1, -1):
                mode = switch(st, direction)
                start = st._splash_until - splash.DURATION
                for index in range(splash.COUNT):
                    now = start + (index + 0.5) / splash.FPS
                    app_mod.App._draw_splash(st, left, right, now)
                    self.assertEqual((left.buf, right.buf), st._splashes[mode][index])


if __name__ == "__main__":
    unittest.main()


class SplashPrecedenceTest(unittest.TestCase):
    """Splash beats peek: SHIFT+STEP switches backward while shift
    is HELD — the mode-name splash is exactly the feedback that gesture
    needs; hiding it behind the peek screen leaves the switch
    unconfirmed. Regression: the peek branch originally won because it
    was evaluated first."""

    def _stub(self, splash_active, shift):
        import time as _time
        calls = []
        dev = types.SimpleNamespace(
            shift_held=lambda: shift,
            send_display=lambda disp, buf, full=False: True)
        st = types.SimpleNamespace(
            use_screens=True, _screens_off=False, _matched_until=0.0,
            _splash_until=(_time.time() + 1.5) if splash_active else 0.0,
            dev=dev, _mode="control",
            _draw_splash=lambda l, r, t: calls.append("splash"),
            draw_info=lambda l, s: calls.append("peek"),
            draw_stats=lambda l: calls.append("stats"),
            draw_right=lambda r, t: calls.append("right"),
            _draw_notice=lambda r, t: None,
            _lcd_repaint_pending=[False, False],
            _screen_hash={0: None, 1: None}, _disp_at={0: 0.0, 1: 0.0},
            _audio=None, _jam=None, _assign=None, _btn_held=None,
            _group_held={})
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


class RapidSwitchTest(unittest.TestCase):
    def test_skip_intermediate_modes_during_teardown(self):
        st = make_stub(modes=app_mod.MODE_ORDER)
        calls = []

        def exit_audio():
            calls.append("exit audio")
            switch(st)  # Jam -> Games while teardown runs

        st._audio = types.SimpleNamespace(
            enter=lambda wanted: calls.append("enter audio"), exit=exit_audio,
            end_party=lambda: None)
        st._jam = types.SimpleNamespace(enter=lambda: calls.append("enter jam"),
                                        reset_input=lambda: None)
        st._games = types.SimpleNamespace(enter=lambda: calls.append("enter games"))
        st._mode_objs = lambda name: app_mod.App._mode_objs(st, name)
        steps = iter((1, 1))
        st._mode_changed.wait = lambda: switch(st, next(steps))
        with self.assertRaises(StopIteration):
            app_mod.App._mode_worker(st)
        self.assertEqual(calls, ["enter audio", "exit audio", "enter games"])

    def test_back_to_audio_during_cancelled_entry(self):
        st = make_stub()
        calls = []

        def enter(wanted):
            calls.append("enter")
            if len(calls) == 1:
                switch(st)
                self.assertFalse(wanted())
                switch(st, -1)

        st._audio = types.SimpleNamespace(enter=enter, exit=lambda: calls.append("exit"),
                                          end_party=lambda: None)
        st._jam = st._games = None
        st._mode_objs = lambda name: app_mod.App._mode_objs(st, name)
        switch(st)
        steps = iter((1, 2))
        st._mode_changed.wait = lambda: next(steps)
        with self.assertRaises(StopIteration):
            app_mod.App._mode_worker(st)
        self.assertEqual(calls, ["enter", "exit", "enter"])
