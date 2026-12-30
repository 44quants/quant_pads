# Copyright (C) 2026 Krzysztof Suchcicki
# SPDX-License-Identifier: AGPL-3.0-or-later

"""Memory game logic: the whole state machine is deterministic given
a seeded rng — pairs form, turns pass, the reveal window locks input,
the board completes exactly when all 8 pairs are matched."""

import random
import time
import unittest
from unittest import mock

from quant_pads.games import memory


def fresh_game(players=2, seed=42):
    g = memory.MemoryGame(rng=random.Random(seed))
    g.start(players)
    g.chord_lock = 0.0    # tests choreograph instant sequences
    return g


def pairs_of(g):
    """pad indices grouped by their hidden color"""
    out = {}
    for idx, color in enumerate(g.board):
        out.setdefault(color, []).append(idx)
    return out


def play_pair(g, pair):
    """pick both pads of a matched pair, ticking the clock between"""
    g.on_pad(pair[0])
    g.on_pad(pair[1])


class MemoryBoardTest(unittest.TestCase):
    def test_board_is_eight_pairs(self):
        g = fresh_game()
        counts = {}
        for color in g.board:
            counts[color] = counts.get(color, 0) + 1
        self.assertEqual(sorted(counts.values()), [2] * 8)
        self.assertEqual(len(g.board), 16)

    def test_pair_colors_are_distinct(self):
        self.assertEqual(len(set(memory.PAIR_COLORS)), 8)

    def test_starts_face_down(self):
        g = fresh_game()
        mono = time.monotonic()
        for i in range(16):
            self.assertEqual(g.pad_color(i, mono), (0, 0, 0))


class MemoryRulesTest(unittest.TestCase):
    def test_match_scores_and_keeps_turn(self):
        g = fresh_game()
        pair = pairs_of(g)[g.board[0]][:1] + [0]
        pair = sorted(pairs_of(g)[g.board[0]])
        play_pair(g, pair)
        self.assertEqual(g.scores[0], 1)
        self.assertEqual(g.current, 0)          # match = go again
        self.assertTrue(all(g.matched[p] for p in pair))

    def test_miss_passes_turn_after_reveal(self):
        g = fresh_game()
        po = pairs_of(g)
        # pick two pads of DIFFERENT colors
        c0, c1 = sorted(po)[:2]
        a, b = po[c0][0], po[c1][0]
        g.on_pad(a)
        g.on_pad(b)
        # during the window both stay revealed and input is locked
        self.assertEqual(g.first, a)
        self.assertEqual(g.second, b)
        self.assertEqual(g.current, 0)
        # locked: further picks are ignored — first/second unchanged
        g.on_pad(po[c0][1])
        self.assertEqual(g.first, a)
        self.assertEqual(g.second, b)
        # close the window — the miss hides and the turn passes
        g.tick(time.monotonic() + memory.REVEAL_S + 0.01)
        self.assertIsNone(g.first)
        self.assertIsNone(g.second)
        self.assertEqual(g.current, 1)

    def test_reveal_window_hides_nothing_early(self):
        g = fresh_game()
        po = pairs_of(g)
        c0, c1 = sorted(po)[:2]
        a, b = po[c0][0], po[c1][0]
        mono = time.monotonic()
        with mock.patch.object(time, "monotonic", return_value=mono):
            g.on_pad(a)
            g.on_pad(b)
            # inside the window: both face-up, visible in full color
            self.assertNotEqual(g.pad_color(a, mono), (0, 0, 0))
            self.assertNotEqual(g.pad_color(b, mono), (0, 0, 0))

    def test_cannot_pick_same_pad_twice(self):
        g = fresh_game()
        g.on_pad(5)
        first_color_shown = g.first
        g.on_pad(5)                       # same pad again — ignored
        self.assertEqual(g.first, first_color_shown)
        self.assertIsNone(g.second)

    def test_matched_pads_are_inert(self):
        g = fresh_game()
        pair = sorted(pairs_of(g)[g.board[0]])
        play_pair(g, pair)
        g.on_pad(pair[0])                 # matched — cannot re-pick
        self.assertIsNone(g.first)

    def test_full_game_completes_and_scores(self):
        g = fresh_game()
        po = pairs_of(g)
        for color, pair in po.items():
            play_pair(g, pair)
        self.assertTrue(g.over)
        self.assertEqual(sum(g.scores), 8)
        self.assertEqual(g.scores[0], 8)  # perfect memory, one player
        self.assertIsNotNone(g.winner())

    def test_tie_detection(self):
        g = fresh_game(players=2)
        po = sorted(pairs_of(g).values(), key=sorted)
        # alternate wins: P1 pair, then force a miss to pass, P2 pair...
        # simpler: rig scores directly through alternating play
        g2 = fresh_game(players=2)
        g2.scores = [4, 4]
        g2.matched = [True] * 16
        g2.over = True
        w = g2.winner()
        self.assertEqual(w, [0, 1])       # tie -> both

    def test_input_dead_after_over(self):
        g = fresh_game()
        for pair in pairs_of(g).values():
            play_pair(g, pair)
        n_first = g.first
        g.on_pad(3)
        self.assertEqual(g.first, n_first)


class MemoryPresentationTest(unittest.TestCase):
    def test_matched_stays_shown_dim(self):
        g = fresh_game()
        pair = sorted(pairs_of(g)[g.board[0]])
        play_pair(g, pair)
        mono = time.monotonic() + memory.BLINK_S + 1.0
        col = g.pad_color(pair[0], mono)
        self.assertNotEqual(col, (0, 0, 0))
        full = memory.PAIR_COLORS[g.board[pair[0]]]
        self.assertTrue(all(c < f for c, f in zip(col, full))
                        or col != tuple(full))

    def test_phase_reports_player_and_scores(self):
        g = fresh_game()
        head, lines = g.phase()
        self.assertEqual(head, "PLAYER 1")
        self.assertTrue(any("P1:0" in line for line in lines))

    def test_phase_over_reports_winner(self):
        g = fresh_game()
        for pair in pairs_of(g).values():
            play_pair(g, pair)
        head, lines = g.phase()
        self.assertEqual(head, "P1 WINS!")


class FakeDev:
    def __init__(self):
        self.pads = {}
        self.groups = {}
        self.buttons = {}

    def set_pad_rgb(self, i, r, g, b):
        self.pads[i] = (r, g, b)

    def set_group_rgb(self, i, r, g, b):
        self.groups[i] = (r, g, b)

    def set_button_led(self, name, v):
        self.buttons[name] = v


def make_mode():
    from quant_pads import lcd
    from quant_pads.games import GamesMode
    return GamesMode(FakeDev(), lcd.load_font(9), lcd.load_font())


