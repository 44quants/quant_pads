# Copyright (C) 2025 Krzysztof Suchcicki
# SPDX-License-Identifier: GPL-3.0-or-later

"""Memory (concentration) — the classic pairs game on 16 RGB pads.

Eight pairs of distinct colors hide face-down. A pick flips a pad
face-up; a second pick either matches (a point, the pair blinks and
stays shown, same player goes again) or misses (both stay up for a
memorization beat, then hide and the turn passes). The game interface
the shell drives: start/on_pad/tick/pad_color/phase/over/winner.
"""

import random
import time

from .host import Cue, FINISH, WELCOME, melody

# 8 maximally distinct pair colors, hand-tuned for the MK2's RGB pads:
# even hue spacing plus white as the odd-one-out. Neighbors must be
# unmistakable mid-party — orange/yellow and cyan/white are the risky
# pairs, kept far apart in hue or brightness.
# v2 — the first palette failed on hardware: cyan-vs-blue and
# yellow-vs-orange were indistinguishable through the pad diffusers.
# The redesign separates suspect pairs in EVERY channel at once:
# hue AND total brightness. Warm side: orange stays deep amber while
# yellow goes bright light golden (4x the green, much higher overall
# level). Cool side: cyan leaves the blue neighborhood entirely for
# turquoise while blue goes deep pure saturated. White stays dim
# neutral so no bright color drifts into it. The final judge is the
# eye in front of the hardware, never this table.
PAIR_COLORS = (
    (230, 0, 0),       # red — pure anchor
    (230, 55, 0),      # orange — deep dark amber
    (255, 215, 40),    # yellow — bright light golden
    (0, 200, 0),       # green — pure
    (0, 230, 190),     # turquoise — bright, green-leaning
    (0, 0, 255),       # blue — deep saturated anchor
    (150, 0, 200),     # purple — red-shifted off blue
    (150, 150, 160),   # white — dim neutral
)
REVEAL_S = 1.0      # mismatch memorization window — classic memory pace
BLINK_S = 0.7       # match celebration blink
CHORD_LOCK_S = 0.15  # two pads within this window are one hand's
                     # accident, not two picks (it does happen)


# the mind: profile head with a circuit fan carved into the cranium —
# the user's reference pick. At this scale the head silhouette does
# the reading work; the interior is discipline: three spokes, three
# node rings, one hub, nothing more or it turns to noise
BRAIN_ICON = (
    "........#######......",
    "......###########....",
    ".....#######...###...",
    "....########.#.####..",
    "....#######...######.",
    "...######..#########.",
    "...#####...#####...#.",
    "...#####.........#.#.",
    "...#####...#####...#.",
    "..########..########.",
    "..##..######...#####.",
    ".###########.#.####..",
    "############...####..",
    "##################...",
    "..###############....",
    "...#############.....",
    "..##############.....",
    "...#############.....",
    "...#############.....",
    ".......##########....",
    ".......##########....",
    ".......###########...",
)


