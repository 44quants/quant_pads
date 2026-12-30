# Copyright (C) 2026 Krzysztof Suchcicki
# SPDX-License-Identifier: AGPL-3.0-or-later

"""MK2 agent display tests without a USB device."""
import unittest

from quant_pads import lcd, console


class ConsoleTest(unittest.TestCase):
    def test_animation_stays_in_its_panel(self):
        class Panel(lcd.Canvas):
            def set(self, x, y, on=True):
                if not (0 <= x < 96 and 0 <= y < 64):
                    raise AssertionError((x, y))
                super().set(x, y, on)

        scenes = [("idle", g) for g in ("shell", "", "look", "standby", "ok", "error", "locked")]
        scenes += [("active", ""), ("relief", "")]
        for mode, gesture in scenes:
            frames = set()
            for step in range(38):
                c = Panel()
                console.draw(c, mode, step / 10, gesture, step / 37)
                frames.add(bytes(c.buf))
            self.assertGreater(len(frames), 2, gesture or mode)

    def test_console_symbols_are_distinct_inside_the_chip(self):
        symbols = set()
        for gesture in ("", "look", "locked", "error", "ok"):
            c = lcd.Canvas()
            console.draw(c, "idle", 1, gesture)
            symbols.add(tuple(bytes(c.buf[i:i+8]) for i in range(16*32+2, 50*32, 32)))
        self.assertEqual(len(symbols), 5)