class GamesShellTest(unittest.TestCase):
    def test_starts_in_setup_no_game(self):
        m = make_mode()
        self.assertEqual(m._state, "setup")
        self.assertIsNone(m._game)

    def test_play_flows_through_setup_every_time(self):
        m = make_mode()
        m.on_button("play", True)              # setup -> running
        self.assertEqual(m._state, "running")
        self.assertIsNotNone(m._game)
        m.on_button("play", True)              # mid-game -> asks first
        self.assertEqual(m._state, "running")
        m.on_button("play", True)              # -> back to setup
        self.assertEqual(m._state, "setup")
        self.assertIsNone(m._game)
        m.on_button("play", True)              # setup -> the rematch
        self.assertEqual(m._state, "running")
        self.assertIsNotNone(m._game)
        self.assertEqual(sum(m._game.scores), 0)
        self.assertFalse(any(m._game.matched))

    def test_over_state_play_returns_to_setup(self):
        m = make_mode()
        m.on_button("play", True)
        m._game.chord_lock = 0.0
        for pair in pairs_of(m._game).values():
            m._game.on_pad(pair[0])
            m._game.on_pad(pair[1])
        m.tick(0.0)
        self.assertEqual(m._state, "over")
        m.on_button("play", True)
        self.assertEqual(m._state, "setup")
        self.assertIsNone(m._game)

    def test_enter_and_jogclick_duplicate_play(self):
        for btn in ("enter", "main"):
            m = make_mode()
            m.on_button(btn, True)
            self.assertEqual(m._state, "running", btn)

    def test_jog_sets_players_only_outside_run(self):
        m = make_mode()
        for _ in range(3):
            m.on_encoder(0, 1)
        self.assertEqual(m._players, 4)       # clamped at 4
        for _ in range(5):
            m.on_encoder(0, -1)
        self.assertEqual(m._players, 1)       # clamped at 1
        m.on_encoder(0, 1)
        m.on_button("play", True)
        self.assertEqual(m._game.players, 2)
        m.on_encoder(0, 1)                    # running: count stays fixed
        self.assertEqual(m._players, 2)

    @mock.patch("quant_pads.games.hypr.nudge_volume")
    def test_jog_volume_only_during_play(self, volume):
        from quant_pads.games import GAMES
        for slot in GAMES:
            with self.subTest(slot=slot):
                volume.reset_mock()
                m = make_mode()
                m._engine = None
                m.on_button("group_" + chr(65+slot), True)
                m.on_encoder(0, 1)
                m.tick(0)
                volume.assert_not_called()
                players = m._players
                m.on_button("play", True)
                m.on_encoder(0, 2)
                m.on_encoder(0, 1)
                volume.assert_not_called()
                m.tick(0)
                m.on_encoder(0, -1)
                m.tick(0)
                self.assertEqual(m._players, players)
                m.on_button("play", True)
                m.on_button("play", True)
                m.on_encoder(0, -1)
                m.tick(0)
                self.assertEqual(volume.call_args_list, [mock.call(3), mock.call(-1)])
                self.assertEqual(m._players, 2)

    def test_group_switches_game_and_drops_to_setup(self):
        m = make_mode()
        m.on_button("play", True)
        m.on_button("group_b", True)
        m.on_button("group_b", True)
        self.assertEqual((m._state, m._slot), ("setup", 1))
        self.assertIsNone(m._game)

    def test_one_bump_never_ends_a_game(self):
        with mock.patch("quant_pads.games.time.monotonic") as now:
            now.return_value = 100
            m = make_mode()
            m._engine = None
            m.on_button("play", True)
            game = m._game
            m.on_button("main", True)
            m.on_button("group_b", True)       # another key asks anew
            m.on_button("main", True)
            now.return_value += 3              # too late
            m.on_button("main", True)
            m.on_pad(3, True, 0.5)             # playing on withdraws it
            m.on_button("main", True)
            self.assertIs(m._game, game)
            from quant_pads import lcd
            asking, plain = lcd.Canvas(), lcd.Canvas()
            m.draw_left(asking, 1)
            m._draw_left(plain, 1)
            self.assertNotEqual(asking.buf, plain.buf)
            m.on_button("main", True)
            self.assertIsNone(m._game)
            m.on_button("play", True)
            m._state = "over"                  # nothing to lose any more
            m.on_button("play", True)
            self.assertEqual(m._state, "setup")

    def test_unpopulated_group_is_inert(self):
        m = make_mode()
        m.update_groups()
        for slot in (2, 3, 6, 7):
            with self.subTest(slot=slot):
                self.assertEqual(m.dev.groups[slot], (0, 0, 0))
                m.on_button("group_" + chr(97 + slot), True)
                self.assertEqual(m._state, "setup")
                self.assertEqual(m._slot, 0)

    def test_setup_board_is_clean_dark(self):
        # the palette parade was rejected on hardware — a game board
        # looks like one only once the game is running
        m = make_mode()
        m.update_pads()
        self.assertTrue(all(rgb == (0, 0, 0)
                            for rgb in m.dev.pads.values()))

    def test_pads_only_count_down_events(self):
        m = make_mode()
        m.on_button("play", True)
        m.on_pad(3, False, 0.5)               # release — ignored
        self.assertIsNone(m._game.first)
        m.on_pad(3, True, 0.5)
        self.assertEqual(m._game.first, 3)

    def test_running_to_over_flows_through_tick(self):
        import random as _r
        m = make_mode()
        m.on_button("play", True)
        m._game.chord_lock = 0.0
        for pair in pairs_of(m._game).values():
            m._game.on_pad(pair[0])
            m._game.on_pad(pair[1])
        m.tick(0.0)
        self.assertEqual(m._state, "over")


if __name__ == "__main__":
    unittest.main()


class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t

    def advance(self, dt):
        self.t += dt


def make_gopher(seed=7, players=1):
    import random
    from quant_pads.games.gopher import GopherGame
    clk = Clock()
    g = GopherGame(rng=random.Random(seed), clock=clk)
    g.start(players)
    return g, clk


def drive(g, clk, seconds, step=0.05):
    """advance the world in small ticks, like the real main loop"""
    end = clk.t + seconds
    while clk.t < end:
        clk.advance(step)
        g.tick(clk.t)


