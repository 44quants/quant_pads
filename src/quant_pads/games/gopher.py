# Copyright (C) 2025 Krzysztof Suchcicki
# SPDX-License-Identifier: GPL-3.0-or-later

"""Gopher — whack-a-mole for the 4x4, the reflex-and-discipline game.

Gophers pop out of pads as colors: whack them before they dive back.
The cast is the game — green commons are lazy, blues dive fast, gold
flashes once for big points, and red bombs cost you: speed is nothing
without discipline. Each player gets one escalating round; hit any pad
to take your turn. Party turnover beats marathon play.

The clock is injectable (clock=time.monotonic default) — timing IS
this game, so tests must drive it, not sleep through it.
"""

import math
import random
import time

from .host import Cue, FINISH, WELCOME, melody

ROUND_S = 45.0          # one round per player — party turnover
COUNTDOWN_S = 3.0       # beeps before the chaos
HIT_FLASH_S = 0.15      # white pop where the gopher died
BOMB_FLASH_S = 0.25     # the whole board convulses red
DIVE_WARN = 0.25        # last fraction of a lifetime — blink warning

# the cast: (color, lifetime s, points, spawn weight).
# Lifetimes shrink as the round escalates — these are the base values.
GREEN = ((0, 220, 0), 1.6, 1, 60)
BLUE = ((0, 120, 255), 1.05, 2, 25)
GOLD = ((255, 200, 0), 0.7, 5, 5)
BOMB = ((230, 0, 0), 1.3, -2, 10)
CAST = (GREEN, BLUE, GOLD, BOMB)

# the gopher icon: Go-mascot inspired — giant wide-set eyes dominate
# the face, blob body, feet peeking, ear bumps peeking over the crown
# (side-placed ears read as horns; ears must overlap the crown itself).
# Solid blob with carved features: at 1bpp the silhouette carries
GOPHER_ICON = (
    ".....###........###.....",
    "....#####......#####....",
    "....################....",
    ".....##############.....",
    "....################....",
    "...###...######...###...",
    "...##.....####.....##...",
    "..##.......##.......##..",
    "..##...##..##...##..##..",
    "..##...##..##...##..##..",
    "..###.....####.....###..",
    "..####...######...####..",
    "...##################...",
    "...########..########...",
    "....################....",
    ".....######.#.#####.....",
    "....################....",
    "....################....",
    "....################....",
    "....################....",
    "....################....",
    ".....##############.....",
    "......############......",
    "....################....",
    "....#####......#####....",
)


