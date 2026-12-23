# Copyright (C) 2025 Krzysztof Suchcicki
# SPDX-License-Identifier: GPL-3.0-or-later

"""4x4 Tic-Tac-Toe — continuous territory skirmish, the strategy game.

Players alternate placing marks of their color on the 4x4 board. Any
three of your marks in a row — horizontal, vertical, diagonal — score
a point and DISAPPEAR: blocking is never permanent, the board never
grinds into a draw, and the skill is fork-building — two threats at
once, because a defender can only spoil one placement per turn. One
placement completing two lines scores both. First to the target wins.

Turn indication lives ON THE BOARD, not the screen: empty pads breathe
faintly in the current player's color — every placement passes the
turn, so a screen flash per turn would be pure noise. No randomness
and no clock-critical logic — the clock only drives the score-blink
cosmetic, so direct time.monotonic is fine here (unlike gopher).

THE OVERWRITE RULE: a full board with nothing mid-vanish is a
deadlock — no placements possible, nothing able to score. Then the
current player may OVERWRITE any pad with their color (stealing
opponent marks is the endgame kill move). Overwrite mode is derived
per turn, never latched: scoring frees cells, so the next player is
automatically back to empty-pads-only. In overwrite mode the board
signals it — opponent pads gently pulse, yours burn steady.
"""

import math
import time

from .host import Cue, FINISH, WELCOME, melody

TARGET_DEFAULT = 5
TARGET_MIN, TARGET_MAX = 1, 99
CHORD_LOCK_S = 0.15   # two pads landing within this window are ONE
                      # hand's accident, not two moves — a smacked
                      # chord is 0-50ms, deliberate alternating play
                      # is 300ms+ (you must see and decide first)
SCORE_BLINK_S = 0.7      # scored lines blink, then free their cells

# player colors — party-conventional, maximally distinct on the pads
PLAYER_COLORS = (
    (230, 0, 0),         # P1 red
    (0, 80, 255),        # P2 blue
    (255, 200, 0),       # P3 yellow
    (0, 200, 0),         # P4 green
)


def _build_icon():
    """A four-by-four game in miniature with a winning diagonal."""
    tiles = {
        "X": ("#..#", ".##.", ".##.", "#..#"),
        "O": (".##.", "#..#", "#..#", ".##."),
        " ": ("....",)*4,
    }
    rows = []
    gap = ".#.".join(["...."]*4)
    for line in ("X O ", " XO ", "O X ", "   O"):
        if rows:
            rows.extend((gap, "#"*25, gap))
        for y in range(4):
            rows.append(".#.".join(tiles[ch][y] for ch in line))
    return tuple(rows)


ICON = _build_icon()


# all 24 three-cell windows on a 4x4: 8 horizontal + 8 vertical + 8 diagonal
def _windows():
    wins = []
    for r in range(4):
        for c in range(2):
            wins.append(tuple(r * 4 + c + k for k in range(3)))
    for c in range(4):
        for r in range(2):
            wins.append(tuple((r + k) * 4 + c for k in range(3)))
    for r in range(2):
        for c in range(2):
            wins.append(tuple((r + k) * 4 + c + k for k in range(3)))
            wins.append(tuple((r + k) * 4 + (c + 2) - k for k in range(3)))
    return tuple(wins)


WINDOWS = _windows()
assert len(WINDOWS) == 24
assert len(set(WINDOWS)) == 24