class GopherLogicTest(unittest.TestCase):
    def test_starts_ready_not_over(self):
        g, clk = make_gopher()
        self.assertEqual(g.stage, "ready")
        self.assertFalse(g.over)
        self.assertEqual(g.scores, [0])

    def test_any_pad_begins_countdown(self):
        g, clk = make_gopher()
        g.on_pad(9)
        self.assertEqual(g.stage, "countdown")

    def test_countdown_beeps_then_go(self):
        g, clk = make_gopher()
        g.on_pad(9)
        drive(g, clk, 3.2)
        self.assertEqual(g.stage, "round")
        evs = list(g.events)
        self.assertEqual(evs.count("countdown"), 3)
        self.assertIn("go", evs)

    def test_gophers_spawn_in_round(self):
        g, clk = make_gopher()
        g.on_pad(0)
        drive(g, clk, 3.2)               # countdown -> round
        g.events.clear()
        drive(g, clk, 3.0)               # spawning time
        self.assertTrue(len(g._gophers) > 0 or clk.t > 0)  # spawned at least once
        # statistically: over 3s at ~1s interval something spawned;
        # verify via pad presence OR re-check after more time
        if not g._gophers:
            drive(g, clk, 2.0)
        self.assertTrue(len(g._gophers) > 0)

    def test_hit_scores_and_kills(self):
        g, clk = make_gopher()
        g.on_pad(0)
        drive(g, clk, 3.2)
        # force a known gopher: green on pad 5
        from quant_pads.games.gopher import CAST
        g._gophers[5] = (0, clk.t + 1.0)     # green, 1pt
        ev = g.on_pad(5)
        self.assertEqual(ev, "hit")
        self.assertEqual(g.scores[0], 1)
        self.assertNotIn(5, g._gophers)
        self.assertIn(5, g._hit_flash)       # kill-pop feedback

    def test_blue_scores_two_and_gold_five(self):
        g, clk = make_gopher()
        g.on_pad(0)
        drive(g, clk, 3.2)
        g._gophers[3] = (1, clk.t + 1.0)     # blue
        g._gophers[4] = (2, clk.t + 1.0)     # gold
        g.on_pad(3)
        ev = g.on_pad(4)
        self.assertEqual(g.scores[0], 7)
        self.assertEqual(ev, "gold")
        self.assertIn("gold", g.events)

    def test_bomb_costs_and_convulses(self):
        g, clk = make_gopher()
        g.on_pad(0)
        drive(g, clk, 3.2)
        g._gophers[7] = (3, clk.t + 1.0)     # bomb
        g.scores[0] = 5
        ev = g.on_pad(7)
        self.assertEqual(ev, "bomb")
        self.assertEqual(g.scores[0], 3)     # -2
        self.assertGreater(g._bomb_until, clk.t)
        # the board convulses red — even empty pads flicker bright
        samples = [g.pad_color(12, clk.t + i * 0.025) for i in range(8)]
        self.assertTrue(any(r[0] >= 200 and r[1] == 0 for r in samples),
                        samples)

    def test_whiff_is_free(self):
        g, clk = make_gopher()
        g.on_pad(0)
        drive(g, clk, 3.2)
        ev = g.on_pad(15)                    # empty hole
        self.assertEqual(ev, "whiff")
        self.assertEqual(g.scores[0], 0)
        self.assertIn("whiff", g.events)

    def test_expired_gophers_dive_without_penalty(self):
        g, clk = make_gopher()
        g.on_pad(0)
        drive(g, clk, 3.2)
        g._gophers[2] = (0, clk.t + 0.1)     # about to dive
        drive(g, clk, 0.3)
        self.assertNotIn(2, g._gophers)
        self.assertEqual(g.scores[0], 0)     # no penalty

    def test_round_ends_after_45s_solo_over(self):
        g, clk = make_gopher(players=1)
        g.on_pad(0)
        drive(g, clk, 3.2 + 45.5)
        self.assertTrue(g.over)
        self.assertEqual(g.stage, "over")
        self.assertIn("win", g.events)

    def test_multiplayer_passes_the_hot_seat(self):
        g, clk = make_gopher(players=2)
        g.on_pad(0)                          # P1 takes it
        drive(g, clk, 3.2 + 45.5)
        self.assertFalse(g.over)
        self.assertEqual(g.stage, "ready")
        self.assertEqual(g.current, 1)       # P2's turn
        # P2 plays out
        g.on_pad(3)
        drive(g, clk, 3.2 + 45.5)
        self.assertTrue(g.over)

    def test_escalation_contracts_spawn_interval(self):
        g, clk = make_gopher()
        g.on_pad(0)
        drive(g, clk, 3.2)
        drive(g, clk, 0.5)
        early = g._next_spawn - clk.t
        drive(g, clk, 40.0)                  # deep into the round
        if not g.over and g.stage == "round":
            late = g._next_spawn - clk.t
            self.assertLess(late, early)

    def test_dive_warning_blinks(self):
        g, clk = make_gopher()
        g.on_pad(0)
        drive(g, clk, 3.2)
        # a green with 10% of its lifetime left — inside the warning
        g._gophers[4] = (0, clk.t + 0.16)    # 1.6s base, 0.16 left
        # sampling two adjacent phases of the 8Hz blink must differ
        # at some point — simply verify it CAN go dark
        seen = set()
        for i in range(20):
            c = g.pad_color(4, clk.t + i * 0.062)
            seen.add(c == (0, 0, 0))
        self.assertIn(True, seen)            # it blinks off sometimes
        self.assertIn(False, seen)           # and on others

    def test_dark_board_outside_round(self):
        g, clk = make_gopher()
        g._gophers[4] = (0, clk.t + 1.0)
        # still in ready stage — gopher must NOT show: no warmup cheating
        self.assertEqual(g.pad_color(4, clk.t), (0, 0, 0))

    def test_phase_strings_track_stages(self):
        g, clk = make_gopher(players=2)
        head, lines = g.phase()
        self.assertEqual(head, "PLAYER 1")
        self.assertIn("Hit any pad", lines[0])
        g.on_pad(0)
        drive(g, clk, 3.2)
        g.scores[0] = 9
        head, lines = g.phase()
        self.assertIn("P1", head)
        self.assertIn("9pts", head)
        self.assertTrue(lines[0].startswith("#"))   # the time bar

    def test_winner_logic(self):
        g, clk = make_gopher(players=2)
        g.scores = [8, 3]
        g.on_pad(0)
        drive(g, clk, 3.2 + 45.5)
        g.on_pad(0)
        drive(g, clk, 3.2 + 45.5)
        self.assertTrue(g.over)
        self.assertEqual(g.winner(), 0)         # P1

    def test_inert_when_over(self):
        g, clk = make_gopher(players=1)
        g.on_pad(0)
        drive(g, clk, 3.2 + 45.5)
        self.assertTrue(g.over)
        self.assertIsNone(g.on_pad(5))

    def test_levels_get_harder_and_stay_hittable(self):
        import random
        from quant_pads.games.gopher import GopherGame, LEVELS, MIN_LIFE_S
        crowds, spawns, bombs = [], [], []
        for level in range(len(LEVELS)):
            clk = Clock()
            g = GopherGame(rng=random.Random(3), clock=clk)
            g.start(1, level=level)
            g.on_pad(0)
            drive(g, clk, 3.2)
            seen, crowd = {}, 0
            while g.stage == "round":
                for pad, (ti, dies) in g._gophers.items():
                    if (pad, dies) not in seen:
                        self.assertGreaterEqual(dies - clk.t, MIN_LIFE_S - 1e-6)
                        seen[pad, dies] = ti
                crowd = max(crowd, len(g._gophers))
                drive(g, clk, 0.02, step=0.02)
            crowds.append(crowd)
            spawns.append(len(seen))
            bombs.append(sum(ti == 3 for ti in seen.values()))
        for rising in (crowds, spawns, bombs):
            self.assertEqual(rising, sorted(set(rising)))

    def test_knob1_picks_the_level_only_in_setup(self):
        m = make_mode()
        m._engine = None
        m.on_button("group_b", True)
        m.on_encoder(1, -9)
        self.assertEqual(m._level, 0)
        m.on_encoder(1, 9)
        self.assertEqual(m._level, 2)
        m.on_button("play", True)
        self.assertEqual(m._game.level.name, "Wild")
        m.on_encoder(1, -1)
        self.assertEqual((m._level, m._target), (2, 5))


