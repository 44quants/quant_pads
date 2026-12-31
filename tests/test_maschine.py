# Copyright (C) 2026 Krzysztof Suchcicki
# SPDX-License-Identifier: AGPL-3.0-or-later

"""Protocol unit tests — no hardware needed."""

from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch

from quant_pads import app, maschine


def make_dev():
    dev = maschine.MaschineMK2.__new__(maschine.MaschineMK2)
    dev.path = "/dev/null"
    dev.fd = -1
    dev.dead = False
    dev._wlock = threading.Lock()
    dev._rlock = threading.Lock()
    dev._pad_leds = bytearray(48)
    dev._group_leds = bytearray(56)
    dev._button_leds = bytearray(31)
    dev._pad_leds_dirty = dev._group_leds_dirty = dev._button_leds_dirty = True
    dev._prev_buttons = bytes(7)
    dev._pad_pressed = [False] * 16
    dev._pad_hot = [False] * 16
    dev._enc_values = [0] * 9
    dev._enc_init = False
    dev._sent, dev._healed = [None]*16, 0
    dev.on_pad = lambda *a: None
    dev.on_pad_pressure = lambda *a: None
    dev.on_button = lambda *a: None
    dev.on_encoder = lambda *a: None
    return dev


def pad_report(pad_idx: int, pressure: int) -> bytes:
    """Build a 0x20 report: 32 lo/hi pairs, index in hi nibble."""
    buf = bytearray(65)
    buf[0] = 0x20
    for k in range(32):
        p = k % 16
        val = pressure if p == pad_idx else 0
        buf[1 + 2 * k] = val & 0xFF
        buf[2 + 2 * k] = (p << 4) | ((val >> 8) & 0x0F)
    return bytes(buf)


