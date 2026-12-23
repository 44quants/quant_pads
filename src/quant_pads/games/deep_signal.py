# SPDX-License-Identifier: GPL-3.0-or-later
"""Deep Signal — two captains, two private fleets, one shared ocean."""

import math
import time

from .. import ui
from . import seascape
from .host import Cue, FINISH, melody

SEA = (0, 27, 105)
FLEET = ((0, 235, 88), (235, 0, 195))
HIT = (255, 105, 0)
SUNK = (240, 0, 0)
MISS = (20, 25, 30)
FLIGHT = 1.15
AFTERMATH = 1.25
SECTORS = ("Top left", "Top right", "Bottom left", "Bottom right")


def sector(i):
    return (i // 8) * 2 + (i % 4) // 2


class DeepSignal:
    name = "DEEP SIGNAL"
    PLAYERS_MIN = PLAYERS_MAX = 2
    ICON = (
        "..........#.........",
        "..........#####.....",
        "..........####......",
        "..........#.........",
        "........#####.......",
        ".......#######......",
        ".......#.#.#.#......",
        "....##########......",
        "....##########..####",
        "###################.",
        ".#################..",
        "..###############...",
        "....................",
        ".###...###...###....",
        "#...###...###...###.",
        "....................",
        ".....############...",
        "...###############..",
        ".....############...",
    )
    rules = (
        "Hide 2 ships each",
        "2 pads per ship",
        "Take turns firing",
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
        "sunk": [("hull_burst", 0.72, 0.88, 0), ("sea_spray", 1, 0.63, 0.53)],
        "win": FINISH,
    }
    summary = "SHIPS SUNK"

    def __init__(self, clock=time.monotonic):
        self.clock = clock
        self.start(2)

    def start(self, players):
        self.players = 2
        self.current = 0
        self.stage = "privacy"
        self.fleets = [[], []]
        self.shots = [{}, {}]  # public outcomes, indexed by shooter
        self.scores = [0, 0]
        self.result = None
        self.scans = [None, None]
        self.zone = 0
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
        if self.stage == "privacy":
            return "", "READY"
        if self.stage == "place":
            undo = "UNDO" if self.fleets[self.current] else ""
            ok = self.anchor is not None and not self.overlaps()
            return undo, ("LOCK" if undo else "PLACE") if ok else ""
        if self.stage == "aim" and self.scans[self.current] is None:
            return "PING", ""
        if self.stage == "pass":
            return "", "NEXT"
        return "", ""

    def on_encoder(self, idx, delta):
        if self.stage == "place" and idx == 1 and delta:
            self.vertical = delta > 0
        if self.stage == "aim" and idx == 5 and self.scans[self.current] is None:
            self.zone = (self.zone + delta) % 4

    def on_button(self, name):
        left, right = self.controls()
        p = self.current
        if name == "display5" and left == "UNDO":
            previous = self.fleets[p].pop()
            self.anchor = min(previous)
            self.vertical = max(previous) - self.anchor == 4
        elif name == "display5" and left == "PING":
            self.scans[p] = self.zone
            self.events.append("scan")
            self.warning = ""
        elif name == "display8" and right:
            if self.stage == "privacy":
                self.stage = "place"
            elif self.stage == "place":
                self.fleets[p].append(self.preview())
                self.anchor = None
                if len(self.fleets[p]) == 1:
                    self.events.append("place")
                else:
                    self.events.append("lock")
                    self.current = 1-p
                    self.vertical = False
                    self.stage = "privacy" if p == 0 else "pass"
            elif self.stage == "pass":
                self.stage = "aim"
                self.zone = 0
                self.warning = ""

    def on_pad(self, idx):
        if self.stage == "place":
            self.anchor = idx
        elif self.stage == "aim":
            if idx in self.shots[self.current]:
                self.warning = "Already fired"
                return
            self.target = idx
            self.launched = self.clock()
            self.stage = "flight"
            self.events.append("fire")
            return "fire"

    def _ship(self):
        return next((s for s in self.fleets[1-self.current] if self.target in s), None)

    def tick(self, mono):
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
        if elapsed >= FLIGHT + AFTERMATH:
            if self.scores[self.current] == 2:
                self.stage = "over"
                self.over = True
                self.events.append("win")
            else:
                self.current = 1-self.current
                self.stage = "pass"

    def pad_color(self, idx, mono):
        p = self.current
        if self.stage in ("privacy", "pass"):
            return SEA
        if self.stage == "place":
            if idx in self.preview():
                if self.overlaps():
                    return SUNK
                pulse = 0.7 + 0.28 * math.sin(7 * mono)
                return tuple(int(v*pulse) for v in FLEET[p])
            return FLEET[p] if any(idx in s for s in self.fleets[p]) else SEA
        if self.stage == "flight" and idx == self.target:
            return (180, 190, 210)
        return {"miss": MISS, "hit": HIT, "sunk": SUNK}.get(self.shots[p].get(idx), SEA)

    def cue(self, mono):
        p = self.current
        if self.stage == "privacy":
            return Cue(f"P{2-p} look away!", f"P{1+p} press READY", "Private setup", 0, "doze")
        if self.stage == "place":
            color = ("Green", "Pink")[p]
            if self.overlaps():
                return Cue("Ships overlap", "Move or rotate", "", 0, "bonk")
            if self.anchor is None:
                return Cue("Tap a blue pad", f"{color} fleet", "", 0, "look")
            return Cue("Tap to move", "LOCK hides fleet" if self.fleets[p] else "PLACE to confirm",
                       "", 0)
        if self.stage == "pass":
            return Cue(f"Pass to P{p+1}", "Press NEXT", "", 0, "wink")
        if self.warning:
            return Cue(self.warning, "Tap a blue pad", "", 0, "bonk")
        return Cue("Tap blue to fire", "Orange = hit", "", 0, "look")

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
            seascape.draw(c, half, elapsed, FLIGHT, self._ship() is not None,
                          self.result if self.stage == "impact" else None, small)
            return True
        if half == 0 or self.over:
            return False
        for x, label in zip((0, 192), self.controls()):
            if label:
                ui.badge(c, x+2, 0, 60, label, small)
        p = self.current
        if self.stage in ("privacy", "pass"):
            message = "Hide your fleet"
            if self.stage == "pass":
                message = {None: "Both can look now", "hit": "Direct hit!",
                           "miss": "Miss", "sunk": "Ship sunk!"}[self.result]
            ui.label(c, 0, 16, 256, message, big, "center")
            ui.label(c, 0, 38, 256, "Two ships, two pads each" if self.stage == "privacy"
                     else f"Sunk   P1 {self.scores[0]}    P2 {self.scores[1]}", small, "center")
            seascape.waves(c, 0, 57, self.clock())
        elif self.stage == "place":
            ui.label(c, 64, 2, 128, f"Ship {len(self.fleets[p])+1} of 2", small, "center")
            ui.label(c, 0, 18, 256, "Vertical" if self.vertical else "Horizontal", big, "center")
            ui.label(c, 0, 42, 256, "Knob 1   Left = across", small, "center")
            ui.label(c, 0, 54, 256, "Right = down", small, "center")
        else:
            scanned = self.scans[p]
            zone = self.zone if scanned is None else scanned
            ui.label(c, 68, 2, 186, f"Ships sunk  {self.scores[p]}/2", small, "right")
            for i in range(16):
                x, y = 6 + 12*(i%4), 16 + 12*(i//4)
                c.frame_rect(x, y, 10, 10)
                if sector(i) == zone:
                    c.fill_rect(x+2, y+2, 6, 6)
            if scanned is None:
                label = "Knob 5 aims sonar"
                detail = "PING once per game"
            else:
                intact = set().union(*self.fleets[1-p]).difference(self.shots[p])
                count = sum(sector(i) == zone for i in intact)
                label = "Sonar"
                detail = f"Unhit sections  {count}"
            ui.label(c, 57, 17, 198, label, small, "center")
            ui.label(c, 57, 29, 198, SECTORS[zone], big, "center")
            ui.label(c, 57, 50, 198, detail, small, "center")
        return True
