# SPDX-License-Identifier: GPL-3.0-or-later
"""The display loop, background lanes and the desktop connection."""

import json
import os
import socket
import tempfile
import threading
import unittest
from types import SimpleNamespace
from unittest import mock

from quant_pads import app, audio, clock, engine, hypr, jobs, lcd, maschine, mpris, stats


def device():
    with mock.patch.object(maschine.os, "open", return_value=99), \
            mock.patch.object(maschine.MaschineMK2, "_display_cfg", return_value=(25, 35)):
        dev = maschine.MaschineMK2("dummy")
    dev.sent = []
    dev._write = lambda data: dev.sent.append(data) or True
    return dev


class LaneTest(unittest.TestCase):
    def test_waiting_job_is_replaced_and_errors_do_not_stop_the_lane(self):
        lane, gate, done, ran = jobs.Lane("test"), threading.Event(), threading.Event(), []
        started = threading.Event()
        def blocker():
            started.set()
            gate.wait(2)
        lane.submit("a", blocker)
        self.assertTrue(started.wait(2))
        lane.submit("gain", lambda: ran.append(1))
        lane.submit("gain", lambda: ran.append(2))
        lane.submit("bad", lambda: 1/0)
        lane.submit("last", done.set)
        gate.set()
        self.assertTrue(done.wait(2))
        self.assertEqual(ran, [2])

    @mock.patch.object(hypr, "output_volume")
    def test_volume_steps_add_up_while_the_helper_is_busy(self, output):
        with mock.patch.object(hypr.jobs, "submit"):
            for step in (1, 2, 0, -1, 3):
                hypr.nudge_volume(step)
        hypr._apply_volume()
        output.assert_called_once_with(5)


class FeedbackTest(unittest.TestCase):
    def setUp(self):
        a = self.a = app.App.__new__(app.App)
        a.font, a.font_s = lcd.load_font(), lcd.load_font(9)
        a._mode, a._dictation = "control", False
        self.now = self.enterContext(mock.patch.object(app.clock, "now", return_value=100))

    def drawn(self):
        c = lcd.Canvas()
        self.a._draw_notice(c, self.now())
        return any(c.buf)

    def test_notices_come_and_go(self):
        self.assertFalse(self.drawn())
        self.a._say("x")
        self.assertTrue(self.drawn())
        self.now.return_value += 5
        self.assertFalse(self.drawn())
        self.a._dictation, self.a._dictation_at = True, 90
        self.assertTrue(self.drawn())
        self.a._mode = "audio"
        self.assertFalse(self.drawn())

    def test_vram_sweep_survives_a_missing_ollama(self):
        ran = []
        def run(cmd, **kw):
            ran.append(cmd[0])
            if cmd[0] == "ollama":
                raise FileNotFoundError(cmd[0])
            return mock.Mock(stdout="")
        with mock.patch.object(app.subprocess, "run", run):
            self.a._free_vram()
        self.assertEqual(ran, ["ollama", "deepseek"])
        self.assertEqual(self.a._notice[0], "VRAM freed")
        with mock.patch.object(app.subprocess, "run",
                               side_effect=app.subprocess.TimeoutExpired("x", 1)):
            self.a._free_vram()
        self.assertEqual(self.a._notice[0], "VRAM sweep failed")

    def test_a_lost_resume_signal_cannot_keep_the_unit_dark(self):
        a = self.a
        a.dev, a.use_screens, a._screens_off, a.sleeping = mock.Mock(), True, False, True
        with mock.patch.object(app.time, "monotonic") as up, \
                mock.patch.object(a, "_suspended") as gone:
            a._slept_at, gone.return_value, up.return_value = (50, 10), 10, 55
            self.assertFalse(a._overslept())     # about to suspend
            gone.return_value = 900
            self.assertTrue(a._overslept())      # it slept and came back
            gone.return_value, up.return_value = 10, 111
            self.assertTrue(a._overslept())      # the suspend was cancelled
        a._resume()
        self.assertFalse(a.sleeping)
        a.dev.set_display_backlight.assert_called_once_with(True)


