# Copyright (C) 2026 Krzysztof Suchcicki
# SPDX-License-Identifier: AGPL-3.0-or-later

"""SHIPS — two captains, two private fleets, one shared ocean."""

import math
import time

from .. import ui
from . import seascape
from . import icons
from .host import Cue, FINISH, melody

OCEAN = (0, 7, 54)
SONAR = (36, 54, 127)
# Keep channels within the MK2's 7-bit range so the fade starts immediately.
FLEET = ((127, 48, 0), (0, 127, 127))
COLORS = ("Orange", "Cyan")
RED = (127, 0, 0)
MISS = (20, 25, 30)
# Stretch the animation timeline, including the motion within each scene.
SLOWDOWN = 2.0
FLIGHT = 0.32 * SLOWDOWN
AFTERMATH = {"miss": 0.42 * SLOWDOWN, "hit": 0.60 * SLOWDOWN, "sunk": 1.25 * SLOWDOWN}
SWARM = 0.80 * SLOWDOWN
FADE = 0.24 * SLOWDOWN
BLINK = 0.20 * SLOWDOWN
SONAR_DURATION = 2.4 * SLOWDOWN
# Two opposite two-pad silhouettes circle the rim. Never sample real ships.
RIM = (0, 1, 2, 3, 7, 11, 15, 14)
SECTORS = ("Top left", "Top right", "Bottom left", "Bottom right")


