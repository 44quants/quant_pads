# SPDX-License-Identifier: GPL-3.0-or-later
"""Drive the naval game through the shell, without hardware or sleeping."""
import unittest
from unittest.mock import patch

from quant_pads.games import GamesMode, deep_signal as sea
from test_games import FakeDev
from test_screens import BIG, SMALL, CheckedCanvas


class DeepSignalTest(unittest.TestCase):
    def setUp(self):
        self.now = 100.0
        self.mode = GamesMode(FakeDev(), SMALL, BIG)
        self.mode._engine = None
        self.mode.on_encoder(0, 2)
        self.mode.on_button("group_E", True)
        self.mode.on_encoder(0, -1)
        self.assertEqual(self.mode._players, 2)
        self.mode.on_button("play", True)
        self.g = self.mode._game
        self.g.clock = lambda: self.now

    def button(self, i=8):
        self.mode.on_button(f"display{i}", True)

    def pad(self, i):
        self.mode.on_pad(i, True, 1)

    def render(self):
        left, right = CheckedCanvas(), CheckedCanvas()
        with patch("time.monotonic", return_value=self.now):
            self.mode.tick(0)
            self.mode.update_buttons()
            self.mode.update_pads()
            self.mode.draw_left(left, self.now)
            self.mode.draw_right(right, self.now)
        self.assertFalse(any("~" in s for s in left.labels + right.labels))
        return left, right

    def assert_water(self):
        self.render()
        self.assertEqual(set(self.mode.dev.pads.values()), {sea.OCEANS[self.g.current]})

    def deploy(self, a, b):
        self.button()
        self.pad(a)
        self.button()
        self.mode.on_encoder(1, 1)
        self.pad(b)
        self.button()
        self.assert_water()

    def battle(self):
        self.deploy(0, 6)
        self.deploy(2, 8)
        self.assertEqual(self.g.stage, "pass")
        self.button()
        self.assert_water()

    def test_step_forward_only_duplicates_next(self):
        def step():
            self.mode.on_button("transport_right", True)
            self.mode.on_button("transport_right", False)

        self.render()
        self.assertFalse(self.mode.dev.buttons["transport_right"])
        step()
        self.assertEqual(self.g.stage, "privacy")
        self.deploy(0, 6)
        self.button()
        for cell in (2, 8):
            self.pad(cell)
            self.render()
            self.assertTrue(self.mode.dev.buttons["display8"])
            self.assertFalse(self.mode.dev.buttons["transport_right"])
            step()
            self.assertEqual(self.g.anchor, cell)
            self.button()
        for cell in (2, 15, 0):
            left, _ = self.render()
            self.assertIn("NEXT or STEP >", left.labels)
            self.assertTrue(self.mode.dev.buttons["transport_right"])
            step()
            self.render()
            self.assertEqual(self.g.stage, "aim")
            self.assertFalse(self.mode.dev.buttons["transport_right"])
            self.pad(cell)
            step()
            self.assertEqual(self.g.stage, "flight")
            self.now += 3
        self.render()
        self.assertTrue(self.mode.dev.buttons["transport_right"])
        self.mode.on_button("play", True)
        self.render()
        self.assertFalse(self.mode.dev.buttons["transport_right"])

    def test_blind_handoff_and_editing(self):
        self.pad(0)
        self.assert_water()
        self.assertIsNone(self.g.anchor)
        self.assertIn("P2 look away!", self.render()[0].labels)
        self.assertTrue(self.mode.dev.buttons["display8"])
        self.button()
        self.pad(15)
        self.assertEqual(self.g.preview(), {14, 15})
        self.mode.on_encoder(1, 1)
        self.assertEqual(self.g.preview(), {11, 15})
        self.button()
        self.pad(11)
        self.render()
        self.assertFalse(self.mode.dev.buttons["display8"])
        self.assertTrue(self.mode.dev.buttons["display5"])
        self.button()
        self.assertEqual(len(self.g.fleets[0]), 1)
        self.mode.on_encoder(1, -1)
        self.button(5)
        self.assertEqual(self.g.preview(), {11, 15})
        self.button()
        self.pad(0)
        self.button()
        self.assert_water()
        self.assertIn("P1 look away!", self.render()[0].labels)
        self.button()
        self.assert_water()
        self.pad(11)
        self.render()
        self.assertGreater(self.mode.dev.pads[11][0], 0)
        self.assertFalse(self.g.overlaps())

    def shoot(self, cell, expected):
        p = self.g.current
        self.pad(cell)
        self.pad((cell+1) % 16)
        self.button()
        self.assertEqual(self.g.target, cell)
        self.assertNotIn(cell, self.g.shots[p])
        for frame in range(48):
            self.now = self.g.launched + frame*0.05
            self.render()
            if frame < 23:
                self.assertNotIn(cell, self.g.shots[p])
        self.assertEqual(self.g.shots[p][cell], expected)
        self.assertEqual(self.mode.dev.pads[cell], getattr(sea, expected.upper()))
        board = self.mode.dev.pads.copy()
        self.now += 0.1
        self.render()
        if not self.g.over:
            self.assertEqual(self.g.stage, "pass")
            self.pad(0)
            self.now += 30
            left, right = self.render()
            self.assertEqual(self.mode.dev.pads, board)
            self.assertEqual(self.g.current, p)
            self.assertIn("NEXT", right.labels)
            prompt = f"Pass to P{2-p}" if expected == "miss" else "Shoot again!"
            self.assertIn(prompt, left.labels)
            self.button()
            self.assertEqual(self.g.current, 1-p if expected == "miss" else p)
            self.assertEqual(self.g.stage, "aim")
            self.render()
            if expected != "miss":
                self.assertEqual(self.mode.dev.pads, board)

    def test_ocean_follows_turn_and_sonar_fades_to_player_blue(self):
        self.battle()
        self.assertEqual(self.mode.dev.pads[0], (0, 27, 105))
        self.shoot(15, "miss")
        dark = self.mode.dev.pads[0]
        self.assertEqual(dark, sea.OCEANS[1])
        self.assertLess(dark[2], sea.OCEANS[0][2])
        self.assertGreater(dark[2], sea.MISS[2])
        self.mode.on_encoder(5, 1)
        self.assertEqual(self.g.pad_color(2, self.now), sea.SONAR)
        self.assertLess(self.g.pad_color(2, self.now+2.39)[2], sea.OCEANS[0][2])
        self.assertEqual(self.g.pad_color(2, self.now+2.5), dark)
        self.shoot(0, "hit")
        self.assertEqual(self.mode.dev.pads[2], dark)
        self.shoot(14, "miss")
        self.assertEqual(self.mode.dev.pads[2], sea.OCEANS[0])
        self.assertEqual(self.mode.dev.pads[15], sea.MISS)

    def test_sonar_only_one_sector_and_no_shift_leak(self):
        self.battle()
        self.mode.on_encoder(5, 1)
        self.button(5)
        self.mode.on_encoder(5, 2)
        self.button(5)
        self.assertEqual(self.g.scans, [(1, True), None])
        self.assertIn("ECHO", self.render()[1].labels)
        for half in (0, 1):
            c = CheckedCanvas()
            self.mode.draw_info(c, half)
            self.assertFalse(any("ECHO" in s or "Top right" in s for s in c.labels))
        self.shoot(2, "hit")
        self.assertIn("ECHO", self.render()[1].labels)
        self.shoot(14, "miss")
        self.assert_water()
        self.shoot(15, "miss")
        self.assertEqual(self.mode.dev.pads[2], sea.HIT)
        self.assertEqual(self.mode.dev.pads[14], sea.MISS)
        self.assertIn("ECHO", self.render()[1].labels)

    def test_sonar_is_a_snapshot_without_positions_or_counts(self):
        self.battle()
        self.mode.on_encoder(5, 1)
        self.now += 0.3
        self.assertIn("PING", self.render()[1].labels)
        self.button(5)
        self.now += 0.3
        actual = self.render()
        self.assertEqual(self.g.stage, "aim")
        self.assertNotIn("PING", actual[1].labels)
        self.assertIn("ECHO", actual[1].labels)
        self.assertEqual(actual[1].labels.count("?"), 4)
        pads = self.mode.dev.pads.copy()
        self.assertEqual({i for i, rgb in pads.items() if rgb != sea.OCEANS[self.g.current]}, {2, 3, 6, 7})
        # Same echo for one section in another position or two sections.
        self.g.fleets[1] = [{6, 10}, {8, 12}]
        self.g.scans[0] = None
        self.now -= 0.3  # compare the same frame of the desk animation
        self.button(5)
        self.now += 0.3
        other = self.render()
        self.assertEqual([c.buf for c in actual], [c.buf for c in other])
        self.assertEqual(pads, self.mode.dev.pads)
        self.shoot(6, "hit")
        self.assertIn("ECHO", self.render()[1].labels)

    def test_empty_sector_and_last_unknown_pad(self):
        self.battle()
        self.g.shots[0] = {0: "miss", 1: "miss", 4: "miss"}
        self.assertIn("Need 2+ blue pads", self.render()[1].labels)
        self.button(5)
        self.assertIsNone(self.g.scans[0])
        self.mode.on_encoder(5, -1)
        self.button(5)
        self.assertIn("NO ECHO", self.render()[1].labels)
        self.assertEqual(self.g.shots[0][0], "miss")

    def test_animation_repeated_shot_and_victory(self):
        self.battle()
        self.shoot(3, "hit")
        self.pad(3)
        self.assertEqual(self.g.stage, "aim")
        self.assertIn("Already fired", self.render()[0].labels)
        self.shoot(2, "sunk")
        self.assertEqual(self.g.shots[0][3], "sunk")
        self.shoot(12, "hit")
        self.shoot(15, "miss")
        self.shoot(0, "hit")
        self.shoot(1, "sunk")
        self.shoot(15, "miss")
        self.shoot(8, "sunk")
        self.assertEqual(self.mode._state, "over")
        self.assertEqual(self.g.winner(), 0)
        self.assertEqual(self.g.scores, [2, 1])
        self.assertIn("P1 WINS!", self.render()[0].labels)
        self.assertEqual(self.mode.dev.pads[12], sea.SUNK)

    def test_short_explosion_and_audible_sinking_tail(self):
        import numpy as np
        from quant_pads import synth

        def render(event):
            audio = np.zeros(round(synth.SR * sea.AFTERMATH))
            for voice, pitch, velocity, delay in self.g.SOUNDS[event]:
                start = round(delay * synth.SR)
                buf = getattr(synth, voice)(velocity, pitch=pitch)
                # Game voices share a choke group. Each cue replaces the last.
                audio[start:] = 0
                audio[start:start+len(buf)] = buf * velocity**1.5
            return audio

        hit, sunk = render("hit"), render("sunk")
        for audio in (hit, sunk):
            self.assertGreater(audio[:synth.SR//10].std(), 0.08)
            self.assertFalse(audio[round(1.23*synth.SR):].any())
        self.assertFalse(hit[round(0.35*synth.SR):].any())
        self.assertGreater(sunk[round(0.8*synth.SR):synth.SR].std(), 0.01)