class BrokenConfigTest(unittest.TestCase):
    def test_no_config_can_stop_the_start(self):
        broken = ("[[[", "x = 1", 'tick = "a"', "tick = 0", "tick = nan", "poll_interval = inf",
                  "agent_comms = [1]", 'agent_comms = [["a"]]', 'agent_comms = "claude"',
                  "agent_log_dirs = {claude = 5}", 'agent_log_dirs = {claude = ["~/x", 3]}',
                  'browser_agent_hosts = {"a.b" = ["c"]}', "agent_busy_cpu = true")
        with tempfile.TemporaryDirectory() as tmp:
            path = tmp + "/config.toml"
            with mock.patch.object(app, "CONFIG_PATH", path):
                default = app.load_config()
                for text in broken:
                    with open(path, "w") as fh:
                        fh.write(text)
                    self.assertEqual(app.load_config(), default, text)
                with open(path, "w") as fh:
                    fh.write('tick = 1\nagent_comms = ["x"]\n[agent_log_dirs]\nx = ["a", "b"]\n')
                mine = app.load_config()
        self.assertEqual((mine["tick"], mine["agent_comms"], mine["agent_log_dirs"]),
                         (1, {"x"}, {"x": ["a", "b"]}))


class WakeUpTest(unittest.TestCase):
    def test_no_display_yet_keeps_the_last_state_and_recovers(self):
        """Right after a resume Hyprland answers without a usable monitor."""
        a = app.App.__new__(app.App)
        a._mode, a._poll_at, a._desktop_moved = "control", 1e9, False
        a.cfg, a._last_errors = {"poll_interval": 0.5}, {}
        monitor = {"name": "DP-1", "x": 0, "y": 0, "focused": True,
                   "activeWorkspace": {"id": 4}}
        def reply(monitors):
            return mock.patch.object(hypr, "_query", return_value=[
                json.dumps(monitors), "[]", "[]", "{}"])
        def event():
            a._desktop_moved = True
            a._poll_desktop(1e9)
        with mock.patch.object(hypr, "_blocks", return_value={}), \
                mock.patch("builtins.print") as log:
            with reply([monitor]):
                event()
            before = a.state
            for asleep in ([], [{"name": "DP-1"}]):
                with reply(asleep):
                    event()
                    event()
                self.assertIs(a.state, before)
            self.assertEqual(log.call_count, 1)      # said once, not per poll
            with reply([dict(monitor, activeWorkspace={"id": 7})]):
                event()
            self.assertIsNot(a.state, before)
            self.assertEqual(a.state.monitors[0].name, "DP-1")
            self.assertNotIn("poll", a._last_errors)


class HyprlandTest(unittest.TestCase):
    def serve(self, replies):
        folder = self.enterContext(tempfile.TemporaryDirectory())
        os.makedirs(folder + "/hypr/test")
        self.enterContext(mock.patch.dict(os.environ, {
            "XDG_RUNTIME_DIR": folder, "HYPRLAND_INSTANCE_SIGNATURE": "test"}))
        server = socket.socket(socket.AF_UNIX)
        self.addCleanup(server.close)
        server.bind(folder + "/hypr/test/.socket.sock")
        server.listen()
        self.asked = []
        def run():
            for reply in replies:
                peer, _ = server.accept()
                with peer:
                    self.asked.append(peer.recv(65536).decode())
                    peer.sendall(reply.encode())
        threading.Thread(target=run, daemon=True).start()

    def test_poll_is_one_batch(self):
        self.serve(['[{"id":0,"name":"DP-1","x":0,"y":0,"focused":true,'
                    '"activeWorkspace":{"id":3}}]\n\n\n[]\n\n\n'
                    '[{"address":"0x1","pid":5,"class":"Foot","title":"a\\n\\n\\nb",'
                    '"at":[1,2],"workspace":{"id":3}}]\n\n\n{"address":"0x1"}'])
        state = hypr.poll()
        self.assertEqual(len(self.asked), 1)
        self.assertEqual((state.monitors[0].active_ws, state.active_win), (3, "0x1"))
        self.assertEqual(state.clients[0].title, "a\n\n\nb")

    def test_missing_window_is_a_failure(self):
        # The repl answers "ok" to any chunk that returns nothing.
        self.serve(["ok", "fail", "sent"])
        got = [hypr.send_shortcut("space", "address:0x1") for _ in range(3)]
        self.assertEqual(got, [False, False, True])
        self.assertTrue(all("return " in q for q in self.asked))

    @mock.patch.object(hypr.subprocess, "run")
    def test_only_an_unreachable_socket_falls_back(self, run):
        run.return_value.stdout = "reply"
        with mock.patch.object(hypr, "_request", return_value=""):
            hypr.close_active()  # sent, answer lost: never send it twice
        run.assert_not_called()
        with mock.patch.object(hypr, "_request", return_value=None):
            hypr.close_active()
        run.assert_called_once()

    def test_focus_events_reach_the_app_but_titles_do_not(self):
        folder = self.enterContext(tempfile.TemporaryDirectory())
        server = self.enterContext(socket.socket(socket.AF_UNIX))
        server.bind(folder + "/events")
        server.listen()
        stop, changed = threading.Event(), threading.Event()
        with mock.patch.object(hypr, "_socket_path", return_value=folder + "/events"):
            t = threading.Thread(target=hypr.watch, args=(stop, changed.set))
            t.start()
            peer, _ = server.accept()
            with peer:
                peer.sendall(b"windowtitle>>55\nopenlayer>>x\n")
                self.assertFalse(changed.wait(0.1))
                peer.sendall(b"workspa")       # split across reads
                peer.sendall(b"ce>>3\n")
                self.assertTrue(changed.wait(2))
                stop.set()
            t.join(3)
        self.assertFalse(t.is_alive())

    def test_malformed_entries_do_not_hide_the_rest(self):
        monitor = '{"name":"A","activeWorkspace":{"id":4}}'
        with mock.patch.object(hypr, "_query", return_value=[
                f'[null,{{}},{{"name":"B","activeWorkspace":null}},{monitor}]', "null",
                '[7,{"address":"0x1","workspace":null},{"address":"0x2","workspace":{"id":4}}]',
                "null"]):
            state = hypr.poll()
        self.assertEqual([m.active_ws for m in state.monitors], [4])
        self.assertEqual([c.address for c in state.clients], ["0x1", "0x2"])
        self.assertEqual(state.active_win, "")
        for bad in ("null", "{}", "[]", "[null]", "x"):
            with mock.patch.object(hypr, "_query", return_value=[bad]*4):
                self.assertRaises(ValueError, hypr.poll)

    def test_silent_compositor_keeps_the_last_desktop(self):
        with mock.patch.object(hypr, "_query", return_value=["", "", "", ""]):
            self.assertRaises(ValueError, hypr.poll)