def sector(i):
    return (i // 8) * 2 + (i % 4) // 2


class DeepSignal:
    name = "SHIPS"
    PLAYERS_MIN = PLAYERS_MAX = 2
    ICON = icons.DEEP_SIGNAL
    rules = (
        "Hide 2 ships each",
        "2 pads per ship",
        "Hit? Shoot again!",
        "One sonar scan each",
        "Sink both to win",
    )
    SOUNDS = {
        "start": [("game_chime", 2, 0.55, 0), ("game_chime", 2, 0.38, 0.21)],
        "place": melody(0.75, 1, level=0.46),
        "lock": melody(1, 1.5, 1),
        "scan": [("game_chime", 2.5, 0.58, 0), ("game_chime", 2.5, 0.4, 0.18)],
        "fire": [("torpedo", 1, 0.78, 0)],
        "miss": [("sea_spray", 1, 0.74, 0)],
        "hit": [("hull_burst", 1, 0.81, 0)],
        "sunk": [("hull_burst", 0.72, 0.88, 0), ("foundering", 1, 0.78, 0.32)],
        "win": FINISH,
    }
    summary = "SHIPS SUNK"

    def __init__(self, clock=time.monotonic):
        self.clock = clock
        self.start(2)

    def start(self, players):
        self.players = 2
        self.current = 0
        self.stage = "place"
        self.fleets = [[], []]
        self.shots = [{}, {}]  # public outcomes, indexed by shooter
        self.scores = [0, 0]
        self.result = None
        self.scans = [None, None]  # (sector, echo at ping time) per player
        self.zone = 0
        self.highlight_at = None
        self.anchor = None
        self.vertical = False
        self.warning = ""
        self.events = []
        self.over = False

    def preview(self):
        if self.anchor is None:
            return set()
        i = self.anchor
        step = 4 if self.vertical else 1
        # At a far edge, grow back toward the center.
        return {i, i + (-step if (i // step) % 4 == 3 else step)}

    def overlaps(self):
        return any(ship & self.preview() for ship in self.fleets[self.current])

    def controls(self):
        """Labels align with buttons 5 and 8 above the right LCD."""
        if self.stage == "ready":
            return "", "READY"
        if self.stage == "place":
            undo = "UNDO" if self.fleets[self.current] else ""
            ok = self.anchor is not None and not self.overlaps()
            return undo, ("LOCK" if undo else "PLACE") if ok else ""
        if self.stage == "aim" and self.scans[self.current] is None:
            # With one untried pad, an echo would identify the exact target.
            return ("PING" if len(self._untried()) >= 2 else ""), ""
        return "", ""

    def on_encoder(self, idx, delta):
        if self.stage == "place" and idx == 1 and delta:
            self.vertical = delta > 0
        if self.stage == "aim" and idx == 5 and self.scans[self.current] is None:
            self.zone = (self.zone + delta) % 4
            self.highlight_at = self.clock()

    def on_button(self, name):
        left, right = self.controls()
        p = self.current
        if name == "display5" and left == "UNDO":
            previous = self.fleets[p].pop()
            self.anchor = min(previous)
            self.vertical = max(previous) - self.anchor == 4
        elif name == "display5" and left == "PING":
            area = self._untried()
            echo = any(ship & area for ship in self.fleets[1-p])
            self.scans[p] = (self.zone, echo)
            self.highlight_at = self.clock()
            self.events.append("scan")
            self.warning = ""
        elif name == "display8" and right:
            if self.stage == "ready":
                self._begin_turn(self.clock())
            elif self.stage == "place":
                self.fleets[p].append(self.preview())
                self.anchor = None
                if len(self.fleets[p]) == 1:
                    self.events.append("place")
                else:
                    self.events.append("lock")
                    self.vertical = False
                    self.current = 1-p
                    if p == 1:
                        self.stage = "ready"

    def _begin_turn(self, mono):
        self.stage = "swarm"
        self.turn_at = mono
        self.zone = 0
        self.highlight_at = None
        self.warning = ""

    def on_pad(self, idx):
        if self.stage == "place":
            self.anchor = idx
        elif self.stage == "aim":
            if idx in self.shots[self.current]:
                self.warning = "Already fired"
                return
            self.highlight_at = None
            self.warning = ""
            self.target = idx
            self.launched = self.clock()
            self.stage = "flight"
            self.events.append("fire")
            return "fire"

    def _ship(self):
        return next((s for s in self.fleets[1-self.current] if self.target in s), None)

    def tick(self, mono):
        if self.stage == "swarm" and mono - self.turn_at >= SWARM:
            self.stage = "aim"
        if self.stage not in ("flight", "impact"):
            return
        elapsed = mono - self.launched
        if self.stage == "flight" and elapsed >= FLIGHT:
            ship = self._ship()
            shots = self.shots[self.current]
            self.result = "miss" if ship is None else "hit"
            shots[self.target] = self.result
            if ship and ship.issubset(shots):
                self.result = "sunk"
                self.scores[self.current] += 1
                for cell in ship:
                    shots[cell] = "sunk"
            self.events.append(self.result)
            self.stage = "impact"
        if self.stage == "impact" and elapsed >= FLIGHT + AFTERMATH[self.result]:
            if self.scores[self.current] == 2:
                self.stage = "over"
                self.over = True
                self.events.append("win")
            elif self.result == "miss":
                self.current = 1 - self.current
                self._begin_turn(mono)
            else:
                self.stage = "aim"

    def pad_color(self, idx, mono):
        p = self.current
        if self.stage == "ready":
            return OCEAN
        if self.stage == "place":
            if idx in self.preview():
                if self.overlaps():
                    return RED
                pulse = 0.7 + 0.28 * math.sin(7 * mono / SLOWDOWN)
                return tuple(int(v*pulse) for v in FLEET[p])
            return FLEET[p] if any(idx in s for s in self.fleets[p]) else OCEAN
        if self.stage == "flight" and idx == self.target:
            return (180, 190, 210)
        # Blend the incoming fleet into this shooter's own history.
        history = self._history_color(idx, mono)
        if self.stage == "swarm":
            age = max(0, mono - self.turn_at)
            head = min(len(RIM)-2, int(age * 10 / SLOWDOWN))
            pair = (RIM[head], RIM[head+1])
            moving = idx in pair or 15-idx in pair
            color = FLEET[1-p] if moving else OCEAN
            strength = max(0, min(1, (SWARM - age) / FADE))
            return tuple(round(b + (v-b)*strength) for b, v in zip(history, color))
        if idx in self.shots[p]:
            return history
        # Light every untargeted pad in the sector equally, including empty sea.
        if self.stage == "aim" and self.highlight_at is not None and sector(idx) == self.zone:
            age = mono - self.highlight_at
            if 0 <= age < SONAR_DURATION:
                strength = min(1, (SONAR_DURATION-age) / (0.5 * SLOWDOWN))
                return tuple(base + round((peak-base)*strength)
                             for base, peak in zip(OCEAN, SONAR))
        return OCEAN

    def _history_color(self, idx, mono):
        result = self.shots[self.current].get(idx)
        if result is None:
            return OCEAN
        if result == "miss":
            return MISS
        color = FLEET[1-self.current]
        if result == "sunk":
            return color
        age = max(0, mono - self.launched - FLIGHT)
        return color if int(age / BLINK) % 2 == 0 else RED

    def _untried(self):
        return {i for i in range(16)
                if sector(i) == self.zone and i not in self.shots[self.current]}

    def cue(self, mono):
        p = self.current
        if self.stage == "ready":
            return Cue("Both can look!", "Press READY", "", 0, "wink")
        if self.stage == "place":
            color = COLORS[p]
            if self.overlaps():
                return Cue("Ships overlap", "Move or rotate", "", 0, "bonk")
            if self.anchor is None:
                if not self.fleets[p]:
                    return Cue(f"P{2-p} look away!", f"{color}: tap a pad", "", 0, "doze")
                return Cue("Tap a blue pad", f"{color} fleet", "", 0, "look")
            return Cue("Tap to move", "LOCK hides fleet" if self.fleets[p] else "PLACE to confirm",
                       "", 0)
        if self.stage == "swarm":
            return Cue(f"Hunt {COLORS[1-p]}!", "Watch the pads", "", 0, "wink")
        if self.warning:
            return Cue(self.warning, "Tap a blue pad", "", 0, "bonk")
        hint = f"Hunt {COLORS[1-p]}"
        return Cue("Tap blue to fire", hint, "", 0, "look")

    def winner(self):
        return self.current if self.over else None

    def phase(self):
        if self.over:
            return f"P{self.current+1} WINS!", []
        return f"PLAYER {self.current+1}", [self.cue(self.clock()).action]

    def draw_panel(self, c, half, small, big):
        """Return False to use the standard robot or final scoreboard."""
        if self.stage in ("flight", "impact"):
            elapsed = self.clock() - self.launched
            seascape.draw(c, half, elapsed / SLOWDOWN, FLIGHT / SLOWDOWN,
                          self._ship() is not None,
                          self.result if self.stage == "impact" else None, small)
            return True
        if half == 0 or self.over:
            return False
        for x, label in zip((0, 192), self.controls()):
            if label:
                ui.badge(c, x+2, 0, 60, label, small)
        p = self.current
        if self.stage in ("ready", "swarm"):
            if self.stage == "ready":
                message, detail = "Fleets locked", "Player 1 fires first"
            else:
                message = f"P{p+1} to fire"
                detail = f"Sunk   P1 {self.scores[0]}    P2 {self.scores[1]}"
            ui.label(c, 0, 16, 256, message, big, "center")
            ui.label(c, 0, 38, 256, detail, small, "center")
            seascape.waves(c, 0, 57, self.clock() / SLOWDOWN)
        elif self.stage == "place":
            ui.label(c, 64, 2, 128, f"Ship {len(self.fleets[p])+1} of 2", small, "center")
            ui.label(c, 0, 18, 256, "Vertical" if self.vertical else "Horizontal", big, "center")
            ui.label(c, 0, 42, 256, "Knob 1   Left = across", small, "center")
            ui.label(c, 0, 54, 256, "Right = down", small, "center")
        else:
            self._draw_sonar(c, small, big)
        return True

    def _draw_sonar(self, c, small, big):
        p = self.current
        scan = self.scans[p]
        if scan is None:
            zone = self.zone
            ready = len(self._untried()) >= 2
            ui.label(c, 66, 2, 92, "SONAR x1", small)
            title = SECTORS[zone]
            lines = ("Knob 5 picks area", "PING checks for ships" if ready
                     else "Need 2+ blue pads")
        else:
            zone, echo = scan
            ui.badge(c, 2, 0, 116, "LAST PING", small)
            title = "ECHO" if echo else "NO ECHO"
            lines = (SECTORS[zone], "Unhit part detected" if echo
                     else "No unhit parts found")
        ui.label(c, 158, 2, 96, f"Sunk {self.scores[p]}/2", small, "right")
        ui.label(c, 56, 15, 198, lines[0], small, "center")
        ui.label(c, 56, 26, 198, title, big, "center")
        ui.label(c, 56, 48, 198, lines[1], small, "center")

        # A question mark means untried, never a hint at a ship's position.
        c.frame_rect(2 + 25*(zone%2), 14 + 25*(zone//2), 24, 24)
        for i in range(16):
            col, row = i%4, i//4
            x, y = 4 + 11*col + 3*(col//2), 16 + 11*row + 3*(row//2)
            if i in self.shots[p]:
                if self.shots[p][i] == "miss":
                    c.fill_rect(x+3, y+3, 3, 3)
                else:
                    for k in range(7):
                        c.fill_rect(x+k, y+k, 2, 2)
                        c.fill_rect(x+6-k, y+k, 2, 2)
            elif sector(i) == zone:
                c.fill_rect(x, y, 9, 9)
                c.text(x+1, y+1, "?", small, on=False)
            else:
                c.frame_rect(x, y, 9, 9)
