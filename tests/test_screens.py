# Copyright (C) 2026 Krzysztof Suchcicki
# SPDX-License-Identifier: AGPL-3.0-or-later

"""Layout and data checks at the MK2's native two font sizes."""
import time
import unittest
from types import SimpleNamespace
from unittest import mock

import numpy as np

from quant_pads import (activity, app, audio, console, dashboard, games, jam, kits, lcd,
                        robot, stats, ui)


def font(height):
    return lcd.Font([bytes([255])*height]*256, 8, height)


SMALL, BIG = font(8), font(16)
DEV = SimpleNamespace(brightness=1)


class CheckedCanvas(lcd.Canvas):
    """Catch overlaps even when the real glyph has blank edge pixels."""
    def __init__(self):
        super().__init__()
        self.labels = []
        self.cells = set()

    def text(self, x, y, s, font, on=True):
        self.labels.append(s)
        w = len(lcd.display_text(s))*(font.width+1)-1
        if not (0 <= x and x+w <= 256 and 0 <= y and y+font.height <= 64):
            raise AssertionError((s, x, y, w))
        region = {(i, j) for i in range(x, x+w) for j in range(y, y+font.height)}
        if self.cells.intersection(region):
            raise AssertionError((s, self.labels))
        self.cells.update(region)
        super().text(x, y, s, font, on)