class TicTacToeGame:
    name = "4X4 TIC-TAC-TOE"
    ICON = ICON
    rules = (
        "Tap a pulsing pad",
        "3 in a row = 1 point",
        "Scored lines clear",
        "Two lines? Score 2!",
        "Full board? Steal!",
    )
    SOUNDS = {
        "start": WELCOME, "win": FINISH,
        "place": melody(0.75, level=0.49),
        "reject": [("blip", 0.6, 0.2, 0.0)],
        "steal": [("rimshot", 0.8, 0.55, 0.0)],
        "locked": melody(0.75, 1, 0.75),
        "score": melody(1, 1.5),
        "fork": melody(1, 1.25, 1.5, 2, step=0.07),
    }

    def cue(self, mono):
        color = ("Red", "Blue", "Yellow", "Green")[self.current]
        action, hint = "Tap a pulsing pad", "Make a row of 3"
        if self.overwrite_mode():
            action, hint = "Steal any pad", "Full board!"
        elif None not in self.board:
            action, hint = "Wait for clear", "Lines vanish"
        title, face = f"{color}   First to {self.target}", ""
        if mono < self.score_until:
            title, face = self.score_call, "relief"
        return Cue(action, hint, title, max(self.scores) / self.target, face)

    WANTS_TARGET = True      # the shell offers knob-1 target tuning
    PLAYERS_MIN = 2          # solo tic-tac-toe is playing against
    PLAYERS_MAX = 4          # yourself — meaningless

    def __init__(self):
        self.start(2)

    def start(self, players: int, target: int = TARGET_DEFAULT) -> None:
        self.players = max(self.PLAYERS_MIN,
                           min(self.PLAYERS_MAX, players))
        self.score_until = 0
        self.target = max(TARGET_MIN, min(TARGET_MAX, target))
        self.board = [None] * 16     # pad idx -> player num or None
        self.scores = [0] * self.players
        self.current = 0
        self.over = False
        self.events = []
        self._scoring = {}           # pad idx -> clear-at time
        self._placed_at = 0.0        # last accepted placement (chords)
        self.chord_lock = CHORD_LOCK_S   # tunable: tests choreograph
                                         # instant sequences legitimately
        self.turn_at = time.monotonic()

    # -- input -----------------------------------------------------------------

    def overwrite_mode(self) -> bool:
        # derived per turn, NEVER latched: a full board with nothing
        # mid-vanish is a deadlock. Scoring always frees cells, so a
        # scoring overwrite hands the next player normal rules back —
        # exactly the user's law
        return (not self.over
                and not self._scoring
                and all(p is not None for p in self.board))

    def on_pad(self, idx: int):
        if self.over or idx < 0 or idx > 15:
            return None
        if idx in self._scoring:
            # a scored cell mid-blink — not free yet, not occupied either
            self.events.append("reject")
            return "reject"
        stealing = self.overwrite_mode()
        if self.board[idx] is not None and not stealing:
            # occupied — the rejection must NEVER burn your turn
            self.events.append("reject")
            return "reject"
        mono = time.monotonic()
        if mono - self._placed_at < self.chord_lock:
            # the second half of a chorded smack — one hand's accident
            # must not become two moves (it does happen)
            self.events.append("reject")
            return "reject"
        self._placed_at = mono
        self.board[idx] = self.current
        # scan: every window now monochromatic in the current color
        hits = [w for w in WINDOWS
                if idx in w and all(self.board[p] == self.current for p in w)]
        if hits:
            clear_at = mono + SCORE_BLINK_S
            self.score_until = clear_at
            play = "Fork!" if len(hits) > 1 else "Line!"
            self.score_call = f"P{self.current+1}  {play}  +{len(hits)}"
            for w in hits:
                for p in w:
                    self._scoring[p] = clear_at
            self.scores[self.current] += len(hits)
        winning = self.scores[self.current] >= self.target
        if winning:
            # the arpeggio IS the final score's voice — stacking the
            # cowbells under it was mud, not climax
            self.over = True
            self.events.append("win")
            return "win"
        if hits:
            self.events.append("fork" if len(hits) > 1 else "score")
        elif stealing:
            self.events.append("steal")
        else:
            self.events.append("place")
        self.current = (self.current + 1) % self.players
        if not hits and self.overwrite_mode():
            # the last free cell just filled without scoring — the
            # board is deadlocked NOW and the rules change under the
            # next player's fingers. A state transition this big must
            # be heard, not just inferred from a shimmer
            self.events.append("locked")
        if hits:
            return "score"
        return "steal" if stealing else "place"

    # -- frame -----------------------------------------------------------------

    def tick(self, mono: float) -> None:
        if self.over:
            # the winning line NEVER vanishes: it is the proof of
            # victory and the board's only end-of-game signal. It
            # stays in _scoring forever, pulsing in the winner's
            # color — a game that erases its own climax reads as
            # broken at the exact moment it should celebrate
            return
        # scored cells finish their blink and free themselves
        for p in [p for p, at in self._scoring.items() if mono >= at]:
            self.board[p] = None
            del self._scoring[p]

    # -- presentation ----------------------------------------------------------

    def pad_color(self, idx: int, mono: float):
        if idx in self._scoring and self.board[idx] is not None:
            # a scored line blinks in the scorer's color until tick
            # frees the cells — the disappearance is the point of the
            # game, so it must be SEEN
            if int(mono * 7) % 2:
                return PLAYER_COLORS[self.board[idx]]
            return (0, 0, 0)
        owner = self.board[idx]
        if owner is not None:
            c = PLAYER_COLORS[owner]
            if owner != self.current and self.overwrite_mode():
                # stealable things shimmer: everything that is not
                # yours gently pulses, yours burn steady
                dim = 0.55 + 0.45 * (0.5 + 0.5 * math.sin(mono * 3.0))
                return tuple(int(x * dim) for x in c)
            return c
        if not self.over:
            # the board tells you whose turn it is: empty pads breathe
            # faintly in the current player's color — dim enough never
            # to be mistaken for a placed mark
            breath = 0.04 + 0.05 * (0.5 + 0.5 * math.sin(mono * 3.0))
            c = PLAYER_COLORS[self.current]
            return tuple(int(x * breath) for x in c)
        return (0, 0, 0)

    def phase(self) -> tuple:
        if self.over:
            best = max(self.scores)
            winners = [i + 1 for i, s in enumerate(self.scores)
                       if s == best]
            head = ("TIE!" if len(winners) > 1 else f"P{winners[0]} WINS!")
            chunks = [f"P{i + 1}:{s}" for i, s in enumerate(self.scores)]
            return head, [" ".join(chunks), "", "PLAY = new game"]
        chunks = [f"P{i + 1}:{s}" for i, s in enumerate(self.scores)]
        lines = [" ".join(chunks), f"First to {self.target}"]
        if self.overwrite_mode():
            lines.insert(1, "STEAL ANY PAD!")
        return (f"PLAYER {self.current + 1}", lines)

    def winner(self):
        if not self.over:
            return None
        best = max(self.scores)
        winners = [i for i, s in enumerate(self.scores) if s == best]
        return winners if len(winners) > 1 else winners[0]