class MetadataTest(unittest.TestCase):
    def read(self, text):
        with mock.patch.object(mpris, "_get", return_value=text):
            return mpris.metadata("org.mpris.MediaPlayer2.test")

    def test_quotes_and_escapes(self):
        got = self.read(r'''(<{'xesam:title': <"Don't Stop">, 'xesam:album': <"say \"it's\" \u0142">,'''
                        r''' 'xesam:artist': <["Guns N' Roses", 'A [live], B']>}>,)''')
        self.assertEqual(got["title"], "Don't Stop")
        self.assertEqual(got["album"], 'say "it\'s" ł')
        self.assertEqual(got["artist"], "Guns N' Roses, A [live], B")

    def test_empty_fields(self):
        got = self.read("(<{'xesam:title': <''>, 'xesam:artist': <@as []>}>,)")
        self.assertEqual((got["title"], got["artist"], got["album"]), ("", "", ""))


class ConfigTest(unittest.TestCase):
    def load(self, text, loader, target):
        with tempfile.NamedTemporaryFile("w", suffix=".toml") as f:
            f.write(text)
            f.flush()
            with mock.patch.object(app, target, f.name):
                return loader()

    def test_broken_or_mistyped_config_falls_back(self):
        for text in ("tick = ", 'tick = "fast"', "tick = 0", "agent_comms = 3", "nope = 1"):
            cfg = self.load(text, app.load_config, "CONFIG_PATH")
            self.assertEqual(cfg["tick"], app.DEFAULTS["tick"], text)
            self.assertIn("claude", cfg["agent_comms"])
        self.assertEqual(self.load("tick = 1", app.load_config, "CONFIG_PATH")["tick"], 1)

    def test_bad_button_does_not_hide_the_good_ones(self):
        a = app.App.__new__(app.App)
        a._buttons_mtime, a._button_specs = 0, {}
        text = ('display1 = 4\n[display2]\nport = "80"\n[display3]\nport = 99999\n'
                '[display4]\nwait_s = "x"\n[display5]\nrun = 5\n[display6]\nrun = "ls"\n')
        self.assertEqual(list(self.load(text, a._buttons, "BUTTONS_PATH")), ["display6"])

    def test_jam_ignores_values_that_would_break_every_hit(self):
        text = ('slope_ref = 0\nvel_gamma = "0.6"\nmaster = inf\n'
                'fixed_velocity = 0.5\nvelocity_mode = "peak"\ndebug_velocity = true\n')
        with tempfile.NamedTemporaryFile("w", suffix=".toml") as f:
            f.write(text)
            f.flush()
            with mock.patch.object(app.jam, "JAM_CONFIG", f.name):
                cfg = app.jam.JamMode._load_cfg(None)
        self.assertEqual((cfg["slope_ref"], cfg["vel_gamma"]),
                         (app.jam.SLOPE_REF, app.jam.VEL_GAMMA))
        self.assertEqual(cfg["master"], engine.MASTER_GAIN)
        self.assertEqual((cfg["fixed_velocity"], cfg["velocity_mode"]), (0.5, "peak"))

    def test_modes_must_be_a_table(self):
        a = app.App.__new__(app.App)
        a._jam = object()
        self.assertEqual(self.load("modes = 3", a._enabled_modes, "MODES_PATH"),
                         list(app.MODE_ORDER))