def make_ttt(players=2, target=10):
    from quant_pads.games.tictactoe import TicTacToeGame
    g = TicTacToeGame()
    g.start(players, target)
    g.chord_lock = 0.0   # instant choreography
    return g


class TicTacToeTest(unittest.TestCase):
    def test_placement_alternates_turns(self):
        g = make_ttt()
        self.assertEqual(g.current, 0)
        g.on_pad(0)
        self.assertEqual(g.current, 1)
        g.on_pad(4)
        self.assertEqual(g.current, 0)
        self.assertEqual(g.board[0], 0)
        self.assertEqual(g.board[4], 1)

    def test_occupied_rejection_never_burns_turn(self):
        g = make_ttt()
        g.on_pad(0)                       # P1 places
        self.assertEqual(g.current, 1)
        ev = g.on_pad(0)                  # P2 hits the same pad
        self.assertEqual(ev, "reject")
        self.assertEqual(g.current, 1)    # STILL P2's turn
        self.assertIsNone(g.board[0] if g.board[0] != 0 else None)
        # the reject is heard — soft feedback, not silence
        self.assertIn("reject", g.events)

    def test_horizontal_line_scores_and_clears(self):
        g = make_ttt()
        g.on_pad(0)                       # P1
        g.on_pad(4)                       # P2
        g.on_pad(1)                       # P1
        g.on_pad(5)                       # P2
        ev = g.on_pad(2)                  # P1 completes row 0-1-2
        self.assertEqual(ev, "score")
        self.assertEqual(g.scores[0], 1)
        self.assertIn("score", g.events)
        # cells blink then free themselves
        import time as t
        g.tick(t.monotonic() + 1.0)
        self.assertIsNone(g.board[0])
        self.assertIsNone(g.board[1])
        self.assertIsNone(g.board[2])

    def test_vertical_and_diagonal_score(self):
        # P1 builds the line while P2 dumps marks on harmless pads
        for line in ((0, 4, 8), (0, 5, 10)):   # vertical col0, diagonal
            g = make_ttt()
            dumps = iter((13, 14, 15))
            for pad in line:
                if pad != line[0]:
                    g.on_pad(next(dumps))      # P2's throwaway
                g.on_pad(pad)                  # P1 builds
            self.assertEqual(g.scores[0], 1, line)

    def test_blocking_spoils_the_window(self):
        g = make_ttt()
        g.on_pad(0)                       # P1
        g.on_pad(2)                       # P2 blocks the row-0 window
        g.on_pad(1)                       # P1
        g.on_pad(4)                       # P2
        g.on_pad(3)                       # P1 — no line: pad2 is P2's
        self.assertEqual(g.scores, [0, 0])

    def test_fork_scores_double(self):
        # P1 builds row (0,1) and anti-diagonal (5,8), then placing 2
        # completes BOTH windows — the jackpot
        g = make_ttt()
        seq = [0, 12, 1, 13, 5, 14, 8, 15]  # alternating P1, P2
        for pad in seq:
            g.on_pad(pad)
        ev = g.on_pad(2)                  # the fork placement
        self.assertEqual(ev, "score")
        self.assertEqual(g.scores[0], 2)  # two windows, two points
        self.assertIn("fork", g.events)

    def test_win_at_target(self):
        g = make_ttt(players=2, target=5)
        g.scores[0] = 4
        g.on_pad(0)
        g.on_pad(4)
        g.on_pad(1)
        g.on_pad(5)
        g.on_pad(2)                       # the fifth point
        self.assertTrue(g.over)
        self.assertEqual(g.winner(), 0)
        self.assertIn("win", g.events)

    def test_over_rejects_input(self):
        g = make_ttt(target=5)
        g.scores[0] = 4
        g.on_pad(0); g.on_pad(4); g.on_pad(1); g.on_pad(5); g.on_pad(2)
        self.assertIsNone(g.on_pad(9))

    def test_three_player_rotation(self):
        g = make_ttt(players=3)
        g.on_pad(0)
        self.assertEqual(g.current, 1)
        g.on_pad(4)
        self.assertEqual(g.current, 2)
        g.on_pad(8)
        self.assertEqual(g.current, 0)

    def test_target_clamped(self):
        g = make_ttt(target=200)
        self.assertEqual(g.target, 99)
        g = make_ttt(target=0)
        self.assertEqual(g.target, 1)

    def test_empty_pads_breathe_current_color(self):
        from quant_pads.games.tictactoe import PLAYER_COLORS
        g = make_ttt()
        import time as t
        mono = t.monotonic()
        r, gg, b = g.pad_color(7, mono)
        # P1 red: red channel dimly present, others absent
        self.assertGreaterEqual(r, 1)
        self.assertEqual(b, 0)
        g.on_pad(7)                       # now owned — full color
        self.assertEqual(g.pad_color(7, mono), PLAYER_COLORS[0])

    def test_scored_cells_blink(self):
        g = make_ttt()
        g.on_pad(0); g.on_pad(4); g.on_pad(1); g.on_pad(5); g.on_pad(2)
        import time as t
        seen = set()
        base = t.monotonic()
        for i in range(20):
            c = g.pad_color(0, base + i * 0.05)
            seen.add(c == (0, 0, 0))
        self.assertIn(True, seen)         # blinks off
        self.assertIn(False, seen)        # and on

    def test_rules_fit_left_of_icon(self):
        from quant_pads.games.tictactoe import TicTacToeGame as T
        for line in T.rules:
            self.assertLessEqual(len(line), 22, line)

    def test_jog_respects_game_player_range(self):
        m = make_mode()
        m.on_button("group_f", True)          # tic-tac-toe: 2-4 players
        for _ in range(3):
            m.on_encoder(0, -1)
        self.assertEqual(m._players, 2)       # cannot go below 2
        for _ in range(5):
            m.on_encoder(0, 1)
        self.assertEqual(m._players, 4)       # nor above 4

    def test_knob1_tunes_target_only_in_setup(self):
        m = make_mode()
        m.on_button("group_f", True)
        m.on_encoder(1, 5)
        self.assertEqual(m._target, 10)       # default 5 + 5 steps
        m.on_button("play", True)
        self.assertEqual(m._game.target, 10)
        m.on_encoder(1, 5)                    # running: count stays fixed
        self.assertEqual(m._target, 10)

    def test_target_clamped_at_bounds(self):
        m = make_mode()
        m.on_button("group_f", True)
        m.on_encoder(1, 199)
        self.assertEqual(m._target, 99)
        m.on_encoder(1, -199)
        self.assertEqual(m._target, 1)