def button_report(*bits: int) -> bytes:
    buf = bytearray(25)
    buf[0] = 0x01
    for b in bits:
        buf[1 + b // 8] |= 1 << (b % 8)
    return bytes(buf)


class ReconnectTest(unittest.TestCase):
    @patch.object(maschine, "find_hidraw", side_effect=[None, None, "/dev/mock"])
    @patch.object(maschine.os, "open", return_value=42)
    @patch.object(maschine.os, "close")
    def test_retries_close_only_once_and_reset_pressure(self, close, _, find):
        dev = make_dev()
        dev.fd = 33
        dev.dispatch(pad_report(0, 3000))
        self.assertFalse(dev.reopen())
        self.assertFalse(dev.reopen())
        self.assertTrue(dev.reopen())
        close.assert_called_once_with(33)
        self.assertFalse(dev.dead)
        self.assertFalse(any(dev._pad_hot))
        self.assertFalse(any(dev._pad_pressed))

    def test_eof_and_select_failure_trigger_reconnect(self):
        for failure in (None, OSError("unplugged")):
            dev = make_dev()
            dev.fd = 42
            stop = threading.Event()

            def ready(*args):
                if failure:
                    stop.set()
                    raise failure
                return [42], [], []

            def eof(size):
                stop.set()
                return b""

            with patch.object(maschine.select, "select", ready), patch.object(dev, "read_report", eof):
                maschine.reader_loop(dev, stop)
            self.assertTrue(dev.dead)


class PadInputTest(unittest.TestCase):
    def test_press_release(self):
        dev = make_dev()
        events = []
        dev.on_pad = lambda i, d, p: events.append((i, d))
        dev.dispatch(pad_report(5, 3000))
        dev.dispatch(pad_report(5, 0))
        self.assertEqual(events, [(5, True), (5, False)])

    def test_threshold(self):
        dev = make_dev()
        events = []
        dev.on_pad = lambda i, d, p: events.append((i, d))
        dev.dispatch(pad_report(0, maschine.PAD_PRESS_THRESHOLD))  # at threshold: no press
        dev.dispatch(pad_report(0, maschine.PAD_PRESS_THRESHOLD + 1))
        self.assertEqual(events, [(0, True)])


class ButtonInputTest(unittest.TestCase):
    def test_shift(self):
        dev = make_dev()
        events = []
        dev.on_button = lambda n, d: events.append((n, d))
        shift_bit = maschine.BUTTON_BITS["shift"]
        dev.dispatch(button_report(shift_bit))
        dev.dispatch(button_report())
        self.assertEqual(events, [("shift", True), ("shift", False)])

    def test_shift_held(self):
        dev = make_dev()
        dev.dispatch(button_report(maschine.BUTTON_BITS["shift"]))
        self.assertTrue(dev.shift_held())
        dev.dispatch(button_report())
        self.assertFalse(dev.shift_held())


class LedBufferTest(unittest.TestCase):
    def test_pad_rgb_offset(self):
        dev = make_dev()
        dev.set_pad_rgb(0, 10, 20, 30)   # pad 13
        dev.set_pad_rgb(15, 40, 50, 60)  # pad 4
        self.assertEqual(tuple(dev._pad_leds[0:3]), (10, 20, 30))
        self.assertEqual(tuple(dev._pad_leds[45:48]), (40, 50, 60))

    def test_clamp(self):
        dev = make_dev()
        dev.set_pad_rgb(0, -5, 999, 0)
        self.assertEqual(tuple(dev._pad_leds[0:3]), (0, maschine.LED_MAX, 0))

    def test_button_led_reports(self):
        dev = make_dev()
        dev.set_button_led("play", 50)    # misc -> group buffer idx 52
        dev.set_button_led("scene", 60)   # button buffer idx 16
        self.assertEqual(dev._group_leds[52], 50)
        self.assertEqual(dev._button_leds[16], 60)

    def test_jam_play_does_not_stream_group_reports_with_pad_fades(self):
        a = app.App.__new__(app.App)
        a.dev = make_dev()
        a._mode = "jam"
        a._play_flash_at = 0
        a._player_playing = a._has_player = True
        reports = []
        a.dev._write = lambda data: reports.append(data) or True
        for tick in range(400):
            a.dev.set_pad_rgb(12, 100 - tick % 20 * 5, 0, 0)
            a._play_led(100 + tick * .025)
            a.dev.flush_leds()
        self.assertEqual(sum(r[0] == 0x80 for r in reports), 400)
        groups = [r for r in reports if r[0] == 0x81]
        self.assertEqual(len(groups), 1)
        play = 1 + maschine.MISC_LED_INDEX["play"]
        self.assertEqual(groups[0][play], app.PLAY_LED_LIVE)

        # Press feedback, pause and player disappearance still reach the MK2.
        a._play_flash_at = 111
        a._player_playing = False
        for now, expected in ((110, 127), (111, app.PLAY_LED_IDLE), (112, 0)):
            a._has_player = now < 112
            a._play_led(now)
            a.dev.flush_leds()
            self.assertEqual(reports[-1][play], expected)

    def test_wrong_leds_heal_while_nothing_changes(self):
        # Seen live: 13 pads lit in random colors, and 48 zeros in our buffer.
        dev = make_dev()
        shown, sent, now = {}, [], 100.

        def write(data):
            sent.append(now)
            shown[data[0]] = data[1:]
            return True

        dev._write = write
        with patch.object(maschine.time, "monotonic", lambda: now):
            dev.set_button_led("swing", 127)
            dev.flush_leds()
            right = dict(shown)
            self.assertEqual(len(sent), 3)
            for rid in right:
                shown[rid] = bytes(range(1, 1 + len(right[rid])))
            while now < 100 + 3 * maschine.LED_REFRESH + .1:
                now += .036
                dev.flush_leds()
            self.assertEqual(shown, right)
            # A trickle: a steady stream of 0x81 can stall the input.
            sent.clear()
            start = now
            while now < start + 60:
                now += .036
                dev.flush_leds()
        self.assertLessEqual(len(sent), 60 / maschine.LED_REFRESH + 1)
        self.assertGreater(min(b - a for a, b in zip(sent, sent[1:])),
                           maschine.LED_REFRESH - .04)

    def test_group_rgb_six_bytes(self):
        dev = make_dev()
        dev.set_group_rgb(0, 1, 2, 3)  # group A
        self.assertEqual(tuple(dev._group_leds[0:6]), (1, 2, 3, 1, 2, 3))


class DisplayTest(unittest.TestCase):
    def test_pacing_spans_panels_and_leds(self):
        dev = make_dev()
        times = []
        now = 100.
        def advance(delay):
            nonlocal now
            now += delay

        def write(fd, data):
            times.append(now)
            return len(data)

        with patch.object(maschine.time, "monotonic", lambda: now), \
                patch.object(maschine.time, "sleep", advance), \
                patch.object(maschine.os, "write", write):
            for panel in range(2):
                dev.send_display(panel, bytes(2048))
            dev.flush_leds()
        self.assertEqual(len(times), 19)
        for before, after in zip(times, times[1:]):
            self.assertAlmostEqual(after - before, maschine.REPORT_INTERVAL)

    def test_chunk_writes(self):
        dev = make_dev()
        writes = []

        def write(fd, data):
            writes.append(data)
            return len(data)

        with patch("quant_pads.maschine.os.write", write):
            self.assertTrue(dev.send_display(1, bytes(2048)))
        self.assertEqual(len(writes), 8)
        for i, w in enumerate(writes):
            self.assertEqual(len(w), 265)
            self.assertEqual(w[0], 0xE1)
            self.assertEqual(w[3], i * 8)


class SlowUnitTest(unittest.TestCase):
    """Firmware 34 takes eight times as long for a picture."""

    def setUp(self):
        self.dev = make_dev()
        self.dev.slow = True
        self.ram = [bytearray(2048), bytearray(2048)]
        self.got, self.ok = [], True
        self.dev._write = self.write

    def write(self, data):
        if not self.ok:
            return False
        self.got.append((data[0] & 1, data[3]//8))
        if data[0] >= 0xE0 and self.got[-1] != getattr(self, "lost", None):
            at = data[3]*32
            self.ram[data[0] & 1][at:at+256] = data[9:]
        return True

    def send(self, display, buf, **kw):
        self.got = []
        sent = self.dev.send_display(display, buf, **kw)
        return sent, len(self.got)

    def test_only_changes_and_one_repair_travel(self):
        a, b = bytearray(2048), bytearray(2048)
        self.assertEqual(self.send(0, a), (True, 8))        # nothing known yet
        self.assertEqual(self.send(0, a), (True, 1))
        self.assertEqual(self.send(1, b), (True, 8))        # the screens are separate
        a[3*256] = 1
        self.assertLessEqual(self.send(0, a)[1], 2)
        self.assertEqual(bytes(self.ram[0]), bytes(a))
        self.assertEqual(self.send(0, a, full=True), (True, 8))

    def test_a_silently_lost_strip_comes_back_during_animation(self):
        a = bytearray(2048)
        self.send(0, a)
        a[5*256:6*256] = b"x"*256
        self.lost = 0, 5
        self.send(0, a)
        self.lost = None
        for i in range(8):                                  # another strip keeps moving
            a[0] = i + 1
            self.send(0, a)
        self.assertEqual(bytes(self.ram[0]), bytes(a))

    def test_a_refused_strip_is_sent_again(self):
        a = bytearray(b"y"*2048)
        self.ok = False
        self.assertFalse(self.send(0, a)[0])
        self.ok = True
        self.assertEqual(self.send(0, a), (True, 8))

    def test_a_quick_unit_gets_whole_pictures(self):
        self.dev.slow = False
        for _ in range(3):
            self.assertEqual(self.send(0, bytes(2048)), (True, 8))

    def test_the_interval_comes_from_the_firmware(self):
        with tempfile.TemporaryDirectory() as base:
            end = Path(base, "hidraw7/ep_02")
            end.mkdir(parents=True)
            Path(base, "hidraw7/device").mkdir()
            for text, slow in (("1ms", True), ("125us", False), ("?", False)):
                (end/"interval").write_text(text + "\n")
                self.assertEqual(maschine.output_interval("/dev/hidraw7", base)
                                 >= maschine.SLOW_PACKET, slow)
            self.assertEqual(maschine.output_interval("/dev/hidraw8", base), 0)


class DisplayRecoveryTest(unittest.TestCase):
    """Simulate the panel RAM, including a lost final strip after a clear."""

    def setUp(self):
        a = self.a = app.App.__new__(app.App)
        a._group_held = {}
        a.dev = make_dev()
        a._mode = "control"
        a.use_screens = True
        a._screens_off = False
        a._splash_until = 0
        a._screen_hash = [None, None]
        a._lcd_repaint_pending = [False, False]
        a._disp_at = [0., 0.]
        a.draw_stats = lambda c: None
        a.draw_right = lambda c, t: c.fill_rect(15, 57, 156, 6)
        self.ram = [bytearray(2048), bytearray(2048)]
        self.counts = [0, 0]
        self.drop = None

    def write(self, fd, data):
        display = data[0] - 0xe0
        offset = data[3] * 32
        self.counts[display] += 1
        if display == 1 and offset == 1792 and self.drop:
            # The panel may miss a report even if the host accepted it.
            result, self.drop = self.drop, None
            return result
        self.ram[display][offset:offset+256] = data[9:]
        return len(data)

    def tick(self, elapsed):
        with patch.object(app.time, "monotonic", return_value=100 + elapsed), \
                patch("quant_pads.maschine.os.write", self.write):
            self.a.update_screens()

    @patch.object(maschine.time, "sleep")
    def test_input_stall_repaints_even_unchanged_panels(self, sleep):
        a = self.a
        dev = a.dev
        a._input_gaps = 0
        with patch.object(maschine.time, "monotonic", return_value=100), \
                patch.object(maschine.os, "write", side_effect=lambda fd, b: len(b)):
            dev.dispatch(pad_report(0, 0))
            dev.flush_leds()
            self.tick(0)
        self.ram[0][:] = bytes([255]) * 2048
        self.ram[1][:] = bytes(2048)
        with patch.object(maschine.os, "write", side_effect=lambda fd, b: len(b)) as send:
            for elapsed in (.1, 1, 5, 15):
                with patch.object(maschine.time, "monotonic", return_value=100 + elapsed):
                    dev.set_pad_rgb(0, elapsed, 0, 0)
                    dev.flush_leds()
                    a._recover_output()
                    a.update_screens()
            send.assert_not_called()
            self.assertTrue(dev._pad_leds_dirty)
            with patch.object(maschine.time, "monotonic", return_value=116):
                dev.dispatch(pad_report(0, 0))
                dev.dispatch(pad_report(0, 0))
                a._recover_output()
                self.tick(16)
                dev.flush_leds()
                a._recover_output()
                dev.flush_leds()
                self.tick(16.1)
            self.assertEqual([c.args[1][0] for c in send.call_args_list], [128, 129, 130])
            self.assertEqual(send.call_args_list[0].args[1][1], 15)
        self.assertEqual(dev.input_gaps, 1)
        self.assertEqual(self.counts, [16, 16])
        self.assertFalse(any(self.ram[0]))
        self.assertTrue(any(self.ram[1]))

    def test_silent_loss_repairs_once_then_stops(self):
        self.tick(0)
        self.a.draw_right = lambda c, t: None
        self.drop = 265
        self.tick(.1)
        self.assertTrue(any(self.ram[1][-256:]))
        self.tick(.2)
        self.assertEqual(self.counts, [8, 16])
        self.tick(1)
        self.assertEqual(self.counts, [16, 16])  # stagger quiet screens
        self.tick(1.1)
        self.assertFalse(any(self.ram[1]))
        self.tick(5)
        self.tick(10)
        self.assertEqual(self.counts, [16, 24])

    def test_short_write_retries_at_next_allowed_frame(self):
        self.tick(0)
        self.a.draw_right = lambda c, t: None
        self.drop = 12
        self.tick(.1)
        self.assertIsNone(self.a._screen_hash[1])
        self.tick(.11)
        self.assertEqual(self.counts, [8, 16])
        self.tick(.15)
        self.assertEqual(self.counts, [8, 24])
        self.assertFalse(any(self.ram[1]))
        self.assertFalse(self.a.dev.dead)

    def test_no_extra_reports_during_animation_or_lock(self):
        for i in range(20):
            self.a.draw_stats = lambda c: c.set(i, 0)
            self.a.draw_right = lambda c, t: c.set(i, 63)
            self.tick(i / 10)
            self.tick(i / 10 + .05)
        self.a._screens_off = True
        self.tick(5)
        self.assertEqual(self.counts, [160, 160])


class BacklightTest(unittest.TestCase):
    def test_screens_dim_with_the_leds(self):
        dev = make_dev()
        with patch.object(maschine.fcntl, "ioctl") as ioctl:
            def sent():
                got = [tuple(c.args[2][8:10]) for c in ioctl.call_args_list]
                ioctl.reset_mock()
                return got
            levels = []
            for percent in range(100, -1, -2):
                dev.brightness = percent / 100
                dev.set_display_backlight(True)
                levels += sent()
            self.assertEqual(levels[:2], [(25, 35)] * 2)            # both LCDs
            self.assertEqual(levels[-4:], [(25, 1)] * 2 + [(0, 0)] * 2)
            self.assertEqual(levels, sorted(levels, reverse=True))
            dev.set_display_backlight(True)
            self.assertFalse(sent())                                # unchanged, nothing sent
            dev.brightness, dev.backlight = 1.0, 50
            dev.set_display_backlight(True)
            self.assertEqual(sent(), [(25, 50)] * 2)
            dev.contrast = 40
            dev.set_display_backlight(True)
            self.assertEqual(sent(), [(40, 50)] * 2)
            dev.set_display_backlight(False)
            self.assertEqual(sent(), [(0, 0)] * 2)


class ControlReportTest(unittest.TestCase):
    def setUp(self):
        self.dev = make_dev()
        a = self.a = app.App.__new__(app.App)
        a.dev = self.dev
        a._screens_off = a._jog_down = a._jog_dirty = False
        a._last_jog_at = a._jog_mute_until = 0
        a._mode = "control"
        a.state = app.hypr.State(monitors=[object()])
        self.dev.on_button = a._on_button
        self.dev.on_encoder = a._on_encoder
        self.dev.dispatch(button_report())
        self.main = maschine.BUTTON_BITS["main"]

    def click(self):
        self.dev.dispatch(button_report(self.main))
        self.dev.dispatch(button_report())

    @patch.object(app.hypr, "_hyprctl", return_value="[]")
    @patch.object(app.hypr, "shutdown")
    def test_power_off_asks_first(self, shutdown, query):
        self.click()
        self.click()                    # the tail of a double click
        shutdown.assert_not_called()
        self.assertTrue(self.a._asking_poweroff(app.clock.now()))
        self.a._poweroff_at -= app.POWEROFF_SECS
        self.click()                    # too late, asks again
        self.a._poweroff_at -= 1
        self.a._on_encoder(0, 1)        # anything else withdraws it
        self.a._on_encoder(0, -1)
        self.a._last_jog_at = 0
        self.click()
        shutdown.assert_not_called()
        self.a._poweroff_at -= 1
        self.click()
        shutdown.assert_called_once_with()

    def test_shift_step_uses_current_report(self):
        with patch.object(self.a, "_switch_mode") as switch:
            self.dev.dispatch(button_report(maschine.BUTTON_BITS["shift"],
                                            maschine.BUTTON_BITS["step"]))
            switch.assert_called_once_with(-1)
            self.dev.dispatch(button_report(maschine.BUTTON_BITS["shift"]))
            self.dev.dispatch(button_report(maschine.BUTTON_BITS["step"]))
            switch.assert_called_with(1)

    @patch.object(app.hypr, "_hyprctl", return_value="[]")
    @patch.object(app.hypr, "shutdown")
    @patch.object(app.hypr, "close_active")
    def test_unmatched_and_twisted_releases_do_nothing(self, close, shutdown, query):
        self.a._on_button("main", False)
        self.dev.dispatch(button_report(self.main))
        release = bytearray(button_report())
        release[8] = 1
        self.dev.dispatch(release)
        close.assert_not_called()
        shutdown.assert_not_called()
        query.assert_not_called()

    @patch.object(app.hypr, "shutdown")
    @patch.object(app.hypr, "close_active")
    def test_power_off_requires_fresh_empty_client_list(self, close, shutdown):
        for reply in ("", "broken", "{}", "null", '[{"pid":1}]', "[]"):
            with patch.object(app.hypr, "_hyprctl", return_value=reply):
                for _ in range(2):
                    self.click()
                    self.a._poweroff_at -= 1       # a second passes
            self.assertEqual(shutdown.call_count, int(reply == "[]"), reply)
        close.assert_not_called()

    @patch.object(app.hypr, "shutdown")
    @patch.object(app.hypr, "close_active")
    def test_clean_click_still_closes_once(self, close, shutdown):
        self.a.state.clients = [object()]
        with patch.object(self.a, "_after_active", return_value=[]):
            self.dev.dispatch(button_report(self.main))
            self.dev.dispatch(button_report())
            self.a._on_button("main", False)
        close.assert_called_once_with()
        shutdown.assert_not_called()


if __name__ == "__main__":
    unittest.main()
