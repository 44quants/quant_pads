"""MK2 agent display tests without a USB device."""
import unittest
from types import SimpleNamespace
from unittest.mock import Mock

from quant_pads import app, lcd, console


class ConsoleTest(unittest.TestCase):
    def test_animation_stays_in_its_panel(self):
        class Panel(lcd.Canvas):
            def set(self, x, y, on=True):
                if not (0 <= x < 96 and 0 <= y < 64):
                    raise AssertionError((x, y))
                super().set(x, y, on)

        scenes = [("idle", g) for g in app.CONSOLE_ANIMS]
        scenes += [("idle", g) for g in ("", "look", "standby", "ok", "error", "locked")]
        scenes += [("active", ""), ("relief", "")]
        for mode, gesture in scenes:
            frames = set()
            for step in range(38):
                c = Panel()
                console.draw(c, mode, step / 10, gesture, step / 37, 1)
                frames.add(bytes(c.buf))
            self.assertGreater(len(frames), 2, gesture or mode)

    def test_idle_sequences_animate_with_clock_frozen(self):
        # Freeze the clock so moving traces can't supply motion.
        def frame(gesture, phase):
            c = lcd.Canvas()
            console.draw(c, "idle", 1, gesture, phase)
            return bytes(c.buf)

        for gesture in ("shell", "binary", "merge", "scope"):
            with self.subTest(gesture=gesture):
                self.assertIn(gesture, app.CONSOLE_ANIMS)
                frames = {frame(gesture, step / 30) for step in range(27)}
                self.assertGreaterEqual(len(frames), 5)

    def test_game_cues_have_distinct_symbols_inside_the_chip(self):
        symbols = set()
        for gesture in ("", "look", "locked", "error", "ok"):
            c = lcd.Canvas()
            console.draw(c, "idle", 1, gesture)
            symbols.add(tuple(bytes(c.buf[i:i+8]) for i in range(16*32+2, 50*32, 32)))
        self.assertEqual(len(symbols), 5)

    def test_control_crosshair_overrides_gesture_only_while_idle(self):
        a = app.App.__new__(app.App)
        a._look_until, a._anim_next = 20, 40
        a._anim, a._anim_at, a._anim_until = "binary", 18, 21
        frames = set()
        for a._look_dir in (-1, 0, 1):
            c = lcd.Canvas()
            self.assertEqual(a.draw_console(c, "idle", 19), "look")
            frames.add(bytes(c.buf))
        self.assertEqual(len(frames), 3)
        self.assertEqual(a.draw_console(lcd.Canvas(), "active", 19), "")
        self.assertEqual(a.draw_console(lcd.Canvas(), "idle", 20), "binary")

    def test_workspace_transitions_and_shared_screen(self):
        a = app.App.__new__(app.App)
        a.focused_monitor = lambda: SimpleNamespace(active_ws=4)
        a.font_s = SimpleNamespace(width=8, height=8)
        a.font = SimpleNamespace(width=8, height=16)
        a.ws_agents = {4: {"codex"}}
        a._relief_until = {4: 14}
        a.draw_console = Mock(return_value="")
        for state, now, label in (("active", 12, "WORKING"), ("idle", 13, "READY"),
                                  ("idle", 14, "IDLE")):
            a.ws_state = {4: state}
            c = Mock()
            a.draw_right(c, now)
            self.assertEqual([call.args[2] for call in c.text.call_args_list][:2],
                             [label, "Codex"])
        a.ws_agents[4].add("claude")
        c = Mock()
        a.draw_right(c, 15)
        self.assertEqual([call.args[2] for call in c.text.call_args_list],
                         ["Claude", "Codex"])
