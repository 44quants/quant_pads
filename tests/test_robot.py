"""MK2 agent display tests without a USB device."""
import itertools
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from quant_pads import activity, app, lcd, maschine, personas, robot


class RobotTest(unittest.TestCase):
    def test_animation_stays_in_its_panel(self):
        class Panel(lcd.Canvas):
            def set(self, x, y, on=True):
                if not (0 <= x < 96 and 0 <= y < 64):
                    raise AssertionError((x, y))
                super().set(x, y, on)

        scenes = [("idle", g) for g in app.ROBOT_ANIMS]
        scenes += [("idle", "look"), ("active", ""), ("relief", "")]
        for agent in ("", *personas.PERSONAS):
            for mode, gesture in scenes:
                frames = set()
                for step in range(38):
                    c = Panel()
                    robot.draw(c, mode, step / 10, gesture, step / 37,
                               3 - step % 2 * 6, agent=agent)
                    frames.add(bytes(c.buf))
                self.assertGreater(len(frames), 2, (agent, gesture or mode))

    def test_every_agent_has_a_distinct_robot(self):
        self.assertEqual(set(personas.PERSONAS), set(app.AGENT_NAMES))
        shapes = {}
        for agent in ("", "unknown", *personas.PERSONAS):
            c = lcd.Canvas()
            robot.draw(c, "idle", 1, "", 0, 0, agent=agent)
            shapes[agent] = int.from_bytes(c.buf, "big")
        self.assertEqual(shapes.pop("unknown"), shapes[""])
        names = list(shapes)
        for i, a in enumerate(names):
            for b in names[i+1:]:
                self.assertGreater((shapes[a] ^ shapes[b]).bit_count(), 60, (a, b))

    def test_agent_lines_fit_and_never_repeat(self):
        lines = [line for p in personas.PERSONAS.values()
                 for line in (*p.work, *p.idle, p.done)]
        self.assertEqual(len(lines), len(set(lines)))
        self.assertLessEqual(max(map(len, lines)), 17)
        small = SimpleNamespace(width=8, height=8)
        for agent, p in personas.PERSONAS.items():
            for mode, expected in (("active", p.work), ("idle", p.idle),
                                   ("relief", (p.done,))):
                seen = set()
                for t in range(60):
                    c = Mock()
                    robot.caption(c, ["x"], mode, "", t, small, small, agent)
                    seen.add(c.text.call_args.args[2])
                self.assertEqual(seen, set(expected))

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

    @patch.object(app.jobs, "submit")  # PLAY would reach the real player
    @patch.object(app.hypr, "dictation")
    def test_transport_jog_and_pad_events(self, dictate, submit):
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
        looks = set(app.LOOK_BUTTONS.values()) | set(app.LOOK_ENCODERS)
        for agent, (dx, dy) in itertools.product(("", *personas.PERSONAS), looks):
            c = lcd.Canvas()
            robot.draw(c, "idle", 0, "look", 0, dx, gaze_y=dy, agent=agent)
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
        a._identities, a._titles = {}, {}
        a._relief_until = {4: 14}
        a.ws_work = {4: activity.Span(2, 13)}
        a.draw_robot = Mock(return_value="")
        for state, now, label, timer in (
                ("active", 12, "WORKING", ["00:11"]), ("idle", 13, "READY", ["00:11"]),
                ("idle", 14, "IDLE", [])):
            a.ws_state = {4: state}
            c = Mock()
            a.draw_right(c, now)
            self.assertEqual([call.args[2] for call in c.text.call_args_list][:-1],
                             [label, "Codex", *timer])
        a.ws_agents[4].add("claude")
        c = Mock()
        a.draw_right(c, 15)
        self.assertEqual([call.args[2] for call in c.text.call_args_list],
                         ["Claude", "Codex"])
        # The robot takes turns, and its own name is the inverted one.
        turns = set()
        for t in (0, app.AGENT_TURN_SECS):
            c = Mock()
            a.draw_right(c, t)
            agent = a.draw_robot.call_args.args[4]
            lit = [call.args[2] for call in c.text.call_args_list
                   if not call.kwargs["on"]]
            self.assertEqual(lit, [app.AGENT_NAMES[agent]])
            turns.add(agent)
        self.assertEqual(turns, {"claude", "codex"})

    def test_name_box_is_centered_on_the_text(self):
        # Ink in rows 1-7 of 8, like the console font on the unit.
        glyph = b"\0" + b"\x7e"*7
        small = lcd.Font([glyph]*256, 8, 8)
        for count in range(2, 9):
            names = ["Claude"]*count
            shown = min(count, 7)
            for current in range(count if count <= 7 else 6):
                plain, boxed = lcd.Canvas(), lcd.Canvas()
                robot.caption(plain, names, "idle", "", 0, small, small)
                robot.caption(boxed, names, "idle", "", 0, small, small, "", current)
                y = (2*current+1)*32//shown - 4
                # The column between two letters is lit only by the box.
                lit = [row for row in range(64)
                       if boxed.buf[32*row + (110 >> 3)] & 0x80 >> (110 & 7)]
                above, below = y + 1 - lit[0], lit[-1] - (y + 7)
                self.assertEqual(above, below, (count, current))
                self.assertGreaterEqual(below, 1)
                # Every other name stays exactly as it was.
                for row in set(range(64)) - set(lit):
                    self.assertEqual(boxed.buf[32*row:32*row+32],
                                     plain.buf[32*row:32*row+32])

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