class BreathingPairTest(unittest.TestCase):
    """The breathing pair (PLAY + selected group, in synchrony) is the
    affordance for "PLAY moves the party forward" — it must hold in
    setup AND at the score sheet, and must NOT hold mid-game."""

    def _play_leds(self, m, moments):
        from unittest import mock
        vals = []
        for mono in moments:
            with mock.patch("time.monotonic", return_value=mono):
                m.update_buttons()
                vals.append(m.dev.buttons["play"])
        return vals

    def _group_vals(self, m, moments):
        from unittest import mock
        vals = []
        for mono in moments:
            with mock.patch("time.monotonic", return_value=mono):
                m.update_groups()
                vals.append(m.dev.groups[5])     # slot F orange
        return vals

    def test_breathes_in_setup_and_over_not_running(self):
        import time as t
        m = make_mode()
        m.on_button("group_f", True)
        # moments must sit at least one press-flash window (0.25s)
        # past any real button press — the flash check compares
        # against real time.monotonic() even when we mock the clock
        base = t.monotonic() + 0.5
        moments = [base + i * 0.26 for i in range(8)]   # ~half period

        setup_leds = self._play_leds(m, moments)
        self.assertGreater(max(setup_leds) - min(setup_leds), 20)

        m.on_button("play", True)                        # running
        base = t.monotonic() + 0.5
        moments = [base + i * 0.26 for i in range(8)]
        run_leds = self._play_leds(m, moments)
        self.assertEqual(max(run_leds) - min(run_leds), 0)

        m._game.chord_lock = 0.0
        m._game.scores[0] = m._game.target - 1           # force the win
        m._game.on_pad(0); m._game.on_pad(4)
        m._game.on_pad(1); m._game.on_pad(5)
        m._game.on_pad(2)
        m.tick(t.time())
        self.assertEqual(m._state, "over")
        over_leds = self._play_leds(m, moments)
        self.assertGreater(max(over_leds) - min(over_leds), 20)

    def test_group_breathes_in_over(self):
        import time as t
        m = make_mode()
        m.on_button("group_f", True)
        m.on_button("play", True)
        base = t.monotonic() + 0.5
        moments = [base + i * 0.26 for i in range(8)]
        m._game.chord_lock = 0.0
        m._game.scores[0] = m._game.target - 1
        m._game.on_pad(0); m._game.on_pad(4)
        m._game.on_pad(1); m._game.on_pad(5)
        m._game.on_pad(2)
        import time as t
        m.tick(t.time())
        self.assertEqual(m._state, "over")
        vals = self._group_vals(m, moments)
        spread = max(sum(v) for v in vals) - min(sum(v) for v in vals)
        self.assertGreater(spread, 30)

    def test_pair_breathes_in_synchrony(self):
        # the whole point: PLAY's phase matches the group's phase
        m = make_mode()
        m.on_button("group_f", True)
        import time as t
        base = t.monotonic() + 0.5
        moments = [base + i * 0.2 for i in range(12)]
        leds = self._play_leds(m, moments)
        groups = self._group_vals(m, moments)
        # both rise and fall together: sign of successive deltas agrees
        ld = [leds[i + 1] - leds[i] for i in range(len(leds) - 1)]
        gd = [sum(groups[i + 1]) - sum(groups[i])
              for i in range(len(groups) - 1)]
        same = sum(1 for a, b in zip(ld, gd) if (a >= 0) == (b >= 0))
        self.assertGreaterEqual(same, len(ld) - 1)   # allow one edge tie