class LoopTest(unittest.TestCase):
    def setUp(self):
        self.submit = self.enterContext(mock.patch.object(app.jobs, "submit"))
        self.poll = self.enterContext(mock.patch.object(app.App, "poll"))
        self.enterContext(mock.patch.object(app, "BUTTONS_PATH", "/nonexistent"))
        self.enterContext(mock.patch.object(app, "STATE_PATH", "/nonexistent/x"))
        self.enterContext(mock.patch.object(app.threading, "Thread"))
        self.dev = device()
        self.a = app.App(self.dev, app.load_config())

    def test_desktop_is_left_alone_while_drumming(self):
        self.a._frame()
        self.assertEqual(self.poll.call_count, 1)
        self.a._mode = "jam"
        with mock.patch.object(app.hypr, "poll") as light:
            self.a._desktop_event()
            for _ in range(3):
                self.a._frame()
            light.assert_not_called()
        self.assertEqual(self.poll.call_count, 1)
        self.a._mode = "control"
        self.a._frame()
        self.assertEqual(self.poll.call_count, 2)

    def test_desktop_event_repaints_without_the_full_poll(self):
        self.a._frame()
        state = hypr.State()
        with mock.patch.object(app.hypr, "poll", return_value=state) as light:
            self.a._desktop_event()
            self.assertTrue(self.a._wake.is_set())
            self.a._frame()
            light.assert_called_once()
        self.assertIs(self.a.state, state)
        self.assertEqual(self.poll.call_count, 1)

    def test_strike_reaches_its_pad_between_lcd_strips(self):
        self.a._mode = "jam"
        self.a._frame()
        self.dev.sent.clear()
        write = self.dev._write
        def strike(data):
            if len(self.dev.sent) == 3:
                self.a._jam._flash[5] = 1, app.time.monotonic()
                self.a._jam.on_hit()
                self.a._wake.set()
            return write(data)
        self.dev._write = strike
        self.dev.send_display(0, bytes(2048))
        self.assertEqual([d[0] for d in self.dev.sent],
                         [0xe0]*4 + [0x80] + [0xe0]*4)

    def test_flash_starts_white_and_cools_into_the_kit_color(self):
        j = self.a._jam
        color = app.jam.kits.KITS[0]["color"]
        shades = []
        with mock.patch.object(app.jam.time, "monotonic") as now:
            j._flash[7] = 1.0, 50
            for elapsed in (0, 0.1, 5):
                now.return_value = 50 + elapsed
                j.update_pads()
                shades.append(tuple(self.dev._pad_leds[21:24]))
                self.assertEqual(j._flash[7], (1.0, 50))  # painting never edits it
        self.assertGreater(min(shades[0]), min(shades[1]) + 40)
        self.assertEqual(max(shades[1]), shades[1][color.index(max(color))])
        self.assertLess(max(shades[2]), max(shades[1]))

    def test_leds_come_before_screens(self):
        self.a._frame()
        kinds = [d[0] for d in self.dev.sent]
        self.assertLess(kinds.index(0x80), kinds.index(0xe0))

    def test_buttons_of_the_last_mode_go_dark(self):
        self.a._mode = "jam"
        self.a._jam._padmode = "fix"
        self.a.update_buttons()
        lamp = maschine.BUTTON_LED_INDEX["pad_mode"]
        self.assertTrue(self.dev._button_leds[lamp])
        for mode in ("games", "control", "audio"):
            self.a._mode = "jam"
            self.a.update_buttons()
            self.a._mode = mode
            self.a.update_buttons()
            self.assertFalse(self.dev._button_leds[lamp], mode)

    def test_slow_knob_turns_still_change_the_volume(self):
        with mock.patch.object(app.hypr, "nudge_volume") as nudge:
            for _ in range(20):
                self.a._on_encoder(1, 1)
                self.a._frame()
        self.assertEqual(sum(c.args[0] for c in nudge.call_args_list), 2)

    def test_drawing_error_costs_one_frame(self):
        with mock.patch.object(self.a, "_begin_boot"), mock.patch.object(app.gc, "freeze"), \
                mock.patch.object(app.traceback, "print_exc") as trace:
            calls = []
            def frame():
                calls.append(1)
                if len(calls) == 4:
                    self.a.stop.set()
                self.a._wake.set()
                raise KeyError("x")
            self.a._frame = frame
            with mock.patch.object(self.a._wake, "wait"):
                self.a.run()
        self.assertEqual(len(calls), 4)
        trace.assert_called_once()

    def test_switching_to_jam_forgets_held_pads(self):
        j = self.a._jam
        j._prev_p[3] = j._pst[3].smooth = 0.6
        self.a._mode = "audio"
        self.a._switch_mode(1)
        self.assertEqual((self.a._mode, j._prev_p[3], j._pst[3].smooth), ("jam", 0, 0))