class DashboardTest(unittest.TestCase):
    def test_device_counts_and_page_coverage(self):
        for count in (*range(10), 12, 16, 17, 128):
            sample = stats.Sample(cpu=100, ram_used=32, ram_total=32,
                                  gpus=[stats.Gpu(f"G{i}", 100, 12288, 24576)
                                        for i in range(count)])
            seen = []
            for page in range(max(1, (count+7)//8)):
                c = CheckedCanvas()
                dashboard.draw(c, SMALL, sample, 4*page)
                self.assertEqual(c.labels[:4], ["CPU", "100%", "RAM", "100%"])
                if count:
                    self.assertIn("VRAM", c.labels)
                    self.assertIn("50%", c.labels)
                else:
                    self.assertIn("NET", c.labels)
                    self.assertIn("DISK", c.labels)
                seen.extend(s for s in c.labels if s.startswith("G") and s[-1].isdigit())
            prefix = "GPU" if count <= 4 else "G"
            self.assertEqual(seen, [f"{prefix}{i}" for i in range(count)])

    def test_memory_is_weighted_and_unknown_is_not_zero(self):
        c = CheckedCanvas()
        dashboard.draw(c, SMALL, stats.Sample(gpus=[
            stats.Gpu("G0", 8, 4096, 4096), stats.Gpu("G1", 50, 0, 12288),
            stats.Gpu("G2")]), 0)
        self.assertIn("4.0/4G", c.labels)
        self.assertIn("4.0/16G", c.labels)
        self.assertIn("25%", c.labels)
        self.assertIn("--", c.labels)

    def test_multiple_backends_and_multi_digit_cards(self):
        paths = ["/sys/class/drm/card"+n for n in ("10", "0-HDMI-A-1", "2")]
        with mock.patch.object(stats.glob, "glob", return_value=paths), \
             mock.patch.object(stats.shutil, "which", return_value="nvidia-smi"), \
             mock.patch.object(stats, "_read_int", return_value=12), \
             mock.patch.object(stats, "Nvml", side_effect=OSError), \
             mock.patch.object(stats.subprocess, "run") as query:
            monitor = stats.SystemStats()
            self.assertEqual(monitor._amdgpu, [paths[2]+"/device", paths[0]+"/device"])
            query.return_value.stdout = "35, 12288, 24576\n"
            self.assertEqual([g.name for g in monitor._gpus()], ["G0", "G1", "G2"])
            query.side_effect = OSError()
            self.assertEqual(len(monitor._gpus()), 2)


class PanelTest(unittest.TestCase):
    def test_workspace_and_expanded_glyphs(self):
        a = app.App.__new__(app.App)
        a.font_s, a.font = SMALL, BIG
        a.focused_monitor = lambda: SimpleNamespace(active_ws=10)
        a.ws_agents = {}
        for n in range(10):
            a.state = SimpleNamespace(clients=[
                SimpleNamespace(workspace_id=10, address=i, x=i, y=0,
                                title=str(i)+"ß…"*20, klass="test") for i in range(n)])
            c = CheckedCanvas()
            a.draw_right(c, 2)
            if n > 7:
                self.assertIn(f"+{n-6} more", c.labels)
            if n == 0:
                self.assertIn("WORKSPACE 10", c.labels)
        c = CheckedCanvas()
        ui.label(c, 220, 0, 36, "Aß…", SMALL)
        self.assertEqual(c.labels, ["Ass~"])

    def test_clock_panel(self):
        def shot(stamp, ws=4):
            now = time.mktime(time.strptime(stamp[:19], "%Y-%m-%d %H:%M:%S"))
            c = CheckedCanvas()
            console.clock_panel(c, SMALL, ws, now + float(stamp[19:] or 0))
            for y in range(64):   # the terminal keeps its 96 pixels
                self.assertFalse(any(c.buf[y*32:y*32+13]), y)
            return c
        c = shot("2027-01-01 23:58:07")
        self.assertEqual(c.labels, ["WORKSPACE 4", "FRI", "2027-01-01", "W53"])
        shot("2026-12-25 00:00:00", 2**31-1)
        # Hours, minutes and seconds all change the picture.
        looks = {bytes(shot(s).buf) for s in (
            "2026-12-25 11:58:07", "2026-12-25 12:58:07",
            "2026-12-25 11:59:07", "2026-12-25 11:58:08")}
        self.assertEqual(len(looks), 4)
        # Only a digit that changed is scrambled, and it settles.
        rows = lambda c, x0, x1: [bytes(c.buf[y*32+x0:y*32+x1]) for y in range(16, 44)]
        early, late = shot("2026-12-25 11:59:00.12"), shot("2026-12-25 11:59:01.12")
        self.assertEqual(rows(early, 13, 23), rows(late, 13, 23))
        self.assertNotEqual(rows(early, 23, 26), rows(late, 23, 26))

    def test_working_timer_fits_the_rule(self):
        for mode in ("active", "relief"):
            for secs in (0, 3599, 35999, 86399, 86400*99):
                c = CheckedCanvas()
                robot.caption(c, "Codex", mode, "", 0, BIG, SMALL, "codex", secs)
                self.assertIn(activity.stopwatch(secs), c.labels)

    def test_audio_metadata_and_controls(self):
        m = audio.AudioMode(DEV, SMALL, BIG)
        m._button_caption = lambda name: "ABCDEFG"
        for half in (0, 1):
            m.draw_info(CheckedCanvas(), half)
            m._gains = [-12, 12]*4
            m._draw_eq(CheckedCanvas(), half)
        m._meta = {"title": "Œuvre…"*20, "artist": "X"*80,
                   "album": "Y"*40, "length": 86400}
        m._pos = 86000
        pages = []
        for t in (10, 12):
            c = CheckedCanvas()
            m.draw_left(c, t)
            pages.append(c.labels[1])
            m.draw_right(CheckedCanvas(), t)
        self.assertNotEqual(*pages)

    def test_game_screens_and_private_peek(self):
        m = games.GamesMode(DEV, SMALL, BIG)
        m._players = 4
        m._target = 99
        for slot in games.GAMES:
            m._slot = slot
            m._state = "setup"
            c = CheckedCanvas()
            m.draw_left(c, 12)
            icon = m._game_cls().ICON
            self.assertEqual(len(icon), 50)
            self.assertTrue(all(len(row) == 50 and set(row) <= {".", "#"}
                                for row in icon))
            for line in m._game_cls().rules:
                self.assertIn(line, c.labels)
            m.draw_right(CheckedCanvas(), 12)
            m._game = m._new_game()
            m._state = "running"
            m.draw_right(CheckedCanvas(), 12)
            m._game.scores = [103, 99, -10, 8]
            m._game.over = True
            m._state = "over"
            c = CheckedCanvas()
            m.draw_right(c, 12)
            self.assertIn("103", c.labels)
            for half in (0, 1):
                c = CheckedCanvas()
                m.draw_info(c, half)
                self.assertNotIn("103", c.labels)

    def test_jam_peek_legends(self):
        j = jam.JamMode(DEV, SMALL, BIG)
        j._last_hit_pad = 0
        for active in (False, True):
            c = CheckedCanvas()
            j.draw_info(c, 0)
            self.assertEqual(c.labels[:8], ["Reset", "Tune", "Reset", "Decay",
                                            "Reset", "Attack", "Reset", "Snappy"])
            self.assertEqual(c.labels[8:], [
                "Pad 13 stays selected" if active else "A-H pick a kit. Hit a pad.",
                "Knobs 1-6 shape, keys reset", "Jog wheel sets the volume",
                "ERASE twice resets kit A"])
            self.assertFalse(any("~" in label for label in c.labels))
            c = CheckedCanvas()
            j.draw_info(c, 1)
            self.assertEqual(c.labels[:4], ["Reset", "Drive", "Reset", "Pan"])
            self.assertEqual(c.labels[4:8], ["Master", "Gain", "Unpin", "Dim/Lk"]
                             if active else ["Gain", "Master", "Pin", "Dim/Lk"])
            self.assertFalse(any("~" in label for label in c.labels))
            self.assertIn("Turn 7 for pad volume" if active else "Press 7 for pad volume",
                          c.labels)
            if active:
                self.assertIn("P13  GAIN  -6.0 dB", c.labels)
            j.on_button("display8", True)
            j.on_button("display7", True)
            j.on_encoder(7, -12 * jam.KNOB_TICKS)

    def test_jam_names_the_last_voice(self):
        j = jam.JamMode(DEV, SMALL, BIG)
        j._last_hit_pad, j._last_vel = 12, 0.5
        c = CheckedCanvas()
        j.draw_left(c, 0)
        self.assertIn("P1 KICK", c.labels)
        self.assertIn("+0.0dB", c.labels)
        for idx, kit in enumerate(kits.KITS):
            j._kit = idx
            for pad in range(16):
                j._pinned = pad
                c = CheckedCanvas()
                j.draw_left(c, 0)
                self.assertFalse(any("~" in label for label in c.labels), kit["name"])

    def test_no_label_is_cut_in_game_setup(self):
        for slot in games.GAMES:
            m = games.GamesMode(DEV, SMALL, BIG)
            m._slot = slot
            c = CheckedCanvas()
            m.draw_right(c, 1)
            self.assertFalse(any("~" in label for label in c.labels), c.labels)

    def test_jam_reset_prompts(self):
        j = jam.JamMode(DEV, SMALL, BIG)
        for expected, peek in [("ERASE again resets A", "Press ERASE to reset kit A"),
                               ("Kit A restored", "Kit A restored")]:
            j.on_button("erase", True)
            j.on_button("erase", False)
            c = CheckedCanvas()
            j.draw_left(c, 0)
            self.assertIn(expected, c.labels)
            c = CheckedCanvas()
            j.draw_info(c, int(expected == "Kit A restored"))
            self.assertIn(peek, c.labels)

    def test_jam_knob_readout_and_scope(self):
        j = jam.JamMode(DEV, SMALL, BIG)
        j._last_hit_pad = 12
        for idx in range(len(kits.KITS)):
            j._kit = idx
            j.draw_left(CheckedCanvas(), 10)
            for half in (0, 1):
                j.draw_info(CheckedCanvas(), half)
        for knob in range(1, 7):
            j.on_encoder(knob, 3 * jam.KNOB_TICKS)
        c = CheckedCanvas()
        j.draw_left(c, 10)
        self.assertIn("P1  PAN  +0.06", c.labels)
        j.engine._scope[:] = np.linspace(-1, 1, 1024)
        j.engine._peak = [1, 0]
        c = CheckedCanvas()
        j.draw_right(c, 10)
        pixels = np.unpackbits(np.frombuffer(c.buf, dtype=np.uint8)).reshape(64, 256)
        self.assertTrue(pixels[60, 0] and pixels[4, 223])
        self.assertGreater(pixels[:50, 230:242].sum(), pixels[:50, 243:].sum())