class GopherGame:
    name = "GOPHER"
    # The rules badge has room for a pair of paws and two buck teeth.
    ICON = (
        "....###........###....",
        "...#####......#####...",
        "...##.##########.##...",
        "....##############....",
        "...################...",
        "..###...######...###..",
        "..##.....####.....##..",
        ".##.......##.......##.",
        ".##...##..##...##..##.",
        ".##...##..##...##..##.",
        ".###.....####.....###.",
        ".####...######...####.",
        ".########....########.",
        ".#########..#########.",
        "..#####........#####..",
        "..######..##..######..",
        "...#####..##..#####...",
        "...################...",
        ".###.###.####.###.###.",
        ".##.#.##.####.##.#.##.",
        "......................",
        "######################",
    )
    # every line must fit left of the icon — short and punchy
    rules = (
        "Hit the lit pads",
        "Green +1    Blue +2",
        "Gold  +5    Red  -2",
        "Blinking? Hurry!",
        "45s per player",
    )
    SOUNDS = {
        "start": WELCOME, "win": FINISH,
        "hit": [("rimshot", 1.1, 0.75, 0.0)],
        "blue": melody(1.5),
        "gold": melody(1.5, 2, 2.5, step=0.065),
        "bomb": [("zap", 0.55, 0.65, 0.0)],
        "whiff": [("blip", 0.6, 0.2, 0.0)],
        "countdown": melody(0.75, level=0.48),
        "go": melody(2),
        "round_end": melody(1.5, 1, step=0.14),
    }

    def cue(self, mono):
        if self.stage == "ready":
            return Cue("Tap any pad", "When ready", "45 seconds each", 1, "wink")
        if self.stage == "countdown":
            left = max(0, COUNTDOWN_S - (mono - self._stage_at))
            return Cue("Get ready", "Avoid red", f"Ready in {max(1, math.ceil(left))}",
                       left / COUNTDOWN_S, "look")
        left = self.remaining()
        action, face = ("Hit the lights", "active")
        if mono < self.feedback_until:
            action, face = self.feedback
        return Cue(action, "Avoid red (-2)", f"{math.ceil(left)}s    Streak {self.streak}",
                   left / ROUND_S, face)

    def __init__(self, rng=None, clock=time.monotonic):
        self._rng = rng or random.Random()
        self._clock = clock
        self.start(1)

    def start(self, players: int) -> None:
        self.players = max(1, players)
        self.scores = [0] * self.players
        self.current = 0              # whose round it is
        self.stage = "ready"          # ready | countdown | round | over
        self.over = False
        self.events = []
        self._gophers = {}            # pad -> (type idx, dies at)
        self._hit_flash = {}          # pad -> flash until
        self._bomb_until = 0.0        # board-wide red convulsion
        self._stage_at = 0.0          # countdown/round start time
        self._next_spawn = 0.0
        self._beeps = 0               # countdown beeps emitted
        self.turn_at = self._clock()

    # -- input -----------------------------------------------------------------

    def on_pad(self, idx: int):
        mono = self._clock()
        if self.over:
            return None
        if self.stage == "ready":
            # any pad takes the hot seat — natural party interface:
            # the controller physically changes hands on this press
            self.streak = 0
            self.feedback_until = 0
            self.stage = "countdown"
            self._stage_at = mono
            self._beeps = 0
            return "countdown"
        if self.stage != "round":
            return None                # mid-countdown mashing is inert
        if idx in self._gophers:
            ti, _dies = self._gophers.pop(idx)
            color, _life, pts, _w = CAST[ti]
            self.scores[self.current] += pts
            self.feedback_until = mono + 0.5
            self.streak = self.streak + 1 if pts > 0 else 0
            self.feedback = (("Green +1", "wink"), ("Blue +2", "wink"),
                             ("Gold +5!", "relief"), ("Bomb -2", "bonk"))[ti]
            if pts < 0:
                self._bomb_until = mono + BOMB_FLASH_S
                self.events.append("bomb")
                return "bomb"
            self._hit_flash[idx] = mono + HIT_FLASH_S
            ev = ("hit", "blue", "gold")[ti]
            self.events.append(ev)
            return ev
        # an empty hole — the whiff is never punished, just heard
        self.streak = 0
        self.events.append("whiff")
        return "whiff"

    # -- the world -------------------------------------------------------------

    def tick(self, mono: float) -> None:
        if self.over:
            return
        if self.stage == "countdown":
            elapsed = mono - self._stage_at
            beeps_due = int(elapsed) + 1
            while self._beeps < min(beeps_due, int(COUNTDOWN_S)):
                self._beeps += 1
                self.events.append("countdown")
            if elapsed >= COUNTDOWN_S:
                self.stage = "round"
                self._stage_at = mono
                self._next_spawn = mono + 0.4   # breath before the first
                self.events.append("go")
            return
        if self.stage != "round":
            return
        elapsed = mono - self._stage_at
        if elapsed >= ROUND_S:
            self.stage = "ready"
            self._gophers.clear()
            self.current += 1
            if self.current >= self.players:
                self.over = True
                self.stage = "over"
                # the arpeggio IS the final whistle — stacking the
                # round-end whistle under it is mud, not climax
                self.events.append("win")
            else:
                self.events.append("round_end")
                self.turn_at = mono
            return
        # expire divers, spawn newcomers on the escalating pace
        for pad in [p for p, (ti, dies) in self._gophers.items()
                    if mono >= dies]:
            del self._gophers[pad]
        if mono >= self._next_spawn:
            frac = elapsed / ROUND_S
            cap = 1 + int(frac * 2.999)         # 1 -> 3 concurrent
            if len(self._gophers) < cap:
                free = [p for p in range(16) if p not in self._gophers]
                if free:
                    pad = self._rng.choice(free)
                    ti = self._rng.choices(range(4),
                                           weights=[c[3] for c in CAST])[0]
                    life = CAST[ti][1] * (1.0 - 0.3 * frac)  # faster late
                    self._gophers[pad] = (ti, mono + life)
            interval = 1.1 - 0.65 * frac        # 1.1s -> 0.45s
            self._next_spawn = mono + interval

    # -- presentation ----------------------------------------------------------

    def pad_color(self, idx: int, mono: float):
        if mono < self._bomb_until:
            # the detonation convulses the whole board — party screamer
            return (200, 0, 0) if int(mono * 20) % 2 else (60, 0, 0)
        if idx in self._hit_flash and mono < self._hit_flash[idx]:
            return (255, 255, 255)             # the kill-pop
        if idx in self._gophers and self.stage == "round":
            ti, dies = self._gophers[idx]
            color = CAST[ti][0]
            life = CAST[ti][1]
            remain = dies - mono
            if remain < life * DIVE_WARN:
                # blink warning: the dive is coming, swing NOW
                return color if int(mono * 8) % 2 else (0, 0, 0)
            return color
        return (0, 0, 0)

    def remaining(self):
        return max(0.0, ROUND_S - (self._clock() - self._stage_at))

    def phase(self) -> tuple:
        if self.over:
            best = max(self.scores)
            winners = [i + 1 for i, s in enumerate(self.scores)
                       if s == best]
            head = ("TIE!" if len(winners) > 1 else f"P{winners[0]} WINS!")
            lines = [f"P{i + 1}:{s}" for i, s in enumerate(self.scores)]
            return head, [" ".join(lines), "", "PLAY = new game"]
        if self.stage == "ready":
            return (f"PLAYER {self.current + 1}",
                    ["Hit any pad", "When ready!", "",
                     f"Score: {self.scores[self.current]}"])
        if self.stage == "countdown":
            left = COUNTDOWN_S - (self._clock() - self._stage_at)
            return (f"PLAYER {self.current + 1}",
                    ["", "Ready...", str(max(1, math.ceil(left)))])
        # round in flight: score plus a text time-bar draining —
        # pressure you can read across the room
        remain = self.remaining()
        bars = int((remain / ROUND_S) * 20 + 0.5)
        return (f"P{self.current + 1}  {self.scores[self.current]}pts",
                ["#" * bars, f"{math.ceil(remain)}s"])

    def winner(self):
        if not self.over:
            return None
        best = max(self.scores)
        winners = [i for i, s in enumerate(self.scores) if s == best]
        return winners if len(winners) > 1 else winners[0]