class OverwriteRuleTest(unittest.TestCase):
    """The deadlock law: a full board with nothing mid-vanish lets the
    current player overwrite any pad. Scoring frees cells, so the next
    player is automatically back to empty-only rules. Exhaustively
    verified fact pinned here: in 2-player games only 18 deadlock
    boards exist and EVERY opponent-pad steal in them scores — the
    steal is always the kill move. With 3+ players non-scoring steals
    are real, so the general mechanic matters there."""

    # one of the 18 canonical 2-player deadlocks (A=0, B=1):
    # A B A B / B B A A / A A B B / B B A A
    DL2 = [0, 1, 0, 1,
           1, 1, 0, 0,
           0, 0, 1, 1,
           1, 1, 0, 0]
    # a 3-player deadlock with both scoring and non-scoring steals
    DL3 = [1, 1, 0, 2,
           0, 2, 0, 0,
           2, 1, 2, 1,
           2, 1, 0, 1]

    def deadlock(self, pat, players):
        g = make_ttt(players=players)
        g.board = list(pat)
        g.current = 0
        return g

    def test_full_board_is_overwrite_mode(self):
        g = self.deadlock(self.DL2, 2)
        self.assertTrue(g.overwrite_mode())

    def test_not_full_board_is_not(self):
        g = self.deadlock(self.DL2, 2)
        g.board[7] = None
        self.assertFalse(g.overwrite_mode())
        # and occupied pads still reject — overwrite needs a FULL board
        self.assertEqual(g.on_pad(0), "reject")
        self.assertEqual(g.current, 0)

    def test_pending_vanish_blocks_overwrite(self):
        g = self.deadlock(self.DL2, 2)
        g._scoring[3] = 999999999.0        # a line mid-blink
        self.assertFalse(g.overwrite_mode())

    def test_2p_every_opponent_steal_scores(self):
        # the pinned exhaustive fact, verified on the canonical board
        for pad in range(16):
            if self.DL2[pad] == 0:
                continue                   # own pad — a pass, not a kill
            g = self.deadlock(self.DL2, 2)
            self.assertEqual(g.on_pad(pad), "score",
                             f"steal at {pad} must score in 2p deadlock")

    def test_own_pad_overwrite_is_a_pass(self):
        g = self.deadlock(self.DL2, 2)
        before = list(g.board)
        self.assertEqual(g.on_pad(0), "steal")   # pad 0 is already ours
        self.assertEqual(g.board, before)        # nothing changed
        self.assertEqual(g.current, 1)           # but the turn passed

    def test_scoring_steal_restores_normal_rules(self):
        g = self.deadlock(self.DL2, 2)
        self.assertEqual(g.on_pad(1), "score")   # steal completes a line
        import time as t
        g.tick(t.monotonic() + 1.0)              # blink over, cells free
        self.assertFalse(g.overwrite_mode())     # free spots exist
        # next player MUST use the free spots — occupied rejects again
        occupied = next(i for i, v in enumerate(g.board)
                        if v is not None)
        self.assertEqual(g.on_pad(occupied), "reject")
        self.assertEqual(g.current, 1)           # turn not burned

    def test_3p_nonscoring_steal_keeps_overwrite_mode(self):
        g = self.deadlock(self.DL3, 3)
        self.assertEqual(g.on_pad(0), "steal")   # flip P1's pad, no line
        self.assertEqual(g.board[0], 0)          # ours now
        self.assertEqual(g.current, 1)
        # board still full -> next player inherits overwrite mode
        self.assertTrue(g.overwrite_mode())
        r = g.on_pad(5)                          # P1 steals back
        self.assertIn(r, ("steal", "score"))
        self.assertEqual(g.board[5], 1)

    def test_3p_scoring_steal(self):
        g = self.deadlock(self.DL3, 3)
        self.assertEqual(g.on_pad(5), "score")
        # pad 5 completes TWO windows — a stolen fork, 2 points
        self.assertEqual(g.scores[0], 2)

    def test_steal_sound_only_when_nothing_scores(self):
        g = self.deadlock(self.DL3, 3)
        g.on_pad(0)                              # non-scoring steal
        self.assertIn("steal", g.events)
        g2 = self.deadlock(self.DL3, 3)
        g2.on_pad(5)                             # scoring steal (a fork)
        self.assertIn("fork", g2.events)
        self.assertNotIn("steal", g2.events)     # the score IS the voice

    def test_opponent_pads_shimmer_own_steady(self):
        g = self.deadlock(self.DL2, 2)
        opp, own = [], []
        for i in range(20):
            mono = 100.0 + i * 0.05
            opp.append(g.pad_color(1, mono))     # P1's pad
            own.append(g.pad_color(0, mono))     # P0's pad (current)
        self.assertGreater(len(set(opp)), 1)     # shimmers
        self.assertEqual(len(set(own)), 1)       # steady

    def test_no_shimmer_outside_overwrite(self):
        g = make_ttt()
        g.on_pad(0)
        g.on_pad(4)
        vals = {g.pad_color(4, 100.0 + i * 0.05) for i in range(20)}
        self.assertEqual(len(vals), 1)           # normal mode: steady

    def test_phase_announces_steal(self):
        g = self.deadlock(self.DL2, 2)
        head, lines = g.phase()
        self.assertIn("STEAL ANY PAD!", lines)
        g2 = make_ttt()
        _, lines2 = g2.phase()
        self.assertNotIn("STEAL ANY PAD!", lines2)

    def test_deadlock_fixtures_are_line_free(self):
        # if the fixtures drifted, every test above is meaningless
        from quant_pads.games.tictactoe import WINDOWS
        for pat in (self.DL2, self.DL3):
            for w in WINDOWS:
                vals = {pat[p] for p in w}
                self.assertGreater(len(vals), 1, w)


class PlayerClampOnSwitchTest(unittest.TestCase):
    """Switching games re-clamps the player count to the new game's
    range — memory's solo round must not haunt tic-tac-toe."""

    def test_solo_count_clamps_up_on_switch(self):
        m = make_mode()
        # memory allows solo: jog down to 1
        for _ in range(3):
            m.on_encoder(0, -1)
        self.assertEqual(m._players, 1)
        m.on_button("group_f", True)      # tic-tac-toe: minimum 2
        self.assertEqual(m._players, 2)

    def test_count_within_range_untouched(self):
        m = make_mode()
        m.on_encoder(0, 1)                # 3 players
        self.assertEqual(m._players, 3)
        m.on_button("group_f", True)
        self.assertEqual(m._players, 3)   # valid for both — unchanged

    def test_clamp_also_applies_switching_back(self):
        m = make_mode()
        m.on_button("group_f", True)
        for _ in range(5):
            m.on_encoder(0, 1)
        self.assertEqual(m._players, 4)
        m.on_button("group_a", True)      # memory max is 4 too
        self.assertEqual(m._players, 4)


