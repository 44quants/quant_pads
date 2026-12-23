# SPDX-License-Identifier: GPL-3.0-or-later
"""Catch descending stars on the physical bottom row (HID indices 12–15)."""

import random
import time

from .host import Cue, FINISH, WELCOME, melody

STARS = 20
BOTTOM = 12
FLASH = 0.42
GREEN = (0, 230, 60)
DARK = (0, 0, 0)


class StarfallGame:
    name = "STARFALL"
    ICON = (
        ".........##.........",
        ".........##.........",
        ".....##.####.##.....",
        ".....##.####.##.....",
        ".......######.......",
        "......########......",
        ".##################.",
        "..################..",
        "...##############...",
        "....############....",
        ".....##########.....",
        ".....##########.....",
        "....#####..#####....",
        "....###......###....",
        "....#..........#....",
        "....................",
        "##................##",
        "###..............###",
        ".##################.",
        "...##############...",
    )
    rules = (
        "Follow the blue star",
        "Wait for green",
        "Tap it on bottom row",
        "One tap per star",
        "20 stars, 1 pt each",
    )
    SOUNDS = {
        "start": WELCOME, "win": FINISH,
        "drop": melody(0.75, level=0.38),
        "land": melody(1.5, level=0.48),
        "catch": melody(2, 2.5, step=0.07),
        "early": melody(1, 0.75, level=0.45),
        "wrong": melody(1, 0.75, level=0.45),
        "late": melody(0.65, level=0.45),
        "pass": melody(1.5, 1),
    }

    def __init__(self, rng=None, clock=time.monotonic):
        self._rng = rng or random.Random()
        self._clock = clock
        self.start(1)

    def start(self, players):
        self.players = players
        self.current = 0
        self.scores = [0] * players
        # Shuffle once per match. Each set of four visits every lane.
        self.course = []
        for _ in range(STARS // 4):
            self.course.extend(self._rng.sample(range(4), 4))
        self.events = []
        self.over = False
        self.stage = "ready"
        self.index = 0

    def _drop(self, now):
        self.lane = self.course[self.index]
        speed = self.index / (STARS - 1)
        self.step = 0.26 - 0.13 * speed
        self.top = now
        self.landing = now + 3 * self.step
        self.deadline = self.landing + 0.5 - 0.22 * speed
        self.stage = "fall"
        self.events.append("drop")

    def _resolve(self, result, now):
        if result == "catch":
            self.scores[self.current] += 1
        self.result = result
        self.stage = "flash"
        self.next_at = now + FLASH
        self.events.append(result)
        return result

    def on_pad(self, idx):
        now = self._clock()
        if self.stage == "ready":
            self._drop(now)
            return "drop"
        if self.stage not in ("fall", "green") or not BOTTOM <= idx < 16:
            return None
        # A chord on the ready prompt is still just a start gesture.
        if self.index == 0 and now - self.top < 0.15:
            return None
        # Judge at the HID edge, even between two display ticks.
        if now < self.landing:
            return self._resolve("early", now)
        if now >= self.deadline:
            return self._resolve("late", now)
        return self._resolve("catch" if idx == BOTTOM + self.lane else "wrong", now)

    def tick(self, mono):
        if self.stage in ("fall", "green"):
            if mono >= self.deadline:
                self._resolve("late", mono)
            elif self.stage == "fall" and mono >= self.landing:
                self.stage = "green"
                self.events.append("land")
        elif self.stage == "flash" and mono >= self.next_at:
            self.index += 1
            if self.index < STARS:
                self._drop(mono)
            elif self.current + 1 < self.players:
                self.current += 1
                self.stage = "ready"
                self.index = 0
                self.events.append("pass")
            else:
                self.stage = "over"
                self.over = True
                self.events.append("win")

    def pad_color(self, idx, mono):
        if self.stage == "over":
            return DARK
        if self.stage == "ready":
            return (0, 25, 30) if idx >= BOTTOM else DARK
        row, lane = divmod(idx, 4)
        if lane == self.lane:
            if self.stage == "flash" and row == 3:
                return (225, 210, 80) if self.result == "catch" else (190, 0, 0)
            if self.stage in ("fall", "green"):
                if self.landing <= mono < self.deadline and row == 3:
                    return GREEN
                if mono < self.landing:
                    head = min(2, int((mono - self.top) / self.step))
                    if row == head:
                        return (0, 90, 255)
                    if row == head - 1:
                        return (0, 10, 40)
        return (0, 5, 9) if row == 3 else DARK

    def cue(self, mono):
        if self.stage == "ready":
            return Cue("Tap any pad", "Start your turn", "Catch on bottom row", 0, "wink")
        if self.stage == "flash":
            action = {"catch": "Caught! +1", "early": "Too soon",
                      "wrong": "Wrong lane", "late": "Too late"}[self.result]
            face = "relief" if self.result == "catch" else "bonk"
        elif mono >= self.landing:
            action, face = "Tap green!", "active"
        else:
            action, face = "Wait for green", "look"
        return Cue(action, "Bottom row only", f"Star {self.index+1} / {STARS}",
                   (self.index+1) / STARS, face)

    def winner(self):
        if not self.over:
            return None
        best = max(self.scores)
        leaders = [i for i, score in enumerate(self.scores) if score == best]
        return leaders[0] if len(leaders) == 1 else leaders

    def phase(self):
        if self.over:
            winner = self.winner()
            return ("TIE!" if isinstance(winner, list) else f"P{winner+1} WINS!"), []
        cue = self.cue(self._clock())
        return f"PLAYER {self.current+1}", [cue.action, cue.hint]
