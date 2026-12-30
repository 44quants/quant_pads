# Copyright (C) 2026 Krzysztof Suchcicki
# SPDX-License-Identifier: AGPL-3.0-or-later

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
        self.assertEqual(set(self.mode.dev.pads.values()), {sea.OCEAN})

    def deploy(self, a, b):
        self.assertEqual(self.g.stage, "place")
        self.assertNotIn("READY", self.render()[1].labels)
        self.pad(a)
        self.button()
        self.mode.on_encoder(1, 1)
        self.pad(b)
        self.button()
        self.assert_water()

    def ready(self):
        self.assertEqual(self.g.stage, "ready")
        self.assertIn("READY", self.render()[1].labels)
        self.assertTrue(self.mode.dev.buttons["display8"])
        self.now += 10
        self.pad(3)
        self.button(5)
        self.assert_water()
        self.assertEqual(self.g.shots, [{}, {}])
        self.assertEqual(self.g.stage, "ready")
        self.button()
        self.assertEqual(self.g.stage, "swarm")

    def swarm(self):
        g = self.g
        self.assertEqual(g.stage, "swarm")
        fleet = sea.FLEET[1-g.current]
        boards = []
        for offset in (0, .24, .48, .72, .96):
            self.now = g.turn_at + offset
            self.pad(5)
            self.button()
            self.mode.on_button("transport_right", True)
            left, right = self.render()
            self.assertIn(f"PLAYER {g.current+1}", left.labels)
            self.assertNotIn("NEXT", right.labels)
            self.assertFalse(self.mode.dev.buttons["transport_right"])
            self.assertEqual(g.stage, "swarm")
            lit = {i for i, rgb in self.mode.dev.pads.items() if rgb == fleet}
            self.assertEqual(len(lit), 4)
            boards.append(lit)
        self.assertEqual(len(set(map(frozenset, boards))), 5)
        self.now = g.turn_at + sea.SWARM - .05
        self.render()
        for i, rgb in self.mode.dev.pads.items():
            if i not in g.shots[g.current]:
                self.assertNotEqual(rgb, fleet)
        self.now = g.turn_at + sea.SWARM + .01
        self.render()
        self.assertEqual(g.stage, "aim")

    def battle(self):
        self.deploy(0, 6)
        self.deploy(2, 8)
        self.ready()
        self.assertEqual(self.g.current, 0)
        self.swarm()
        self.assert_water()

    def test_swarm_never_discloses_positions(self):
        self.assertEqual(self.g.name, "SHIPS")
        self.deploy(0, 6)
        self.deploy(2, 8)
        self.ready()
        def animation():
            return [[self.g.pad_color(i, self.now + t/40) for i in range(16)]
                    for t in range(round(40 * sea.SWARM))]
        frames = animation()
        self.g.fleets[1] = [{0, 4}, {13, 14}]
        self.assertEqual(animation(), frames)
        self.assertEqual(frames[0].count(sea.FLEET[1]), 4)
        self.assertNotEqual(frames[-1], [sea.OCEAN]*16)

    def test_blind_handoff_and_editing(self):
        self.assert_water()
        self.assertIsNone(self.g.anchor)
        self.assertIn("P2 look away!", self.render()[0].labels)
        self.assertFalse(self.mode.dev.buttons["display8"])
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
        self.assertFalse(self.mode.dev.buttons["display8"])
        self.pad(11)
        self.render()
        self.assertEqual(self.mode.dev.pads[11][0], 0)
        self.assertGreater(self.mode.dev.pads[11][1], 0)
        self.assertFalse(self.g.overlaps())

    def shoot(self, cell, expected):
        p = self.g.current
        self.pad(cell)
        self.pad((cell+1) % 16)
        self.button()
        self.assertEqual(self.g.target, cell)
        self.assertNotIn(cell, self.g.shots[p])
        self.now = self.g.launched + sea.FLIGHT - .01
        self.render()
        self.assertNotIn(cell, self.g.shots[p])
        for offset in (.01, sea.BLINK + .01, 2*sea.BLINK + .01):
            self.now = self.g.launched + sea.FLIGHT + offset
            self.render()
            self.assertEqual(self.g.stage, "impact")
            self.assertEqual(self.g.shots[p][cell], expected)
            self.pad(9)
            self.assertEqual(self.g.target, cell)
            color = sea.MISS if expected == "miss" else (
                sea.RED if expected == "hit" and sea.BLINK < offset < 2*sea.BLINK
                else sea.FLEET[1-p])
            self.assertEqual(self.mode.dev.pads[cell], color)
            if expected == "sunk":
                for i in self.g._ship():
                    self.assertEqual(self.mode.dev.pads[i], color)
        self.now = self.g.launched + sea.FLIGHT + sea.AFTERMATH[expected] + .01
        self.render()
        if expected == "miss":
            self.assertEqual(self.g.current, 1-p)
            self.swarm()
        else:
            self.assertEqual(self.g.current, p)
            self.assertEqual(self.g.stage, "over" if self.g.over else "aim")
            if expected == "sunk":
                self.assertEqual(self.mode.dev.pads[cell], sea.FLEET[1-p])

    def test_shared_water_independent_boards_and_second_player_win(self):
        self.battle()
        self.assertEqual(sea.FLEET, ((127, 48, 0), (0, 127, 127)))
        self.shoot(0, "miss")
        self.assert_water()
        self.mode.on_encoder(5, 1)
        self.assertEqual(self.g.pad_color(2, self.now), sea.SONAR)
        self.assertEqual(self.g.pad_color(2, self.now+sea.SONAR_DURATION+.1), sea.OCEAN)
        self.shoot(0, "hit")
        self.assertEqual(self.mode.dev.pads[1], sea.OCEAN)
        self.shoot(14, "miss")
        self.assertEqual(self.mode.dev.pads[0], sea.MISS)
        self.assertEqual(self.mode.dev.pads[14], sea.OCEAN)
        self.shoot(15, "miss")
        self.assertEqual(self.mode.dev.pads[14], sea.MISS)
        self.shoot(1, "sunk")
        self.shoot(10, "hit")
        self.shoot(6, "sunk")
        self.assertEqual(self.g.winner(), 1)
        self.assertEqual(self.g.scores, [0, 2])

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
        self.assertIn(self.mode.dev.pads[2], (sea.FLEET[1], sea.RED))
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
        self.assertEqual({i for i, rgb in pads.items() if rgb != sea.OCEAN}, {2, 3, 6, 7})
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
        self.assertEqual(self.mode.dev.pads[12], sea.FLEET[1])

    def test_short_explosion_and_audible_sinking_tail(self):
        import numpy as np
        from quant_pads import synth

        def render(event):
            audio = np.zeros(round(synth.SR * sea.AFTERMATH["sunk"]))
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
