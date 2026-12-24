"""MK2 agent display tests without a USB device."""
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from quant_pads import app, lcd, maschine, robot


class RobotTest(unittest.TestCase):
    def test_animation_stays_in_its_panel(self):
        class Panel(lcd.Canvas):
            def set(self, x, y, on=True):
                if not (0 <= x < 96 and 0 <= y < 64):
                    raise AssertionError((x, y))
                super().set(x, y, on)

        scenes = [("idle", g) for g in app.ROBOT_ANIMS]
        scenes += [("idle", "look"), ("active", ""), ("relief", "")]
        for mode, gesture in scenes:
            frames = set()
            for step in range(38):
                c = Panel()
                robot.draw(c, mode, step / 10, gesture, step / 37, 3)
                frames.add(bytes(c.buf))
            self.assertGreater(len(frames), 2, gesture or mode)

    def test_visor_sequences_animate_then_smile(self):
        # Freeze the clock so blinking and the aerial can't supply motion.
        def frame(gesture, phase):
            c = lcd.Canvas()
            robot.head(c, 46, 12, "idle", 1, gesture, phase)
            return bytes(c.buf)

        for gesture in ("shell", "binary", "scope"):
            with self.subTest(gesture=gesture):
                self.assertIn(gesture, app.ROBOT_ANIMS)
                frames = {frame(gesture, step / 30) for step in range(27)}
                self.assertGreaterEqual(len(frames), 5)
                self.assertEqual(frame(gesture, 1), frame("grin", 1))

    def test_mk2_layout_relative_to_right_lcd(self):
        self.assertEqual(set(app.LOOK_BUTTONS), set(maschine.BUTTON_NAMES))
        for name, (x, y) in app.LOOK_BUTTONS.items():
            if name.startswith("display"):
                knob = int(name[-1])
                self.assertEqual(app.LOOK_ENCODERS[knob], (x, -y))
                self.assertLess(y, 0)
                self.assertEqual(x < 0, knob <= 5)
            else:
                self.assertLess(x, 0, name)
        self.assertEqual(app.LOOK_ENCODERS[0], app.LOOK_BUTTONS["main"])

    @patch.object(app.hypr, "dictation")
    def test_transport_jog_and_pad_events(self, dictate):
        a = app.App.__new__(app.App)
        a._screens_off = a._dictation = False
        a._mode = "control"
        a._audio = Mock()
        a._play_requests = app.deque()
        a._last_jog_at = 0
        for button in ("rec", "play", "main"):
            a._look_dir = None
            a._on_button(button, True)
            x, y = a._look_dir
            self.assertLess(x, 0)
            self.assertGreater(y, 0)
        dictate.assert_called_once_with("start")
        a._look_dir = None
        a._on_encoder(0, 1)
        self.assertEqual(a._look_dir, app.LOOK_BUTTONS["main"])
        a.focused_monitor = Mock(return_value=None)
        for col, dx in enumerate((-2, 0, 2, 3)):
            a._on_pad(col, True, 0.6)
            self.assertEqual(a._look_dir, (dx, 2))

    def test_rendered_eyes_track_above_and_below(self):
        # At t=0 the head and pupils each move by the gaze offset.
        for dx, dy in set(app.LOOK_BUTTONS.values()) | set(app.LOOK_ENCODERS):
            c = lcd.Canvas()
            robot.draw(c, "idle", 0, "look", 0, dx, gaze_y=dy)
            for eye in (34, 58):
                x, y = eye + 2*dx, 26 + 2*dy
                for i in range(-3, 4):
                    lit = c.buf[y*lcd.ROW_BYTES + (x+i)//8] & (128 >> ((x+i)%8))
                    self.assertFalse(lit, (dx, dy, eye, i))
                for i in (-4, 4):
                    self.assertTrue(c.buf[y*lcd.ROW_BYTES + (x+i)//8] & (128 >> ((x+i)%8)))

    def test_control_gaze_overrides_gesture_only_while_idle(self):
        a = app.App.__new__(app.App)
        a._look_until, a._anim_next, a._pupil_until = 20, 40, 30
        a._anim, a._anim_at, a._anim_until = "doze", 18, 21
        a._pupil_x = 3
        frames = set()
        for a._look_dir in ((-3, 2), (0, 2), (3, 2), (3, -2)):
            c = lcd.Canvas()
            self.assertEqual(a.draw_robot(c, "idle", 19), "look")
            frames.add(bytes(c.buf))
        self.assertEqual(len(frames), 4)
        self.assertEqual(a.draw_robot(lcd.Canvas(), "active", 19), "")
        self.assertEqual(a.draw_robot(lcd.Canvas(), "idle", 20), "doze")

    def test_workspace_transitions_and_shared_screen(self):
        a = app.App.__new__(app.App)
        a.focused_monitor = lambda: SimpleNamespace(active_ws=4)
        a.font_s = SimpleNamespace(width=8, height=8)
        a.font = SimpleNamespace(width=8, height=16)
        a.ws_agents = {4: {"codex"}}
        a._relief_until = {4: 14}
        a.draw_robot = Mock(return_value="")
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

    def test_working_captions_rotate_and_fit(self):
        small = SimpleNamespace(width=8, height=8)
        lines = set()
        for i in range(len(robot.WORK_LINES)):
            c = Mock()
            robot.caption(c, ["OpenCode"], "active", "", i * 6, small, small)
            line = c.text.call_args.args[2]
            self.assertEqual(line, robot.WORK_LINES[i])
            lines.add(line)
        self.assertGreaterEqual(len(lines), 8)