class SoundRoutingTest(unittest.TestCase):
    """The sound-design contract: actions have voices, players don't;
    and the pitch actually REACHES the oscillator. Regression: the
    shell passed pitch= to every voice, but rimshot/cowbell speak
    tune — the fork peal collapsed to one pitch (user's ear caught
    it, spectral measurement proved it: ratio 1.00 vs intended 1.58)."""

    def _capture(self, m):
        calls = []
        import quant_pads.games as gmod
        real = gmod.synth
        class FakeSynth:
            def __getattr__(self, name):
                def voice(v, **kw):
                    calls.append((name, kw))
                    import numpy as np
                    return np.zeros(16, dtype=np.float32)
                return voice
        class FakeEngine:
            def trigger(self, factory, vel, pad, grp, pan, gain=1.0,
                        when=None):
                factory(vel)      # run the lambda — it calls the voice
        gmod.synth = FakeSynth()
        m._engine = FakeEngine()
        return calls, gmod, real

    def test_pitch_routes_to_the_kwarg_the_voice_speaks(self):
        import quant_pads.games as gmod
        m = make_mode()
        m.on_button("group_f", True)
        m.on_button("play", True)
        calls, gmod, real = self._capture(m)
        try:
            m._game.events.append("fork")
            m._drain_events()
        finally:
            gmod.synth = real
            m._engine = None
        self.assertTrue(calls)
        for name, kw in calls:
            self.assertEqual(len(kw), 1, kw)
            if name in ("cowbell", "rimshot"):
                self.assertIn("tune", kw, f"{name} must speak tune: {kw}")
            elif name in ("blip", "zap"):
                self.assertIn("pitch", kw, f"{name} must speak pitch: {kw}")

    def test_sounds_reach_both_ears_equally(self):
        import numpy as np
        from quant_pads.engine import Voice
        m = make_mode()
        m._engine = mock.Mock()
        m._sound([("blip", 1.0, 0.5, 0.0)])
        pan = m._engine.trigger.call_args.args[4]
        v = Voice(np.zeros(1), 1.0, pan, 0, 0, 0)
        self.assertAlmostEqual(v.pan_l, v.pan_r)

    def test_fork_peal_actually_ascends(self):
        # the three fork notes must carry DIFFERENT pitch values —
        # before the fix they rendered as one repeated pitch
        from quant_pads.games.tictactoe import TicTacToeGame as T
        pitches = [n[1] for n in T.SOUNDS["fork"]]
        self.assertEqual(len(set(pitches)), len(pitches))
        self.assertEqual(pitches, sorted(pitches))      # rising peal

    def test_win_supersedes_the_action_sound(self):
        g = make_ttt(target=5)
        g.scores[0] = 4
        g.on_pad(0); g.on_pad(4); g.on_pad(1); g.on_pad(5)
        g.events.clear()
        g.on_pad(2)                          # the winning line
        self.assertIn("win", g.events)
        self.assertNotIn("score", g.events)  # arpeggio, not mud
        self.assertNotIn("fork", g.events)

    def test_actions_have_distinct_voices(self):
        # the user's law: sounds belong to ACTIONS, not players —
        # and every action's sound differs from the others
        from quant_pads.games.tictactoe import TicTacToeGame as T
        sigs = {}
        for ev in ("place", "reject", "steal", "score", "fork", "win"):
            notes = T.SOUNDS[ev]
            sigs[ev] = tuple((n[0], round(n[1], 2)) for n in notes)
        # place/reject/steal must be distinguishable from each other
        self.assertNotEqual(sigs["place"], sigs["reject"])
        self.assertNotEqual(sigs["place"], sigs["steal"])
        self.assertNotEqual(sigs["score"], sigs["fork"])

    def test_lock_is_heard(self):
        # filling the last free cell without scoring must voice the
        # deadlock — the rules change under the next player's fingers
        g = make_ttt()
        g.board = [0, 1, 0, 1,
                   1, 1, 0, 0,
                   0, 0, 1, 1,
                   1, 1, 0, None]      # one cell from deadlock
        g.current = 0
        g.events.clear()
        g.on_pad(15)                  # fills it — no line (B there)
        self.assertIn("locked", g.events)
        self.assertTrue(g.overwrite_mode())

    def test_no_lock_voice_when_cells_free(self):
        g = make_ttt()
        g.events.clear()
        g.on_pad(0)
        self.assertNotIn("locked", g.events)


class ChordLockoutTest(unittest.TestCase):
    """A chorded smack is ONE hand's accident, not two moves. The
    lockout sits at 150ms: measured chord intervals are 0-50ms,
    deliberate alternating play is 300ms+ — the window kills chords
    and never touches real play. (Gopher exempt: two-handed whacking
    is legitimate skill there.)"""

    def test_chord_second_pad_rejected_ttt(self):
        from unittest import mock
        from quant_pads.games.tictactoe import CHORD_LOCK_S
        g = make_ttt()
        g.chord_lock = CHORD_LOCK_S         # the REAL lock — this test
                                            # is exactly about it
        with mock.patch("time.monotonic", return_value=100.0):
            self.assertEqual(g.on_pad(0), "place")     # P1
        with mock.patch("time.monotonic", return_value=100.03):
            # 30ms later — the other half of the smack
            self.assertEqual(g.on_pad(5), "reject")
        self.assertIsNone(g.board[5])                  # NO mark
        self.assertEqual(g.current, 1)                 # still P2's turn

    def test_beyond_lockout_is_honest_play(self):
        from unittest import mock
        from quant_pads.games.tictactoe import CHORD_LOCK_S
        g = make_ttt()
        g.chord_lock = CHORD_LOCK_S
        with mock.patch("time.monotonic", return_value=100.0):
            g.on_pad(0)
        with mock.patch("time.monotonic", return_value=100.2):
            # 200ms on — a fast but deliberate block
            self.assertEqual(g.on_pad(5), "place")
        self.assertEqual(g.board[5], 1)

    def test_lockout_remeasures_per_acceptance(self):
        from unittest import mock
        from quant_pads.games.tictactoe import CHORD_LOCK_S
        g = make_ttt()
        g.chord_lock = CHORD_LOCK_S
        # three presses each 100ms apart: every other one dies
        with mock.patch("time.monotonic", return_value=100.0):
            self.assertEqual(g.on_pad(0), "place")
        with mock.patch("time.monotonic", return_value=100.1):
            self.assertEqual(g.on_pad(5), "reject")   # chord of first
        with mock.patch("time.monotonic", return_value=100.2):
            # 200ms after the ACCEPT — the reject did not re-arm it
            self.assertEqual(g.on_pad(5), "place")

    def test_chord_reject_is_heard_ttt(self):
        from unittest import mock
        from quant_pads.games.tictactoe import CHORD_LOCK_S
        g = make_ttt()
        g.chord_lock = CHORD_LOCK_S
        with mock.patch("time.monotonic", return_value=100.0):
            g.on_pad(0)
        g.events.clear()
        with mock.patch("time.monotonic", return_value=100.03):
            g.on_pad(5)
        # the reject blip is the feedback that teaches: one counted,
        # one didn't — silence would look like a dead pad
        self.assertIn("reject", g.events)

    def test_chord_no_instant_pair_judge_memory(self):
        from unittest import mock
        from quant_pads.games.memory import MemoryGame
        g = MemoryGame()
        g.start(2)
        with mock.patch("time.monotonic", return_value=100.0):
            self.assertEqual(g.on_pad(0), "pick")
        with mock.patch("time.monotonic", return_value=100.03):
            # the chorded second pad must NOT become an instant pair
            self.assertIsNone(g.on_pad(7))
        self.assertIsNone(g.second)                    # no judgment
        self.assertEqual(g.first, 0)                   # still one pick

    def test_memory_honest_second_pick_survives(self):
        from unittest import mock
        from quant_pads.games.memory import MemoryGame
        g = MemoryGame()
        g.start(2)
        with mock.patch("time.monotonic", return_value=100.0):
            g.on_pad(0)
        with mock.patch("time.monotonic", return_value=100.3):
            r = g.on_pad(7)
        self.assertIn(r, ("match", "miss"))            # judged, honest