class ClockTest(unittest.TestCase):
    def test_system_clock_steps_are_invisible(self):
        before = clock.now()
        with mock.patch("time.time", return_value=0):
            self.assertGreaterEqual(clock.now(), before)


class StreamRecoveryTest(unittest.TestCase):
    def test_mixer_keeps_trying_until_pipewire_returns(self):
        e = engine.Engine()
        tries = []
        class Proc:
            stdin = open(os.devnull, "wb")
            poll = staticmethod(lambda: None)
            terminate = kill = staticmethod(lambda: None)
            wait = staticmethod(lambda timeout=0: 0)
        self.addCleanup(Proc.stdin.close)
        def reopen():
            tries.append(1)
            if len(tries) < 3:
                return False
            e._proc = Proc()
            return True
        e._open_stream = reopen
        e._feed_pipe = e._stop.set
        with mock.patch.object(e._stop, "wait", return_value=False):
            e._mix_loop()
        self.assertEqual(len(tries), 3)

    def test_hits_from_the_previous_mode_are_not_replayed(self):
        e = engine.Engine()
        e.trigger(None, 1, 0, -1, 0.5)
        with mock.patch.object(e, "_open_stream", return_value=True), \
                mock.patch.object(engine.threading, "Thread"):
            e.start()
        self.assertEqual(e._trig_q, [])


class NvmlTest(unittest.TestCase):
    def test_driver_loss_falls_back_to_the_tool(self):
        with mock.patch.object(stats, "Nvml") as nvml, \
                mock.patch.object(stats.shutil, "which", return_value="nvidia-smi"), \
                mock.patch.object(stats.glob, "glob", return_value=[]), \
                mock.patch.object(stats.subprocess, "run") as run:
            nvml.return_value.sample.return_value = [(35.0, 1024.0, 24576.0)]
            monitor = stats.SystemStats()
            self.assertEqual(monitor._gpus(), [stats.Gpu("G0", 35, 1024, 24576)])
            run.assert_not_called()
            nvml.return_value.sample.side_effect = OSError("lost")
            run.return_value.stdout = "10, 1, 2\n"
            self.assertEqual(monitor._gpus(), [stats.Gpu("G0", 10, 1, 2)])


class RasterTest(unittest.TestCase):
    def test_clipping_matches_single_pixels(self):
        font = lcd.Font([bytes([0b10100001]*8)]*256, 8, 8)
        for x in (-260, -13, -3, 0, 7, 249, 255, 300):
            for y in (-9, -3, 0, 60, 70):
                fast, slow = lcd.Canvas(), lcd.Canvas()
                fast.text(x, y, "ab", font)
                for i in range(2):
                    for row in range(8):
                        for bit in (0, 2, 7):
                            slow.set(x + 9*i + bit, y + row)
                self.assertEqual(fast.buf, slow.buf, (x, y))
                fast.fill_rect(x, y, 20, 9)
                fast.fill_rect(x + 2, y + 1, 5, 4, False)
                for dy in range(9):
                    for dx in range(20):
                        slow.set(x+dx, y+dy, not (2 <= dx < 7 and 1 <= dy < 5))
                self.assertEqual(fast.buf, slow.buf, (x, y))


if __name__ == "__main__":
    unittest.main()
