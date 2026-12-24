# SPDX-License-Identifier: GPL-3.0-or-later
"""Power animations on the MK2 display, pad and feature reports."""
import math
import threading
import unittest
from unittest.mock import Mock, patch

from quant_pads import app, lcd, maschine, power, robot


class PowerTest(unittest.TestCase):
    def setUp(self):
        a = self.a = app.App.__new__(app.App)
        a._arrival = power.frames()
        a._farewell = power.frames(bye=True)
        a.use_screens = True
        a._screens_off = a.sleeping = a._dictation = a._b_pending = False
        a.stop = threading.Event()
        a._mode = "control"
        a._audio = Mock()
        a.dev = Mock(dead=False)

    def test_animation_frames_and_all_pads(self):
        for frames in (self.a._arrival, self.a._farewell):
            self.assertGreater(len({right for _, right, _ in frames}), 15)
            for left, right, pads in frames:
                for screen in (left, right):
                    self.assertEqual(len(screen), 2048)
                    self.assertTrue(any(screen))
                self.assertEqual(len(pads), 16)
                self.assertTrue(all(0 <= v <= 127 for rgb in pads for v in rgb))
        for i in range(16):
            self.assertGreater(max(max(p[i]) for _, _, p in self.a._arrival), 80)

    def test_arrival_never_winks(self):
        def crop(f, x, y, w, h):
            buf = self.a._arrival[f][1]
            return [[buf[r*32 + c//8] >> (7-c%8) & 1 for c in range(x, x+w)]
                    for r in range(y, y+h)]

        # Both eyes match on every frame until the sunglasses drop in.
        for f in range(power.WAKE, power.SHADES - 3):
            left, right = crop(f, 109, 8, 15, 29), crop(f, 133, 8, 15, 29)
            # Compare eye rows only: the smile and cheeks are mirrored.
            y = 12 + round(1.5 * math.sin(f * 0.5))
            self.assertEqual(left[y:y+13], right[y:y+13])
            self.assertTrue(any(map(any, left[y:y+13])))
        still = lcd.Canvas()
        robot.sunglasses(still, 128, 19)
        final = self.a._arrival[-1][1]
        self.assertTrue(all(a & b == a for a, b in zip(still.buf, final)))

    def test_wave_only_moves_the_right_mitt(self):
        for f in range(17):
            still = lcd.Canvas()
            robot.draw(still, "idle", 1 + f/power.FPS, "", 0, 0, offset=82)
            robot.sunglasses(still, 128, 19 + round(math.sin(2 * (1 + f/power.FPS))))
            actual = self.a._farewell[f][1]
            changed = {(8*(i%32)+x, i//32)
                       for i, (a, b) in enumerate(zip(still.buf, actual))
                       if a != b for x in range(8) if (a ^ b) & (128 >> x)}
            if f in (0, 16):
                self.assertFalse(changed)
            else:
                self.assertTrue(changed)
                self.assertTrue(all(141 <= x < 188 and 26 <= y <= 56
                                    for x, y in changed))
            if 4 <= f <= 12:
                self.assertTrue(any(x > 165 and y < 31 for x, y in changed))

    def test_farewell_dissolves_to_falling_sunglasses(self):
        for f, y in ((power.DISSOLVE + 5, 18), (power.COLLAPSE - 1, 48)):
            shades = lcd.Canvas()
            robot.sunglasses(shades, 128, y)
            right = self.a._farewell[f][1]
            self.assertTrue(all(a & b == a for a, b in zip(shades.buf, right)))

    def test_pad_drain_before_blackout(self):
        for _, _, pads in self.a._farewell:
            self.assertTrue(all(b >= g >= r for r, g, b in pads))
        self.assertFalse(any(max(rgb) for rgb in self.a._farewell[-1][2]))

    @patch.object(app.time, "monotonic")
    def test_clock_skips_stale_frames_and_reconnect_restarts(self, clock):
        a = self.a
        clock.return_value = 10
        a._begin_boot()
        a.dev.set_display_backlight.assert_called_once_with(True)
        self.assertTrue(a._boot_frame())
        self.assertEqual(a.dev.send_display.call_count, 2)
        clock.return_value = 11
        self.assertTrue(a._boot_frame())
        a.dev.send_display.assert_called_with(1, a._arrival[power.FPS][1])
        clock.return_value = 12
        self.assertFalse(a._boot_frame())
        a._begin_boot()
        a.dev.send_display.assert_called_with(1, a._arrival[0][1])
        self.assertEqual(a._screen_hash, [None, None])

    def test_first_press_takes_over_and_reaches_mode(self):
        a = self.a
        a._mode = "jam"
        a._jam = Mock()
        a._begin_boot()
        a._on_pad(12, True, 0.6)
        self.assertFalse(a._boot_frame())
        a._jam.on_pad.assert_called_once_with(12, True, 0.6)
        a._begin_boot()
        a._on_button("pad_mode", True)
        self.assertFalse(a._boot_frame())
        a._jam.on_button.assert_called_once_with("pad_mode", True)

    @patch.object(app.time, "sleep")
    def test_shutdown_blackout_on_wire(self, sleep):
        # Exercise real HID packing with only the OS boundary mocked.
        a = self.a
        reports = []
        with patch.object(maschine.os, "open", return_value=123), \
                patch.object(maschine.MaschineMK2, "_display_cfg", return_value=(25, 35)):
            a.dev = maschine.MaschineMK2("dummy")
        def capture(data):
            reports.append(data)
            return True

        a.dev._write = capture
        a.dev.close = Mock()
        a.dev.set_button_led("play", 90)
        a.dev.set_group_rgb(1, 50, 20, 10)
        a.dev.set_button_led("control", 40)
        with patch.object(maschine.fcntl, "ioctl") as feature:
            a.shutdown()
        self.assertEqual(sleep.call_count, power.BYE)
        self.assertTrue(any(r[0] == 0x80 and any(r[1:]) for r in reports))
        for code in (0x80, 0x81, 0x82):
            last = [r for r in reports if r[0] == code][-1]
            self.assertFalse(any(last[1:]))
        for code in (0xe0, 0xe1):
            chunks = [r[9:] for r in reports if r[0] == code]
            self.assertEqual(b"".join(chunks[-8:]), power.BLANK)
            self.assertEqual(b"".join(chunks[:8]), a._farewell[0][code-0xe0])
        self.assertEqual([c.args[2][0] for c in feature.call_args_list], [0xf8, 0xf9])
        self.assertTrue(all(c.args[2][8:10] == bytes(2) for c in feature.call_args_list))
        a.dev.close.assert_called_once()

    @patch.object(app.time, "sleep")
    def test_locked_or_sleeping_never_relights(self, sleep):
        for flag in ("_screens_off", "sleeping"):
            a = self.a
            setattr(a, flag, True)
            a._begin_boot()
            a.shutdown()
            setattr(a, flag, False)
        sleep.assert_not_called()
        a.dev.set_pad_rgb.assert_not_called()
        for call in a.dev.send_display.call_args_list:
            self.assertEqual(call.args[1], power.BLANK)
        for call in a.dev.set_display_backlight.call_args_list:
            self.assertFalse(call.args[0])

    @patch.object(app.time, "sleep")
    def test_no_screens_keeps_pad_sequence(self, sleep):
        a = self.a
        a.use_screens = False
        a._begin_boot()
        a.shutdown()
        a.dev.send_display.assert_not_called()
        a.dev.set_display_backlight.assert_not_called()
        self.assertTrue(a.dev.set_pad_rgb.called)

    @patch.object(app.time, "sleep")
    def test_unplug_skips_farewell(self, sleep):
        self.a.dev.dead = True
        self.a.shutdown()
        sleep.assert_not_called()
        self.a.dev.send_display.assert_not_called()
        self.a.dev.close.assert_called_once()