class EndStateTest(unittest.TestCase):
    """End-state law: the moment of victory must CELEBRATE on the
    board, not erase itself. Regression: the winning line blinked
    and vanished like any other score, leaving a frozen anonymous
    board — no end signal at all at the exact climax."""

    def test_winning_line_never_vanishes(self):
        g = make_ttt(target=5)
        g.scores[0] = 4
        g.on_pad(0); g.on_pad(4); g.on_pad(1); g.on_pad(5)
        g.on_pad(2)                          # the winning line
        import time as t
        mono = t.monotonic()
        g.tick(mono + 10.0)                  # long past the blink
        self.assertEqual(g.board[0], 0)      # STILL there
        self.assertEqual(g.board[1], 0)
        self.assertEqual(g.board[2], 0)
        self.assertIn(0, g._scoring)         # still celebrating

    def test_winning_line_pulses_forever(self):
        g = make_ttt(target=5)
        g.scores[0] = 4
        g.on_pad(0); g.on_pad(4); g.on_pad(1); g.on_pad(5)
        g.on_pad(2)
        import time as t
        base = t.monotonic() + 2.0
        seen = set()
        for i in range(20):
            c = g.pad_color(0, base + i * 0.05)
            seen.add(c == (0, 0, 0))
        self.assertIn(True, seen)            # blinks off
        self.assertIn(False, seen)           # and on — forever

    def test_nonwinning_lines_still_vanish(self):
        # the core mechanic is untouched — only the FINAL line persists
        g = make_ttt()
        g.on_pad(0); g.on_pad(4); g.on_pad(1); g.on_pad(5); g.on_pad(2)
        import time as t
        g.tick(t.monotonic() + 1.0)
        self.assertIsNone(g.board[0])
        self.assertFalse(g.over)             # just a normal score

    def test_fork_win_keeps_both_lines(self):
        g = make_ttt(target=5)
        g.scores[0] = 3                      # fork (2pts) crosses it
        for pad in (0, 12, 1, 13, 5, 14, 8, 15):
            g.on_pad(pad)
        g.on_pad(2)                          # the fork, and the win
        self.assertTrue(g.over)
        import time as t
        g.tick(t.monotonic() + 10.0)
        for w in ((0, 1, 2), (2, 5, 8)):
            for p in w:
                self.assertEqual(g.board[p], 0, f"pad {p} of {w}")

    def test_gopher_final_round_arpeggio_not_whistle(self):
        clk = [1000.0]
        import random as r
        from quant_pads.games.gopher import GopherGame
        g = GopherGame(rng=r.Random(1), clock=lambda: clk[0])
        g.start(2)
        # run player 1's round out
        g.on_pad(3)
        for _ in range(200):
            clk[0] += 0.5
            g.tick(clk[0])
            if g.current == 1:
                break
        g.events.clear()
        # player 2 — the final round
        g.on_pad(3)
        for _ in range(200):
            clk[0] += 0.5
            g.tick(clk[0])
            if g.over:
                break
        self.assertIn("win", g.events)
        self.assertNotIn("round_end", g.events)   # no mud

    def test_gopher_midgame_round_end_whistles(self):
        clk = [1000.0]
        import random as r
        from quant_pads.games.gopher import GopherGame
        g = GopherGame(rng=r.Random(1), clock=lambda: clk[0])
        g.start(2)
        g.on_pad(3)
        events = []
        for _ in range(200):
            clk[0] += 0.5
            g.tick(clk[0])
            events.extend(g.events)
            g.events = []
            if g.current == 1:
                break
        self.assertIn("round_end", events)   # handoff still whistles


class HostTest(unittest.TestCase):
    def test_robot_hosts_setup_misses_and_final_scores(self):
        from quant_pads import games, lcd, robot
        font = lcd.Font([bytes(8)] * 256, 8, 8)
        m = games.GamesMode(None, font, font)

        def check(draw, t, gesture):
            actual, expected = lcd.Canvas(), lcd.Canvas()
            draw(actual, t)
            mode = "relief" if gesture == "relief" else "idle"
            robot.draw(expected, mode, t, gesture, t % 1, 3)
            for i in range(0, len(actual.buf), lcd.ROW_BYTES):
                self.assertEqual(actual.buf[i:i+12], expected.buf[i:i+12], gesture)

        check(m.draw_right, 0.3, "wink")
        m._state, m._game = "running", fresh_game()
        pairs = pairs_of(m._game)
        m._game.on_pad(pairs[0][0])
        m._game.on_pad(pairs[1][0])
        check(m.draw_left, 1.3, "bonk")
        m._game.over = True
        check(m.draw_left, 4.5, "shades")
        check(m.draw_left, 5.3, "relief")

    def test_memory_names_only_the_open_color_and_counts_attempts(self):
        g = fresh_game()
        a, b = pairs_of(g)[0]
        self.assertNotIn("red", g.cue(1).action)
        g.on_pad(a)
        self.assertEqual(g.cue(1).action, "Find red")
        g.on_pad(a)
        self.assertEqual(g.tries, 0)
        g.on_pad(b)
        self.assertEqual(g.tries, 1)
        self.assertEqual(g.cue(g._picked_at).gesture, "grin")

    def test_gopher_countdown_and_streak(self):
        g, clk = make_gopher()
        g.on_pad(0)
        self.assertEqual(g.cue(clk()).headline, "Ready in 3")
        drive(g, clk, 3.2)
        g._gophers[0] = (1, clk()+1)
        self.assertEqual(g.on_pad(0), "blue")
        self.assertEqual(g.cue(clk()).action, "Blue +2")
        self.assertEqual(g.streak, 1)
        g.on_pad(0)
        self.assertEqual(g.streak, 0)

    def test_score_credits_previous_player(self):
        g = make_ttt()
        for i in [0, 4, 1, 5, 2]:
            g.on_pad(i)
        self.assertEqual(g.current, 1)
        self.assertEqual(g.cue(g._placed_at).headline, "P1  Line!  +1")
        self.assertIn("Blue", g.cue(g._placed_at+1).headline)

    def test_sound_tables_render_cleanly(self):
        import numpy as np
        from quant_pads.games import GamesMode, GAMES, synth
        for cls, _ in GAMES.values():
            for notes in cls.SOUNDS.values():
                for voice, pitch, vel, delay in notes:
                    fn = getattr(synth, voice)
                    buf = fn(vel, **{GamesMode._pitch_kw(voice, fn): pitch})
                    self.assertTrue(np.isfinite(buf).all())
                    self.assertGreater(np.max(np.abs(buf)), 0.1)
                    self.assertAlmostEqual(buf[-1], 0, places=4)
