# Copyright (C) 2025 Krzysztof Suchcicki
# SPDX-License-Identifier: GPL-3.0-or-later

"""Protocol unit tests — no hardware needed."""

import threading
import unittest
from unittest.mock import patch

from quant_pads import maschine


def make_dev():
    dev = maschine.MaschineMK2.__new__(maschine.MaschineMK2)
    dev.path = "/dev/null"
    dev.fd = -1
    dev.dead = False
    dev._wlock = threading.Lock()
    dev._pad_leds = bytearray(48)
    dev._group_leds = bytearray(56)
    dev._button_leds = bytearray(31)
    dev._pad_leds_dirty = dev._group_leds_dirty = dev._button_leds_dirty = True
    dev._prev_buttons = bytes(7)
    dev._pad_pressed = [False] * 16
    dev._pad_hot = [False] * 16
    dev._enc_values = [0] * 9
    dev._enc_init = False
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

    def test_group_rgb_six_bytes(self):
        dev = make_dev()
        dev.set_group_rgb(0, 1, 2, 3)  # group A
        self.assertEqual(tuple(dev._group_leds[0:6]), (1, 2, 3, 1, 2, 3))


class DisplayTest(unittest.TestCase):
    def test_chunk_writes(self):
        dev = make_dev()
        writes = []
        with patch("quant_pads.maschine.os.write", lambda fd, d: writes.append(d)):
            dev.send_display(1, bytes(2048))
        self.assertEqual(len(writes), 8)
        for i, w in enumerate(writes):
            self.assertEqual(len(w), 265)
            self.assertEqual(w[0], 0xE1)
            self.assertEqual(w[3], i * 8)


if __name__ == "__main__":
    unittest.main()