class MemoryGame:
    name = "MEMORY"
    ICON = BRAIN_ICON
    # event -> (voice, pitch, velocity, delay) notes. The shell drains
    # game.events and looks them up here — sound is the game's design,
    # not the shell's hardcoding
    rules = (
        "Flip two dark pads",
        "Same color? +1",
        "Match and go again",
        "Miss passes the turn",
        "Most pairs wins",
    )
    SOUNDS = {
        "start": WELCOME, "win": FINISH,
        "pick": melody(1, level=0.52),
        "match": melody(1.25, 1.5, 2),
        "miss": melody(1, 0.75, step=0.13, level=0.48),
    }

    @property
    def summary(self):
        return f"8 pairs in {self.tries} tries"

    def cue(self, mono):
        count = sum(self.scores)
        title = f"{count} / 8 pairs    Tries {self.tries}"
        if self.second is not None:
            action, hint, face = "No match", "Remember these", "bonk"
        elif self.first is not None:
            color = ("red", "orange", "yellow", "green", "teal", "blue",
                     "purple", "white")[self.board[self.first]]
            action, hint, face = f"Find {color}", "Flip a dark pad", "look"
        elif mono < self._blink_until:
            action, hint, face = "Pair! +1", "Go again", "love"
        else:
            action, hint, face = "Flip a dark pad", "Match two colors", ""
        return Cue(action, hint, title, count / 8, face)

    def __init__(self, rng=None):
        self._rng = rng or random.Random()
        self.start(2)

    def start(self, players: int) -> None:
        self.players = max(1, players)
        pair = list(range(8)) * 2
        self._rng.shuffle(pair)
        self.tries = 0
        self.board = pair                     # pad idx -> color idx
        self.matched = [False] * 16
        self.first = None                     # first pick awaiting its pair
        self.second = None                    # shown during the reveal window
        self.scores = [0] * self.players
        self.current = 0
        self.over = False
        self._lock_until = 0.0                # input locked during reveal
        self._picked_at = 0.0                 # last accepted pick (chords)
        self.chord_lock = CHORD_LOCK_S        # tunable for tests
        self._blink_until = 0.0               # celebration animation
        self._blink_pads = ()
        self.turn_at = time.monotonic()       # last turn change (flash)
        self.events = []                      # drained by the shell

    # -- input (reader thread — mutations are single assignments) ---------------

    def on_pad(self, idx: int):
        """One press -> "pick" | "match" | "miss", None when rejected.
        The shell maps events to sound; it cannot re-derive them from
        state because judging consumes first/second in-place."""
        mono = time.monotonic()
        if self.over or mono < self._lock_until:
            return None
        if self.matched[idx] or idx == self.first:
            return None
        if mono - self._picked_at < self.chord_lock:
            # a chorded smack must not become an instant pair-judge —
            # the second pad of one hand's accident is not a pick
            return None
        self._picked_at = mono
        if self.first is None:
            self.first = idx
            self.events.append("pick")
            return "pick"
        # second pick is on the table — judge the pair
        self.tries += 1
        self.second = idx
        if self.board[self.first] == self.board[idx]:
            self.scores[self.current] += 1
            self.matched[self.first] = self.matched[idx] = True
            self._blink_pads = (self.first, idx)
            self._blink_until = mono + BLINK_S
            self.first = self.second = None
            if all(self.matched):
                self.over = True
                # the final match IS the win — arpeggio, not chirp
                self.events.append("win")
            else:
                self.events.append("match")
            # a match keeps the turn — that IS the game
            return "match"
        self._lock_until = mono + REVEAL_S
        self.events.append("miss")
        return "miss"

    # -- animation (main-loop tick) ----------------------------------------------

    def tick(self, mono: float) -> None:
        if self.second is not None and mono >= self._lock_until:
            # the reveal window closed — hide the miss, pass the turn
            self.first = self.second = None
            self.current = (self.current + 1) % self.players
            if self.players > 1:
                # solo: the flash would fire on every miss — noise,
                # there is nobody to announce the turn to
                self.turn_at = mono

    # -- presentation -------------------------------------------------------------

    def pad_color(self, idx: int, mono: float):
        """(r, g, b) for one pad this frame — face-down pads are dark;
        face-up full color; matched pairs dim-steady after their blink."""
        if not self.matched[idx]:
            up = idx == self.first or idx == self.second
            if not up:
                return (0, 0, 0)
            return PAIR_COLORS[self.board[idx]]
        if idx in self._blink_pads and mono < self._blink_until:
            # celebration blink — ~6Hz square wave
            if int(mono * 6) % 2:
                return PAIR_COLORS[self.board[idx]]
            return (0, 0, 0)
        dim = tuple(c // 3 for c in PAIR_COLORS[self.board[idx]])
        return dim

    def phase(self) -> tuple:
        """(header, lines) for the right screen — the current moment's
        instruction, not the rules (those live on the left)."""
        if self.over:
            best = max(self.scores)
            winners = [i + 1 for i, s in enumerate(self.scores)
                       if s == best]
            head = ("TIE!" if len(winners) > 1
                    else f"P{winners[0]} WINS!")
            return head, self._score_lines() + ["", "PLAY = new game"]
        whose = f"PLAYER {self.current + 1}"
        if self.first is None and self.second is None:
            act = "Pick two pads"
        elif self.second is None:
            act = "Pick the pair!"
        else:
            act = "Remember..."
        return whose, [act, ""] + self._score_lines()

    def _score_lines(self) -> list:
        chunks = [f"P{i + 1}:{s}" for i, s in enumerate(self.scores)]
        # three score chunks per line keeps 4 players on 2 lines
        lines = []
        for i in range(0, len(chunks), 3):
            lines.append(" ".join(chunks[i:i + 3]))
        return lines

    def winner(self):
        if not self.over:
            return None
        best = max(self.scores)
        winners = [i for i, s in enumerate(self.scores) if s == best]
        return winners if len(winners) > 1 else winners[0]
