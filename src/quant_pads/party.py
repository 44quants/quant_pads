# Copyright (C) 2026 Krzysztof Suchcicki
# SPDX-License-Identifier: AGPL-3.0-or-later

"""SWING: the agents throw a party on both LCDs.

They walk in, put a hand to an ear and show the raw onsets on their visors
until the beat is found. The tempo pops up, and everyone starts to dance,
each with their own step on the shared clock. Nobody dances in pairs, but
they look at each other, answer glances and greet whoever walks in.
Everything here exists only while the party lasts.
"""

import math
import random

from . import clock, console, groove, lcd, moves, personas, robot, spectrum, stage

# Onset windows, display polling and the panel all lag. The dancers read
# the beat this far ahead, so the nod and the kick meet.
LEAD = 0.055
CURTAIN = 0.55                  # the info and tape screens sink out of view
EXIT = 2.6                      # nobody stays longer than this after the lights
SLOTS = (44, 128, 212, 324, 408, 492)
DOORWAY = 112                   # keep this clear before the next one enters
SPREAD = ((), (128,), (76, 180), (44, 128, 212))    # places on one screen
EVERY = 25, 38                  # seconds between changes on the floor
BREAK = 10, 30                  # seconds somebody stays away
CAST = 6                        # a full house, everybody in front
GAGS = {"coffee": 12, "duck": 8, "cube": 14, "glitch": 8, "buffer": 8,
        "console": 12, "five": 8}   # how long they last, in beats
HOP = 2                         # beats the die flies between two hands
OFF = 70                        # pixels past the edge where nobody is visible

_BITS = {"0": ("###", "#.#", "#.#", "#.#", "###"), "1": (".#.", "##.", ".#.", ".#.", "###")}

# Which clock makes each headgear step on the beat. See personas.py.
_GEAR = {"claude": 1/6, "codex": 1/4, "opencode": 1/5, "gemini": 1/5, "devin": 1/3,
         "cursor-agent": 1/2, "amp": 1/3, "goose": 1/5, "ollama": 1.25,
         "chatgpt": 1/4, "perplexity": math.pi/3, "copilot": 1/2, "grok": math.pi/8}


def _line(c, x, y, u, v, size=2):
    n = max(1, round(max(abs(u - x), abs(v - y))))
    for i in range(n + 1):
        c.fill_rect(round(x + (u-x)*i/n), round(y + (v-y)*i/n), size, size)


# -- sprites -----------------------------------------------------------------

def _helmet(name, frame):
    t = frame / 4 * _GEAR.get(name, 0.25)
    return lambda c, x, y: robot.helmet(c, x, y, t + 0.001, True, name)


def _band(c, x, y):
    # Behind the helmet, so the headgear stays in view.
    for i, half in enumerate((20, 25, 28, 31)):
        c.fill_rect(x - half, y - 2 + i, 2*half + 1, 1)
    for side in (-1, 1):
        c.fill_rect(x + side*32 - 1, y + 1, 3, 9)


def _cups(c, x, y):
    for side in (-1, 1):
        robot._rounded(c, x + side*34 - 5, y + 8, 11, 19)
        c.fill_rect(x + side*34 - 1, y + 13, 3, 9, False)


def _torso(blink):
    def draw(c, x, y):
        c.fill_rect(x - 5, y, 11, 4)
        for i, half in enumerate((15, 19, 21, 22, 23, 23)):
            c.fill_rect(x - half, y + 3 + i, 2*half + 1, 1)
        c.fill_rect(x - 23, y + 9, 47, 10)
        c.fill_rect(x - 20, y + 6, 41, 13, False)
        c.fill_rect(x - 3, y + 8, 7, 4)
        if not blink:
            c.fill_rect(x - 2, y + 9, 5, 2, False)
    return draw


def _eyes(kind, gx, gy):
    def draw(c, x, y):
        for side in (-1, 1):
            ex = x + side*12
            if kind == "smile" or (kind == "wink" and side == 1):
                robot.smiling_eye(c, ex, y)
            elif kind == "closed":
                for i in range(-6, 7):          # lashes down, lost in the music
                    c.fill_rect(ex + i, y + 2 - abs(i)*2//4, 1, 2)
            elif kind == "flat":
                c.fill_rect(ex - 7, y - 2, 15, 5)
                c.fill_rect(ex + gx - 2, y - 1, 5, 3, False)
            elif kind == "big":                     # wow
                robot._rounded(c, ex - 9, y - 8, 19, 17)
                c.fill_rect(ex + gx - 4, y + gy - 4, 9, 9, False)
                c.fill_rect(ex + gx - 3, y + gy - 3, 4, 4)
                c.fill_rect(ex + gx + 2, y + gy + 2, 2, 2)
            elif kind == "glasses":
                robot._rounded(c, ex - 10, y - 8, 21, 17)
                robot._rounded(c, ex - 8, y - 6, 17, 13, False)
                c.fill_rect(ex + gx*3//4 - 3, y + gy - 3, 7, 7)
                c.fill_rect(ex + gx*3//4 - 2, y + gy - 2, 2, 2, False)
            elif kind.startswith("bits"):           # thinks in binary
                on = int(kind[4:]) >> (side < 0) & 1
                robot._rounded(c, ex - 6, y - 7, 13, 15)
                c.fill_rect(ex - 3, y - 4, 7, 9, False)
                if on:
                    c.fill_rect(ex - 6, y - 7, 13, 15, False)
                    c.fill_rect(ex - 1, y - 7, 4, 13)
                    c.fill_rect(ex - 4, y - 5, 3, 3)
                    c.fill_rect(ex - 4, y + 5, 10, 3)
            elif kind.startswith("prompt"):         # >_
                if side < 0:
                    for i in range(-6, 7):
                        c.fill_rect(ex + 3 - abs(i), y + i, 4, 1)
                elif kind[6:] == "1":
                    c.fill_rect(ex - 7, y + 4, 13, 3)
            elif kind == "dots":
                robot._rounded(c, ex - 4, y - 3, 9, 8)
            elif kind == "equal":                   # = =, thinking
                c.fill_rect(ex - 6, y - 4, 13, 3)
                c.fill_rect(ex - 6, y + 2, 13, 3)
            elif kind == "star":
                for i in range(-7, 8):
                    half = (7, 4, 3, 2, 1, 1, 0, 0)[abs(i)]
                    c.fill_rect(ex - half, y + i, 2*half + 1, 1)
            elif kind == "scan":                    # one slot, one light
                if side == 1:
                    c.frame_rect(x - 21, y - 5, 43, 11)
                    c.fill_rect(x + gx - 5, y - 3, 11, 7)
            else:
                robot._rounded(c, ex - 7, y - 6, 15, 13)
                c.fill_rect(ex + gx - 3, y + gy - 3, 7, 7, False)
                c.fill_rect(ex + gx - 2, y + gy - 2, 2, 2)
                if kind == "brow" and side == 1:    # fascinating
                    for i in range(-7, 8):
                        c.fill_rect(ex + i, y - 10 - (i > -3) + (i > 4), 1, 2)
        if kind == "shades":
            c.fill_rect(x - 25, y - 8, 51, 17, False)
            robot.sunglasses(c, x, y - 7)
    return draw


def _mouth(kind):
    def draw(c, x, y):
        fill = c.fill_rect
        if kind.startswith("sing"):
            h = int(kind[4:])
            fill(x - 3, y - 1, 7, 2 + h)
            if h:
                fill(x - 1, y, 3, h, False)
        elif kind == "o":
            fill(x - 2, y - 1, 5, 6)
            fill(x - 1, y, 3, 4, False)
        elif kind == "flat":
            fill(x - 5, y + 2, 11, 2)
        elif kind == "grille":
            for i in range(5):
                fill(x - 6 + 3*i, y, 1, 5)
        elif kind == "wave":
            for i, high in enumerate((0, 1, 0, 1, 0)):  # a square wave
                fill(x - 10 + 4*i, y + 3 - 3*high, 5, 2)
                if i:
                    fill(x - 10 + 4*i, y, 1, 5)
        elif kind == "shout":
            robot._rounded(c, x - 6, y - 1, 13, 7)
            fill(x - 4, y + 1, 9, 2, False)
        elif kind == "whistle":
            fill(x + 1, y, 5, 5)
            fill(x + 3, y + 2, 1, 1, False)
        elif kind == "smirk":
            fill(x - 4, y + 2, 9, 2)
            fill(x + 4, y, 3, 3)
        else:
            fill(x - 4, y + 2, 9, 2)
            for side in (-1, 1):
                fill(x + 5*side - 1, y, 3, 3)
            if kind == "grin":
                fill(x - 3, y, 7, 6)
        for side in (-1, 1):
            for i in (-2, 1):
                fill(x + side*20 + i, y + 1, 2, 3)
    return draw


def _hand(shape, frame):
    def draw(c, x, y):
        fill = c.fill_rect
        if shape == "mitt":                     # the pair from the keyboard
            fill(x - 7, y + 2, 15, 5)
            for i in (-5, 0, 5):
                fill(x + i - 1, y, 3, 8)
                fill(x + i - 2, y + 5, 1, 3, False)
            return
        if shape == "palm":                     # flat, pushing the ceiling
            fill(x - 9, y, 19, 3)
            fill(x - 6, y + 3, 13, 4)
            return
        if shape == "vulcan":
            fill(x - 7, y + 2, 15, 7)
            for i, up in ((-9, 7), (-5, 8), (3, 8), (7, 7)):
                for k in range(up):             # two pairs, spread apart
                    fill(x + i + (k // 4) * (-1 if i < 0 else 1), y + 2 - k, 3, 1)
            return
        fingers = int(shape[1]) if shape[0] == "f" else 0
        fill(x - 7, y + 2, 15, 6)
        fill(x - 6, y + 1, 13, 8)
        for i in range(3):
            fx = x - 6 + 5*i
            if fingers >> (2 - i) & 1:
                fill(fx, y - 5, 3, 8)
            else:
                fill(fx + 3, y + 1, 1, 4, False)
        if shape == "baton":
            _line(c, x, y, x + 9, y - 12, 2)
        elif shape == "stick":
            _line(c, x, y + 3, x + (-13 if frame else 13), y + 1, 2)
        elif shape == "iron":                   # the hot end points inward
            way = 1 if frame == 0 else -1
            _line(c, x + 4*way, y + 5, x + 12*way, y + 10, 3)
            _line(c, x + 12*way, y + 10, x + 17*way, y + 14, 1)
        elif shape == "glow":
            angle = frame * math.pi / 8
            u, v = 15*math.cos(angle), 15*math.sin(angle)
            _line(c, x - u, y + 4 - v, x + u, y + 4 + v, 3)
        elif shape == "lamp":                   # everyone, cursors in the air
            c.frame_rect(x - 6, y - 13, 13, 15)
            fill(x - 5, y - 12, 11, 13, False)
            if frame:
                fill(x - 3, y - 10, 7, 9)
    return draw


def _keys(c, x, y):
    c.fill_rect(x - 34, y, 69, 9)
    c.fill_rect(x - 36, y + 3, 73, 5)
    for i in range(11):
        c.fill_rect(x - 31 + i*6, y + 2, 3, 2, False)
        if i < 3 or i > 7:
            c.fill_rect(x - 31 + i*6, y + 5, 3, 2, False)
    c.fill_rect(x - 13, y + 5, 27, 2, False)


def _bubble(text, font):
    w = len(text) * (font.width + 1) + 5

    def draw(c, x, y):
        c.fill_rect(x - w//2, y, w, font.height + 3)
        c.fill_rect(x - 2, y + font.height + 3, 5, 1)
        c.fill_rect(x - 1, y + font.height + 4, 3, 1)
        c.text(x - w//2 + 3, y + 2, text, font, on=False)
    return draw


def _scope(c, x, y):
    robot._rounded(c, x - 27, y, 55, 20)
    c.fill_rect(x - 25, y + 2, 41, 15, False)
    for i in (0, 6):                            # two knobs
        c.fill_rect(x + 19, y + 4 + i, 5, 4, False)


def _rack(c, x, y):
    """A few modules with jacks. The cable is drawn live."""
    c.fill_rect(x - 32, y, 65, 14)
    c.fill_rect(x - 31, y + 1, 63, 12, False)
    for jack in moves.JACKS:
        c.fill_rect(x + jack - 2, y + 3, 5, 5)
        c.fill_rect(x + jack, y + 5, 1, 1, False)
    for i in (-18, -6, 6, 18):
        c.fill_rect(x + i, y + 1, 1, 12)


def _board(c, x, y):
    c.fill_rect(x - 22, y, 45, 9)
    c.fill_rect(x - 21, y + 1, 43, 8, False)
    c.fill_rect(x - 16, y + 2, 11, 6)           # a chip with its legs
    for i in range(4):
        c.fill_rect(x - 15 + 3*i, y + 1, 1, 8)
    c.fill_rect(x - 2, y + 4, 22, 1)
    c.fill_rect(x + 5, y + 3, 3, 3)
    c.fill_rect(x + 14, y + 3, 3, 3)


def _cube(turn):
    """Nine tiles of the magic cube. They all match when turn is 9."""
    def draw(c, x, y):
        c.fill_rect(x - 10, y - 10, 21, 21)
        c.fill_rect(x - 9, y - 9, 19, 19, False)
        for k in range(9):
            left, top = x - 8 + k % 3 * 6, y - 8 + k // 3 * 6
            c.fill_rect(left, top, 5, 5)
            if turn < 9 and (k * 5 + turn * 7 + k * turn) % 9 >= 2 + turn // 2:
                c.fill_rect(left + 1, top + 1, 3, 3, False)
    return draw


def _console(ball):
    """A gray brick from 1989, playing Pong."""
    def draw(c, x, y):
        robot._rounded(c, x - 19, y - 8, 39, 25)
        c.fill_rect(x - 9, y - 6, 19, 15, False)
        c.fill_rect(x - 8, y - 4 + ball, 1, 5)
        c.fill_rect(x + 8, y + 3 - ball, 1, 5)
        c.fill_rect(x - 5 + ball*2, y - 3 + ball*2, 2, 2)
        c.fill_rect(x - 16, y + 1, 5, 1, False)
        c.fill_rect(x - 14, y - 1, 1, 5, False)
        c.fill_rect(x + 13, y, 2, 2, False)
        c.fill_rect(x + 15, y + 3, 2, 2, False)
    return draw


def _mug(steam):
    def draw(c, x, y):
        robot._rounded(c, x - 10, y - 12, 19, 17)
        c.fill_rect(x + 8, y - 9, 7, 10)
        c.fill_rect(x + 9, y - 6, 3, 4, False)
        for i in range(3):                      # </> on the side
            c.fill_rect(x - 5 - i + 1, y - 6 + i, 2, 1, False)
            c.fill_rect(x - 5 - i + 1, y - 2 - i, 2, 1, False)
            c.fill_rect(x + 2 + i, y - 6 + i, 2, 1, False)
            c.fill_rect(x + 2 + i, y - 2 - i, 2, 1, False)
        for i in (-5, 0, 5):
            for k in range(4):
                c.fill_rect(x + i + (k + steam) % 2 * 2 - 1, y - 14 - k*2, 2, 2)
    return draw


_DUCK = ("......####....", ".....######...", ".....##.####..", ".....########.",
         "......####....", "##...######...", "############..", "#############.",
         ".############.", "..##########..", "...########...")


def _duck(c, x, y):
    for dy, row in enumerate(_DUCK):            # rubber, for debugging
        for dx, dot in enumerate(row):
            if dot == "#":
                c.fill_rect(x - 14 + 2*dx, y - 20 + 2*dy, 2, 2)


def _record(c, x, y):
    for dy in range(-9, 10):
        half = math.isqrt(90 - dy*dy)
        c.fill_rect(x - half, y + dy, 2*half + 1, 1)
        if abs(dy) in (5, 6):
            c.fill_rect(x - half + 4, y + dy, 2*half - 7, 1, False)
    c.fill_rect(x - 3, y - 2, 7, 5, False)
    c.fill_rect(x, y, 1, 1)


def _die(flip):
    """A d20. Rolls over with every beat."""
    def draw(c, x, y):
        rim = [(round(x + 10*math.sin(k*math.pi/3)), round(y - 10*math.cos(k*math.pi/3)))
               for k in range(6)]
        way = -1 if flip else 1
        face = [(x, y - 6*way), (x + 5, y + 3*way), (x - 5, y + 3*way)]
        for shape in (rim, face):
            for a, b in zip(shape, [*shape[1:], shape[0]]):
                _line(c, *a, *b, 1)
        for corner, near in zip(face, ((0,), (2,), (4,)) if way > 0 else ((3,), (1,), (5,))):
            for k in near:
                _line(c, *corner, *rim[k], 1)
    return draw


def _digit(bit):
    return lambda c, x, y: console.stamp(c, x, y, _BITS[bit])


def _star(c, x, y):
    console.stamp(c, x - 3, y - 3, robot.STAR)


# -- cast --------------------------------------------------------------------

class Dancer:
    def __init__(self, rng, name, x, place, now):
        self.name = name
        self.x = float(x)
        self.place = place          # where to stand, in stage pixels
        self.state = "walk"         # walk, listen, dance
        self.since = now
        self.arrived = False
        self.leaving = False
        self.found = None           # when this one got the beat
        self.patience = rng.uniform(1.4, 3.0)
        self.phones = rng.random() < 0.5 and name != "aider"
        self.shades = rng.random() < 0.15
        self.flair = rng.uniform(0.85, 1.15)
        self.lag = rng.uniform(0.0, 0.05)   # beats. No two servos are alike
        self.body = [0.0, 0.0, 0.0]         # dip, neck and shift as drawn
        self.buddy = None           # the other half of a high five
        self.offset = rng.choice((0, 2, 4, 6))
        self.step = self.last = None
        self.feel = self.last_feel = "down"     # where in the beat, see moves.FEELS
        self.mirror = self.last_mirror = False
        self.mood = moves.MOODS[moves.CHARACTER[name][2][0]]
        self.glee = moves.MOODS[moves.CHARACTER[name][3]]
        self.mood_until = 0.0
        self.face = ("", "")        # as drawn last
        self.quip = ("", 0.0, 0.0)  # what to say, from beat, to beat
        self.changed = -9.0         # beat of the last change of step
        self.until = 0.0
        self.turn = self.gaze = self.gaze_y = 0.0
        self.eyes_on = None         # another dancer, or None for the listener
        self.glance_until = 0.0
        self.reply = None           # (beat, dancer) who looked at us
        self.greet_until = 0.0
        self.grin_until = 0.0
        self.visor = ""
        self.visor_until = 0.0
        self.gag = ""
        self.gag_from = 0.0
        self.warm = 0.0             # grows from first nod to full dance
        self.blink = rng.uniform(0, 4)

    def walk_to(self, place, now):
        self.place, self.state, self.since = place, "walk", now


class Party:
    def __init__(self, font, now, rng=None):
        self.font = font
        self.rng = rng or random.Random()
        self.groove = groove.Groove(spectrum.STEP)
        self.sprites = stage.Sprites()
        self.stage = stage.Stage()
        self.began = now
        self.wanted = True          # the SWING button, set by the HID thread
        self.leaving_at = None
        self.done = False
        self._at = now
        self._drawn = None
        self._dt = 0.0
        self.pos = 0.0              # the beat everyone is on, never runs back
        self.pace = 1.0             # seconds per beat of that clock
        self.vigor = 0.0            # how much the music moves them right now
        self.dancers = []
        self.bench = list(personas.PERSONAS)
        self.rng.shuffle(self.bench)
        self.dj = None
        self.booth = 0.0            # 0 under the floor, 1 in place
        self.spin = 0.0
        self._drops = 0
        self.ball = None            # (first beat, who hits it, direction)
        self.slam_at = -9.0         # when the music last came crashing back
        self.lively_at = -9.0       # when sound returned after silence
        self._next_gag = 32.0
        self.party_until = 0.0      # everyone jumps until this beat
        self.wave_from = None
        self.confetti = []
        self.wall = [0.0] * ((stage.WIDTH + 2*OFF) // 8 + 2)   # the DJ may be outside
        self._wall_at = 0.0
        self.levels = [0.0] * 4
        self._next_scene = 8.0
        self._dj_since = 0.0
        self._last_dj = None
        self.booth_at = 408.0       # the booth has wheels and follows the DJ
        self.row = []               # who stays, from left to right
        self.filling = True         # until everybody has been here once
        self.away = []              # (when to return, name) of those on a break
        self._next_change = 0.0
        self._last_out = ("", 0)    # who took the last break, and by which door
        self._quiet_since = None
        # The left door serves the places before this one.
        self.split = self.rng.choice((2, 3, 4))
        self._arrivals = [now + d for d in (0.15, 1.0, 4.0, 6.5, 10.0, 14.0)]

    # -- lifecycle ------------------------------------------------------------

    def feed(self, levels, age):
        """Capture thread. Age is how long ago the hop was heard."""
        self.groove.feed(levels, clock.now() - age)

    def _leave(self, now):
        """Lights on. Everyone walks out by the nearest door."""
        self.leaving_at = now
        self._arrivals = []
        for d in self.dancers:
            self._send_off(d, now)

    def _rejoin(self, now):
        """SWING again before the last one is out. Turn around."""
        self.leaving_at = None
        self.began = now - CURTAIN * (1 - self._curtain(now))
        for d in self.dancers:
            d.leaving = False
            d.walk_to(d.place, now)
        self.row = sorted(self.dancers, key=lambda d: d.x)
        if not self.filling:
            self._arrange(now)
        self._arrivals = [now + 2.5*i for i in range(
            1, CAST + 1 - len(self.dancers) - len(self.away))]

    def _send_off(self, d, now):
        d.leaving = True
        d.state, d.since = "walk", now

    # -- one frame ------------------------------------------------------------

    def frame(self, now, levels):
        """Move everybody to time now and paint the stage. Once per frame."""
        if self._drawn == now:
            return
        dt = max(0.0, min(0.1, now - self._at))
        self._at = self._drawn = now
        self._dt = dt
        self.levels = levels
        if self.wanted != (self.leaving_at is None):
            (self._rejoin if self.wanted else self._leave)(now)
        self._keep_time(now, dt)
        self._direct(now)
        for d in self.dancers:
            self._move(d, now, dt)
        gone = [d for d in self.dancers if d.leaving and
                not -OFF < d.x < stage.WIDTH + OFF]
        for d in gone:
            self.dancers.remove(d)
            self.bench.append(d.name)
            if d is self.dj:
                self.dj = None
            if d in self.row:
                self.row.remove(d)
            elif self.leaving_at is None:
                self.away.append((now + self.rng.uniform(*BREAK), d.name))
        if self.leaving_at is not None and (
                not self.dancers and self.booth <= 0 or now - self.leaving_at > EXIT):
            self.done = True
        self._paint(now, dt)

    def _keep_time(self, now, dt):
        g = self.groove
        playing = g.playing(now)
        if g.period and playing:
            self.pace += (g.period - self.pace) * min(1, dt * 6)
            # Slide onto the predicted beat. Jumping there would look broken.
            error = g.beat(now + LEAD) - self.pos
            error = (error + 1) % 2 - 1
            self.pos += dt / self.pace * (1 + max(-0.45, min(0.45, 2.2 * error)))
        else:
            self.pace += (1.05 - self.pace) * min(1, dt)
            self.pos += dt / self.pace
        want = 0.0
        if playing:
            if self._quiet_since is not None and now - self._quiet_since > 1.5:
                self.lively_at = now
            self._quiet_since = None
            want = min(1.0, 0.35 + 0.65*g.drive + 0.25*g.surge) if g.period else 0.3
            if g._gone > 0.7:
                want *= 0.5             # no bass, no reason to go wild
        elif self._quiet_since is None:
            self._quiet_since = now
        self.vigor += (want - self.vigor) * min(1, dt * (4 if want < self.vigor else 2))
        self.spin += dt * (3.5 if playing else 0.0)
        if g.drops != self._drops:
            self._drops = g.drops
            if g.locked:
                self._drop()

    def _drop(self):
        """The bass is back. Everyone slams down, or bursts up after a long wait."""
        self.slam_at = self._at
        if self.groove.break_length < 3:
            return
        self.party_until = 2 * math.ceil(self.pos / 2) + 8
        # Everybody goes off at once, each in their own way.
        steps = self.rng.sample(moves.PEAK, len(moves.PEAK))
        for d, step in zip(self.dancers, steps):
            d.gag, d.buddy = "", None
            if d.state == "dance":
                self._take_up(d, step, "down", self.party_until + 4 * (d.offset % 4 == 2))
        self.ball = None
        self.confetti = [[self.rng.uniform(0, stage.WIDTH), self.rng.uniform(-50, -4),
                          self.rng.uniform(18, 34), self.rng.choice("01")]
                         for _ in range(44)]

    # -- directing ------------------------------------------------------------

    def _way_in(self):
        """(door, place) for the next guest, or None while the doors are busy.

        At first everyone takes the deepest place that is free. Later they
        stop by the door and the others make room. Either way nobody has to
        pass anybody. The next one waits until the doorway is clear.
        """
        taken = [d.place for d in self.row]
        ways = []
        for door, places in ((-OFF + 4, SLOTS[:self.split]),
                             (stage.WIDTH + OFF - 4, SLOTS[:self.split - 1:-1])):
            deepest = None if self.filling else places[0]
            for place in places if self.filling else ():
                if place in taken:
                    break
                deepest = place
            if deepest is not None and all(abs(d.x - door) > DOORWAY or
                                           d.state != "walk" for d in self.dancers):
                ways.append((door, deepest))
        if len(ways) == 2 and not self.filling and self.rng.random() < 0.6:
            # Back by the other door, and the whole row has moved up by one.
            return max(ways, key=lambda way: abs(way[0] - self._last_out[1]))
        return self.rng.choice(ways) if ways else None

    def _arrange(self, now, cross=False):
        """Spread the row evenly. Cross moves somebody to the other screen."""
        n = len(self.row)
        here = sum(d.place < lcd.WIDTH for d in self.row)
        plans = []
        for left in range(max(0, n - 3), min(3, n) + 1):
            if abs(2*left - n) > 1 or cross and left == here:
                continue
            places = [*SPREAD[left], *(x + lcd.WIDTH + stage.GAP for x in SPREAD[n - left])]
            plans.append((sum(abs(d.x - x) for d, x in zip(self.row, places)), places))
        if not plans:
            return False
        for d, place in zip(self.row, min(plans)[1]):
            if d.place != place:
                d.walk_to(place, now)
        return True

    def _change_places(self, now):
        """Somebody takes a break, or the others use the space they left."""
        busy = self.ball or any(d.gag or d.state != "dance" for d in self.dancers)
        if busy:
            return False
        ends = [d for d in (self.row[0], self.row[-1]) if d is not self.dj]
        if len(self.row) == CAST or len(self.row) == CAST - 1 and self.rng.random() < 0.4:
            # Not the same one again, if somebody else can go.
            d = self.rng.choice([d for d in ends if d.name != self._last_out[0]] or ends)
            self._last_out = d.name, d.x
            self.row.remove(d)
            self._send_off(d, now)
            return self._arrange(now)
        return self._arrange(now, cross=True)

    def _invite(self, now, name=None):
        way = self._way_in()
        away = [n for _, n in self.away]
        strangers = [n for n in self.bench if n not in away]
        if not way or not (name or strangers):
            return None
        x, place = way
        name = name or strangers[0]
        self.bench.remove(name)
        d = Dancer(self.rng, name, x, place, now)
        d.shades = d.shades and not any(o.shades for o in self.dancers)
        self.dancers.append(d)
        self.row.append(d)
        self.row.sort(key=lambda o: o.x)
        if not self.filling:
            self._arrange(now)
        elif len(self.row) == CAST:
            self.filling = False
            self._next_change = now + self.rng.uniform(*EVERY)
        # Somebody notices who comes through the door.
        near = [o for o in self.dancers if o is not d and o.state != "walk"]
        if near:
            host = min(near, key=lambda o: abs(o.x - place))
            host.greet_until = now + 2.6
            host.eyes_on, host.glance_until = d, now + 3.2
        return d

    def _direct(self, now):
        g = self.groove
        if self.leaving_at is not None:
            return
        if self._arrivals and now >= self._arrivals[0] and self._invite(now):
            self._arrivals.pop(0)
        if self.dj is None and self.booth == 0 and now - self.began > 3:
            self._new_dj()
        music = g.period and g.playing(now)
        tense = music and (g.breakdown or self.pos < self.party_until)
        if self.away and now >= min(self.away)[0] and not tense and len(self.dancers) < CAST:
            back = min(self.away)
            # Mostly the same one returns. Sometimes a friend comes instead.
            friend = self.rng.random() < 0.3
            if self._invite(now, None if friend else back[1]):
                self.away.remove(back)
                self._next_change = max(self._next_change, now + 14)    # settle first
        elif music and not tense and not self.filling and now >= self._next_change:
            moved = self._change_places(now)
            self._next_change = now + (self.rng.uniform(*EVERY) if moved else 3)
        if not (g.period and g.playing(now)) or self.pos < max(
                self._next_scene, self.party_until):
            return
        calm = g.drive < 0.42
        self._next_scene = 4 * math.floor(self.pos / 4) + self.rng.choice((12, 16, 20))
        dancing = [d for d in self.dancers if d.state == "dance" and d is not self.dj]
        if not dancing:
            return
        if self.pos - self._dj_since > 200 and not tense and self.dj:
            self._last_dj, self.dj = self.dj, None  # the booth sinks, somebody else is next
            return
        if self.pos >= self._next_gag and not g.breakdown:
            self._next_gag = self.pos + self.rng.uniform(36, 60)
            self._start_gag(dancing, now)
            return
        scene = self.rng.choices(
            ("visor", "wave", "trick", "talk", "dance"),
            (2, 0 if calm else 2, 1, 4, 2))[0]
        d = self.rng.choice(dancing)
        if scene == "dance":
            return                  # nothing beats just dancing
        if scene == "visor":
            d.visor = self.rng.choice(("levels", "scope", "bits"))
            d.visor_until = self.pos + 8
        elif scene == "wave":
            self.wave_from = 2 * math.ceil(self.pos / 2)
        elif scene == "talk":
            self._talk(d, dancing)
        elif scene == "trick":
            d.shades = not d.shades and not any(o.shades for o in self.dancers)
            d.grin_until = now + 2

    def _new_dj(self):
        """The booth rises in front of somebody else."""
        able = [d for d in self.row if d.state != "walk" and not d.gag and
                d is not self._last_dj]
        if len(able) < 2:
            return
        self.dj = self.rng.choice(able)
        self.dj.phones = self.dj.name != "aider"
        self.booth_at, self._dj_since = self.dj.x, self.pos

    def _talk(self, d, dancing):
        """Somebody says something clever. Sometimes a neighbor answers."""
        start = 2 * math.ceil(self.pos / 2)
        near = [o for o in dancing if 0 < abs(o.x - d.x) < 120]
        if near and self.rng.random() < 0.5:
            o = self.rng.choice(near)
            say, answer = self.rng.choice(moves.TALKS)
            d.quip, o.quip = (say, start, start + 3), (answer, start + 2, start + 6)
            d.eyes_on, d.glance_until = o, self._at + 5 * self.pace
            o.eyes_on, o.glance_until = d, self._at + 7 * self.pace
        else:
            d.quip = (self.rng.choice(moves.QUIPS), start, start + 4)

    def _start_gag(self, dancing, now, gag=None):
        gag = gag or self.rng.choice([*GAGS, "die"])
        start = 2 * math.ceil(self.pos / 2)
        if gag == "die":
            order = sorted((d for d in self.dancers if d.state == "dance"),
                           key=lambda d: d.x)
            way = self.rng.choice((1, -1))
            self.ball = (start + 2, order[::way], way)
            last = start + 2 + HOP * (len(order) - 1)
            self.ball[1][-1].quip = ("20!", last, last + 4)
            return
        cast = [self.rng.choice(dancing)]
        if gag == "five":
            pairs = [(a, b) for a in dancing for b in dancing if 0 < b.x - a.x < 110]
            if pairs:
                cast = list(self.rng.choice(pairs))
                cast[0].buddy, cast[1].buddy = cast[1], cast[0]
            else:
                gag = "cube"
        for d in cast:
            d.gag, d.gag_from, d.visor = gag, start, ""
        if gag == "five":
            return
        # The neighbors can't help but look.
        d = cast[0]
        for o in sorted((o for o in self.dancers if o is not d),
                        key=lambda o: abs(o.x - d.x))[:2]:
            o.eyes_on, o.glance_until = d, now + 3.0
            if gag in ("cube", "console"):      # this may take a while
                o.glance_until = now + 12 * self.pace
                o.reply = None

    # -- one dancer -----------------------------------------------------------

    def _move(self, d, now, dt):
        g = self.groove
        if d.state == "walk":
            self._walk(d, now, dt)
        elif d.state == "listen":
            ready = now - d.since > d.patience
            if g.locked and ready and g.playing(now):
                d.found = now
                d.visor, d.visor_until = "tempo", self.pos + 4
                d.state, d.since = "dance", now
                d.changed, d.last = self.pos, None
                taken = {o.step for o in self.dancers if o is not d}
                self._take_up(d, moves.pick(self.rng, d.name, 0.0, taken), "down",
                              4*math.floor(self.pos/4) + 8 + d.offset)
                d.last = None
            elif now - d.since > 6 and g.playing(now) and not g.period:
                # No beat in here. Float along with it instead.
                d.state, d.since = "dance", now
                d.step, d.until, d.changed = "float", self.pos + 8, self.pos
        elif not g.playing(now) and now - (self._quiet_since or now) > 0.4:
            d.state, d.since, d.found = "listen", now, None
            d.visor = ""
        d.warm = max(0.0, min(1.0, d.warm + (dt/6 if d.state != "listen" else -dt)))
        if d.state == "dance" and self.pos >= d.until:
            taken = {o.step for o in self.dancers if o is not d}
            feel = "down"
            if d is not self.dj and g.period:
                feel = moves.feel(self.rng, d.name, [
                    o.feel for o in self.dancers if o is not d and o is not self.dj])
            if feel != "down":
                taken |= moves.ON_SNARE
            drive = g.drive * (0.6 + 0.4*d.warm) if g.period else 0.0
            self._take_up(d, moves.pick(self.rng, d.name, drive, taken), feel,
                          4*math.floor(self.pos/4) + self.rng.choice((8, 8, 16)))
        if self.pos >= d.mood_until:
            self._change_mood(d)
        if d.visor and self.pos >= d.visor_until:
            d.visor = ""
            d.grin_until = now + 1.2
        if d.gag and (self.pos >= d.gag_from + GAGS[d.gag] or d.state != "dance"):
            d.gag, d.buddy = "", None
            d.grin_until = now + 1.5
        self._attend(d, now, dt)

    def _take_up(self, d, step, feel, until):
        d.last, d.last_feel, d.last_mirror = d.step, d.feel, d.mirror
        d.step, d.feel, d.until, d.changed = step, feel, until, self.pos
        # A baton in the left hand would poke the conductor's eye.
        d.mirror = step != "conduct" and self.rng.random() < 0.5

    def _change_mood(self, d):
        """One of their own faces, but never one that somebody else makes."""
        others = [o.mood for o in self.dancers if o is not d]
        eyes = [o[0] for o in others]
        mine = [moves.MOODS[m] for m in moves.CHARACTER[d.name][2]]
        fresh = [m for m in mine if m not in others and m != d.mood]
        rare = [m for m in fresh if m[0] not in eyes]
        d.mood = self.rng.choice(rare or fresh or [
            m for m in moves.MOODS.values() if m not in others])
        d.mood_until = self.pos + self.rng.uniform(6, 14)

    def _dance(self, d, b, a, step, feel, mirrored):
        """A step the way this one does it."""
        t = moves.FEELS[feel](b)
        pose = moves.quirk(moves.MOVES[step](t, a), d.name, t)
        if mirrored:
            pose = moves.mirror(pose)
        return pose if step in moves.ACTED else pose._replace(eyes="", mouth="")

    def _walk(self, d, now, dt):
        goal = d.place
        if d.leaving:
            goal = -OFF - 6 if d.x < stage.WIDTH/2 else stage.WIDTH + OFF + 6
        way = goal - d.x
        speed = 60 if self.leaving_at is None else 215
        if self.leaving_at is None and not d.arrived and not d.leaving:
            speed = 85
        # Each stride pushes off on the beat.
        speed *= 1 + 0.35 * math.cos(2 * math.pi * self.pos)
        if not d.leaving:
            speed *= min(1, 0.25 + abs(way) / 30)
        d.x += math.copysign(min(abs(way), speed * dt), way)
        if abs(goal - d.x) < 0.5 and not d.leaving:
            d.x = float(goal)
            first, d.arrived = not d.arrived, True
            if d.found and not first:
                d.state, d.changed, d.last = "dance", self.pos, None
            else:
                d.state = "listen"
            d.since = now

    def _attend(self, d, now, dt):
        """Look at somebody, notice being looked at, or face the listener."""
        if d.reply and self.pos >= d.reply[0]:
            d.eyes_on, d.glance_until = d.reply[1], now + 1.4
            d.grin_until = now + 1.4
            d.reply = None
        if d.eyes_on is not None and (now > d.glance_until or
                                      d.eyes_on not in self.dancers):
            d.eyes_on = None
        if d.eyes_on is None and self.rng.random() < dt / 3.2 and len(self.dancers) > 1:
            others = [o for o in self.dancers if o is not d]
            walkers = [o for o in others if o.state == "walk"]
            other = (self.rng.choice(walkers) if walkers else
                     self.dj if self.dj in others and self.rng.random() < 0.3 else
                     min(others, key=lambda o: abs(o.x - d.x) * self.rng.uniform(0.6, 1.6)))
            d.eyes_on, d.glance_until = other, now + self.rng.uniform(1.0, 2.4)
            if other.eyes_on is None and self.rng.random() < 0.65:
                other.reply = (math.floor(self.pos) + 2, d)     # a beat to notice
        turn = 0.0
        if d.state == "walk":
            goal = d.place if not d.leaving else (
                -OFF if d.x < stage.WIDTH/2 else stage.WIDTH + OFF)
            turn = math.copysign(0.8, goal - d.x)
        if d.eyes_on is not None:
            turn = max(-1, min(1, (d.eyes_on.x - d.x) / 70))
        if d.gag == "five" and d.buddy:
            turn = math.copysign(0.9, d.buddy.x - d.x)
        elif self.ball and d.state == "dance" and not d.gag:
            turn = max(-1, min(1, (self._ball_at()[0] - d.x) / 90))
        ease = min(1, dt * 7)
        d.turn += (turn - d.turn) * ease
        d.gaze += (turn - d.gaze) * min(1, dt * 20)

    def _pose(self, d, now):
        """Where the dancer's body is on this beat."""
        b, a = self.pos - d.lag, self.vigor * d.flair * (0.35 + 0.65*d.warm)
        n = moves.nod(b)
        g = self.groove
        if d.state == "walk":
            s = math.sin(math.pi * b)
            pose = moves.Pose(1.5 + 1.5 * math.cos(2 * math.pi * b), 2 if d.turn > 0 else -2,
                              ((-25, 48 - 4*s, "mitt"), (25, 48 + 4*s, "mitt")))
        elif d.state == "listen":
            if not g.playing(now):
                return self._await_track(d, now)
            if now - self.lively_at < 1.1:
                hop = abs(math.sin((now - self.lively_at) * math.pi / 0.37))
                return moves.Pose(-7 * hop, 0, ((-42, 12 - 5*hop, "f7"),
                                                   (42, 12 - 5*hop, "f7")),
                                  "smile", "grin", None, "!")
            # Hand to the ear, head tilted. The nod creeps in before the lock.
            side = 1 if d.offset % 4 else -1
            near = 34 + round(math.sin(now * 5 + d.blink) > 0.6)
            cup, rest = (near*side, 27, "f7"), (-21*side, 50, "mitt")
            return moves.Pose(5 * g.confidence * n if g.period else 0, 3*side,
                              (rest, cup) if side > 0 else (cup, rest),
                              "closed" if (now + d.blink) % 3 < 1.6 else "",
                              "flat", (0.4*side, -0.9))
        elif d.gag and b >= d.gag_from:
            return self._gag_pose(d, b, a, now)
        elif d is self.dj:
            pose = self._spin(d, b, a, now)
        elif g.locked and b < self.party_until and now - self.slam_at < 0.8:
            who = self.dancers.index(d)
            left, right = (("f7", "f7"), ("f0", "f0"), ("f5", "f5"),
                           ("palm", "palm"), ("mitt", "f4"), ("f7", "mitt"))[who % 6]
            hands = tuple((side*22, 48, h) if h == "mitt" else (side*41, 7 + who % 3 * 3, h)
                          for side, h in ((-1, left), (1, right)))
            pose = moves.Pose(-6 + who % 3, 0, hands, neck=4 + who % 3 * 2)
        elif g.breakdown and g.locked:
            # The kick is gone. Everybody sinks lower and lower, and waits.
            low = moves.smooth((g._gone - 1.6) / 6)
            tremble = low * math.sin(now * 25)
            who = self.dancers.index(d) % 6
            hands = (
                ((-24, 46, "f0"), (24, 46 + tremble, "f0")),            # on the knees
                ((-41, 44 - 26*low, "f7"), (41, 44 - 26*low + tremble, "f7")),
                ((-10 - 14*(1-low), 48 + tremble, "f0"), (10 + 14*(1-low), 48, "f0")),  # nails
                ((-22, 50, "mitt"), (41, 44 - 32*low + tremble, "f4")),     # wait for it
                ((-34, 44 - 14*low, "f7"), (34, 44 - 14*low, "f7")),    # holding the head
                ((-41, 44 - 32*low + tremble, "f0"), (22, 50, "mitt")))[who]
            look = ((0, -1), (0.9, 0), (-0.8, -0.8), (0, 0.8), (-0.9, 0.2), (0.7, -1))[who]
            pose = moves.Pose(2*n + (13 - who % 3 * 2) * low, 0, hands, "", "", look)
        else:
            pose = self._dance(d, b, a, d.step, d.feel, d.mirror)
            blend = moves.smooth((b - d.changed) / 2)
            if d.last and blend < 1:
                old = self._dance(d, b, a, d.last, d.last_feel, d.last_mirror)
                pose = pose._replace(
                    dip=old.dip + (pose.dip - old.dip)*blend,
                    neck=old.neck + (pose.neck - old.neck)*blend,
                    shift=old.shift + (pose.shift - old.shift)*blend,
                    hands=tuple((o[0] + (n[0]-o[0])*blend, o[1] + (n[1]-o[1])*blend, n[2])
                                for o, n in zip(old.hands, pose.hands)),
                    prop=pose.prop if pose.prop == "keys" else "")
        if self.wave_from is not None and d.state == "dance" and d is not self.dj:
            # A wave rolls across both screens, one place per beat.
            crest = (b - self.wave_from) - d.x / stage.WIDTH * 6
            up = moves.smooth(1.6 - abs(crest - 1))
            if up > 0:
                pose = pose._replace(hands=tuple(
                    (h[0] + (side*41 - h[0])*up, h[1] + (8 - h[1])*up, "f7" if up > 0.3 else h[2])
                    for side, h in zip((-1, 1), pose.hands)), prop="")
        if self.ball and d.state == "dance" and d in self.ball[1]:
            hit = self.ball[0] + HOP * self.ball[1].index(d)
            up = moves.smooth((1.5 - abs(self.pos - hit)) / 1.1)
            if up > 0:
                pose = pose._replace(dip=pose.dip * (1-up) + 8*up, hands=tuple(
                    (h[0] + (side*14 - h[0])*up, h[1] + (17 - h[1])*up, "f7" if up > 0.3 else h[2])
                    for side, h in zip((-1, 1), pose.hands)), mouth="grin", prop="")
        if now < d.greet_until and pose.prop != "keys" and d.eyes_on is not None:
            side = 1 if d.eyes_on.x > d.x else 0
            hands = list(pose.hands)
            hands[side] = ((side*2-1)*41 + 4*math.sin(math.pi*b), 17, "f7")
            pose = pose._replace(hands=tuple(hands), mouth="grin")
        return pose

    def _gag_pose(self, d, b, a, now):
        p = b - d.gag_from
        n = moves.nod(b)
        if d.gag == "coffee":               # Java. Then the garbage collector.
            if p < 6:
                up = moves.smooth(p / 1.5) * (1 - moves.smooth(p - 4.5))
                x, y = 30 - 18*up, 48 - 9*up
                return moves.Pose(4*n, -2*up, ((-22, 50, "mitt"), (x, y, "f0")),
                                  "closed" if up > 0.7 else "", "o" if up > 0.7 else "",
                                  (0.5, 0.8), "mug")
            shake = 1.5 * math.sin(now * 55)
            return moves.Pose(5*n, shake, ((-30 + 3*shake, 44, "f7"),
                                                (30, 46 - shake, "f0")),
                              "big", "flat", (0, 0), "mug")
        if d.gag == "duck":                 # explains the bug, on the beat
            # Held out toward the middle of the screen, never behind the bezel.
            side = 1 if d.x % (lcd.WIDTH + stage.GAP) < lcd.WIDTH / 2 else -1
            hold, rest = (45*side, 36 + 6*n, "f0"), (-22*side, 50, "mitt")
            return moves.Pose(6*n, 2*side, (rest, hold) if side > 0 else (hold, rest),
                              "", "sing2" if int(b) % 2 else "smile", (0.9*side, 0.3), "duck")
        if d.gag == "cube":                 # one turn per beat, then the reveal
            if p < 9:
                turn = 3 * moves.swing(b)
                return moves.Pose(4*n, 0, ((-15, 48 + turn, "f0"), (15, 48 - turn, "f0")),
                                  "", "flat", (0, 1), "cube")
            up = moves.smooth((p - 9) * 2) * (1 - moves.smooth(p - 13))
            side = 1 if d.x % (lcd.WIDTH + stage.GAP) < lcd.WIDTH / 2 else -1
            hold = (side * (15 + 26*up), 48 - 20*up + 4*n, "f0")
            rest = (-22 * side, 50, "mitt")
            return moves.Pose(5*n, 0, (rest, hold) if side > 0 else (hold, rest),
                              "star", "grin", None, "solved")
        if d.gag == "console":
            press = 2 * (int(b * 2) % 2)
            won = p > 9
            return moves.Pose(4*n - 5*won*(1-n), 0, ((-23, 50 + press, "f0"), (23, 52 - press, "f0")),
                              "smile" if won else "", "grin" if won else "flat", (0, 1), "console")
        if d.gag == "five":                 # up, wait for it, on the snare
            side = 1 if d.buddy.x > d.x else -1
            reach = abs(d.buddy.x - d.x) / 2 - 6
            up = moves.smooth(p - 1) * (1 - moves.smooth(p - 6.4))
            meet = moves.smooth((p - 4.3) / 0.7)
            hand = (side * (22 + (reach - 10 - 22)*up + 10*meet*up), 50 - 34*up, "f7")
            rest = (-22*side, 50, "mitt")
            return moves.Pose(4*n*(1-up), 3*side*meet*up,
                              (rest, hand) if side > 0 else (hand, rest), "",
                              "grin" if p > 4 else "smile", None,
                              "five" if 5 <= p < 5.7 and side > 0 else "")
        if d.gag == "glitch":
            jolt = self.rng.choice((-5, 0, 0, 4)) if p < 3 else 0
            return moves.Pose(0 if p < 6 else 5*n, jolt,
                              ((-24 - jolt, 50, "mitt"), (24, 50, "mitt")))
        # Buffering. Stuck mid-step, then catching up at double speed.
        stuck = d.gag_from + 0.5
        then = stuck if p < 5 else stuck + (p - 5) * 2.67
        return moves.MOVES[d.step](then, a)._replace(mouth="", prop="")

    def _await_track(self, d, now):
        """Silence is not the end. The next track could start any moment."""
        quiet = now - (self._quiet_since or now)
        t = quiet + 2.9 * (self.dancers.index(d) if d in self.dancers else 0)
        toward = 1 if self.dj is None or self.dj.x > d.x else -1
        if quiet < 1.6:                     # wait, what?
            return moves.Pose(-2, 0, moves.REST, "", "o",
                              (0.9 * math.sin(now * 5 + d.offset), 0))
        if d is self.dj:
            return self._next_record(quiet)
        phase = t % 11
        if phase < 3.5:                     # rubbing hands
            rub = 3 * math.sin(now * 16)
            return moves.Pose(1 + abs(rub)/3, 2*toward,
                              ((-8 + rub, 45, "f0"), (8 - rub, 45, "f0")),
                              "", "grin", (0.9*toward, 0.3))
        if phase < 6:                       # tiptoes, can you see what's next?
            up = min(1, (phase - 3.5) * 4, (6 - phase) * 4)
            return moves.Pose(-6*up, 4*toward*up, moves.REST, "", "o",
                              (0.9*toward, 0.4))
        if phase < 8.5:                     # drumming fingers
            tick = int(now * 11) % 3
            return moves.Pose(1, 0, ((-22, 50, "mitt"), (22, 48 + tick, "mitt")),
                              "", "flat", (0.3, -1))
        shiver = math.sin(now * 30)         # here it comes
        return moves.Pose(-2 + shiver, shiver/2, ((-30, 36 + shiver, "f0"),
                                                     (30, 36 - shiver, "f0")),
                          "smile", "grin", None, "..." if phase < 10 else "")

    def _next_record(self, quiet):
        """The DJ digs through the crate, holds one up and cues it."""
        p = (quiet - 1.6) % 7.5
        if p < 2:                           # head down in the crate
            dig = 3 * math.sin(quiet * 9)
            return moves.Pose(10 * moves.smooth(p * 3), 6,
                              ((-20 + dig, 50, "mitt"), (16 - dig, 50, "mitt")),
                              "", "flat", (0.4, 1))
        if p < 5:                           # this one?
            up = min(1, (p - 2) * 3)
            return moves.Pose(2, -3, ((-22, 48, "mitt"), (43, 48 - 22*up, "f0")),
                              "", "grin" if p > 3.6 else "o", (0.9, 0.1), "record")
        down = moves.smooth((p - 5) * 2)
        return moves.Pose(3 + 3*down, 4, ((-25, 46, "mitt"), (43 - 16*down, 26 + 18*down, "f0")),
                          "", "smirk", (0.7, 0.9), "record" if p < 5.6 else "")

    def _spin(self, d, b, a, now):
        """Behind the decks. The scratch hand follows the real snare."""
        g = self.groove
        heard = g.hits[2]
        n = moves.nod(b)
        jerk = 6 * math.exp(-(now - heard) / 0.15) * (1 if int(b) % 2 else -1)
        bar = int(b // 8) % 4
        left = (-25 + jerk, 43, "mitt")
        if b < self.party_until and g.locked:
            return moves.Pose(-3 + 9*n, 0, (left, (41, 9 + 5*n, "f0")), "smile", "grin")
        if g.breakdown and g.locked:        # has the filter, and all the power
            rise = moves.smooth((g._gone - 1) / 6)
            return moves.Pose(3*n, 0, (left, (41, 42 - 32*rise, "f4")), "", "smirk",
                              (0.6, -0.4))
        if bar in (0, 2) or a < 0.35:
            right = (35, 25 + 3*n, "f0")                        # cueing
        elif bar == 1:
            right = (8 + 3*moves.swing(b), 43, "f0")            # riding the filter
        else:
            right = (41, 28 - 16*n, "f4" if a < 0.7 else "f0")
        look = (-0.5, 0.9) if bar % 2 == 0 else None
        return moves.Pose((4 + 4*a) * n, 0, (left, right), "", "", look)

    # -- painting -------------------------------------------------------------

    def _curtain(self, now):
        """1 while the info and tape screens are fully up, 0 once they sank."""
        if self.leaving_at is not None:
            return moves.smooth((now - self.leaving_at - 0.25) / CURTAIN)
        return 1 - moves.smooth((now - self.began) / CURTAIN)

    def screen(self, half, now, draw_ui):
        """The finished panel. The normal screen is drawn only while it moves."""
        up = self._curtain(now)
        under = None
        if up > 0:
            c = lcd.Canvas()
            draw_ui(c)
            sink = round((1 - up) * lcd.HEIGHT) * lcd.ROW_BYTES
            under = (bytes(sink) + bytes(c.buf))[:len(c.buf)]
        return self.stage.panel(half, under)

    def _paint(self, now, dt):
        st = self.stage
        st.clear()
        self._paint_wall(now, dt)
        self._paint_confetti(dt)
        # Whoever walks passes behind the others.
        for d in sorted(self.dancers, key=lambda d: (d.state != "walk", bool(d.gag))):
            self._paint_dancer(d, now, hands=d is not self.dj or d.leaving)
        self._paint_words(now)
        here = self.dj is not None and not self.dj.leaving
        if here:
            self.booth_at = self.dj.x
        self.booth = max(0.0, min(1.0, self.booth + (dt if here else -dt) * 2.5))
        if self.booth > 0:
            self._paint_booth(now)
        if here:
            self._paint_hands(self.dj, self._pose(self.dj, now), self.dj.x, now)
        if self.ball:
            x, y = self._ball_at()
            turn = math.floor(self.pos) % 2
            self.stage.put(self.sprites.get(("die", turn), _die(turn), ((-7, -8, 15, 17),)), x, y)
            if self.pos > self.ball[0] + HOP * len(self.ball[1]):
                self.ball = None

    def _paint_words(self, now):
        """Speech bubbles go on top, between two heads."""
        used = []
        for d in self.dancers:
            word, start, end = d.quip
            if d.state != "dance" or not start <= self.pos < end:
                word = self._pose(d, now).prop if d.state == "listen" else ""
                if word not in ("!", "..."):
                    continue
            right = d.x % (lcd.WIDTH + stage.GAP) < 200
            x = d.x + (42 if right else -42)
            if any(abs(x - o) < 50 for o in used):
                continue
            used.append(x)
            self.stage.put(self.sprites.get(("say", word), _bubble(word, self.font)), x, 1)

    def _ball_at(self):
        """It lands in the next pair of hands with every kick."""
        first, order, way = self.ball
        outside = -30 if way > 0 else stage.WIDTH + 30
        stops = [outside, *(d.x for d in order), stage.WIDTH - outside]
        p = max(0.0, (self.pos - first) / HOP + 1)
        k = min(int(p), len(stops) - 2)
        p = min(1.0, p - k)
        return stops[k] + (stops[k+1] - stops[k]) * p, 9 - 52 * p * (1-p)

    def _paint_wall(self, now, dt):
        """An LED wall. The sound rolls out from the booth across both screens."""
        fade = 1 - self._curtain(now)
        self._wall_at += dt
        while self._wall_at > 0.02:
            self._wall_at -= 0.02
            self.wall.insert(0, max(self.levels[0], 0.85 * self.levels[1]))
            self.wall.pop()
        rows = [0] * 8
        for k in range(4, stage.WIDTH, 8):
            level = self.wall[int(abs(k - self.booth_at)) // 8] * fade
            for r in range(min(8, int(level * 7.5))):
                rows[r] |= 1 << stage.TOTAL - stage.MARGIN - 1 - k
        for r, bits in enumerate(rows):
            self.stage.on[60 - 8*r] |= bits

    def _paint_dancer(self, d, now, hands=True):
        st, get = self.stage, self.sprites.get
        g = self.groove
        pose = self._pose(d, now)
        goal = [pose.dip, pose.neck, pose.shift]
        since = now - self.slam_at
        if since < 0.7 and self.pos >= self.party_until:
            goal[0] = 11 * (1 - moves.smooth((since - 0.3) / 0.4))
        # Servos have a top speed. This also hides every change of plan.
        for i, top in enumerate((130, 110, 90)):
            way = goal[i] - d.body[i]
            d.body[i] += max(-top * self._dt, min(top * self._dt, way))
        sink, neck, shift = d.body
        pose = pose._replace(dip=sink, neck=neck, shift=shift)
        # The lamp on the chest shows the bass as it is heard.
        kick = now - max(g.hits[0], g.hits[1]) < 0.12
        x = d.x + pose.shift
        y = 12.5 + sink
        foot = round(47 + max(-2, sink * 0.6) + neck)
        self._paint_neck(d.x, x, round(y) + 34, foot)
        st.put(get(("torso", kick), _torso(kick), ((-20, 3, 41, 20),)),
               d.x, foot)
        if d.name == "amp":         # a level meter for hair, wired to the music
            tall = tuple(round(4 * v) for v in self.levels)
            helmet = get(("amp", tall), self._amp(tall), ((-29, 0, 59, 35),))
        else:
            loop = {"ollama": 8, "copilot": 36, "opencode": 24, "aider": 1,
                    "perplexity": 8}.get(d.name, 16)
            frame = int(self.pos * 2) * 2 % loop
            helmet = get((d.name, frame), _helmet(d.name, frame), ((-29, 0, 59, 35),))
        lift = 14 * (1 - self._phones_on(d, now)) if d.phones else 14
        if lift < 14:
            st.put(get("band", _band), x, y - lift)
        st.put(helmet, x, y)
        if lift < 14:
            st.put(get("cups", _cups), x, y - lift)
        self._paint_face(d, pose, x, y, now)
        if hands:
            if d.gag == "cube" and pose.prop == "cube":
                turn = max(0, min(8, int(self.pos - d.gag_from)))
                st.put(get(("cube", turn), _cube(turn)), x, 51)
            elif pose.prop == "console":
                ball = (0, 1, 2, 1)[int(self.pos * 2) % 4]
                st.put(get(("console", ball), _console(ball)), x, 51)
            elif pose.prop == "solved":
                hx, hy, _ = max(pose.hands, key=lambda hand: abs(hand[0]))
                st.put(get(("cube", 9), _cube(9)), x + hx, hy - 9)
            if pose.prop == "keys":
                st.put(get("keys", _keys, ((-36, 0, 73, 9),)), d.x, 54)
            elif pose.prop in ("scope", "patch", "board", "spark"):
                self._paint_gear(d, pose)
            self._paint_hands(d, pose, x, now, 0.5 * max(0, sink))

    def _paint_gear(self, d, pose):
        st, get, bar = self.stage, self.sprites.get, self.stage.bar
        if pose.prop == "scope":                # the real signal, of course
            st.put(get("scope", _scope, ((-27, 0, 55, 20),)), d.x, 44)
            for i in range(20):
                h = 7 * self.wall[i] * math.sin(i * 1.3 + self.pos * math.pi)
                bar(d.x - 24 + 2*i, 53 - h, 2, 2)
        elif pose.prop == "patch":
            st.put(get("rack", _rack, ((-32, 0, 65, 14),)), d.x, 51)
            hx, hy, _ = min(pose.hands, key=lambda hand: abs(hand[0]))
            start = -24 if hx > -20 else 24
            cable = [(d.x + start + (hx - start)*t/16, 55 + (hy - 50)*t/16 - 14*t*(16-t)/256)
                     for t in range(17)]
            for size, lit in ((4, False), (2, True)):
                for cx, cy in cable:
                    bar(cx - size/2, cy - size/2, size, size, lit)
        else:
            st.put(get("board", _board, ((-22, 0, 45, 9),)), d.x, 56)

    def _paint_neck(self, x, head, top, foot):
        """A telescope between the body and the head, thinner toward the top."""
        bar = self.stage.bar
        for y in range(top, foot + 1):
            half = 3 if (y - top) % 4 < 2 else 5
            bar(head - half - 1, y, 2*half + 3, 1, False)
            bar(head - half, y, 2*half + 1)
        if foot - top > 6:                      # the outer tube
            bar(x - 8, foot - 4, 17, 5)

    @staticmethod
    def _phones_on(d, now):
        """They go on during the first moments at a new place."""
        if not d.arrived:
            return 0.0
        return moves.smooth((now - d.since) / 0.5) if d.state == "listen" else 1.0

    @staticmethod
    def _amp(tall):
        def draw(c, x, y):
            robot.helmet(c, x, y, 0.001, False, "amp")
            c.fill_rect(x - 21, y - 14, 43, 14, False)
            for i, band in enumerate((0, 1, 2, 3, 2, 1, 0)):
                h = 1 + round(2.2 * tall[band])
                c.fill_rect(x - 20 + i*6, y - h, 4, h)
        return draw

    def _paint_face(self, d, pose, x, y, now):
        st, get = self.stage, self.sprites.get
        fx = round(4 * d.turn)
        # The face slides down the visor as the head nods forward.
        fy = round(2 * min(1, max(0, pose.dip) / 6))
        visor = d.visor if d.state == "dance" else ""
        if d.state == "listen" and self.groove.playing(now) and now - d.since > 0.9:
            visor = "scope"         # still searching for the beat in there
        if d.gag and d.state == "dance":
            visor = self._gag_visor(d) or visor
        if visor:
            self._paint_visor(visor, x, y, now)
            return
        eyes, mouth = pose.eyes, pose.mouth
        # Unless the step tells otherwise, everyone wears their own face.
        if d.state == "dance" and not d.gag:
            eyes, mouth = eyes or d.mood[0], mouth or d.mood[1]
        if d.eyes_on is not None and eyes in ("closed", "flat", "equal"):
            eyes = ""               # nobody greets a friend with closed eyes
        if now < d.grin_until and d.glee not in [
                o.face for o in self.dancers if o is not d]:
            mouth = d.glee[1]
            eyes = d.glee[0] if not eyes and d.eyes_on is None else eyes
        look = pose.look if d.eyes_on is None else None
        gx, gy = look or (d.gaze, 0)
        if (now + d.blink) % 3.9 < 0.13 and not eyes:
            eyes = "closed"
        if now - self.slam_at < 0.6:
            eyes, mouth = moves.SHOCK[self.dancers.index(d) % len(moves.SHOCK)]
        elif d.shades and d.state == "dance" and not d.gag:
            eyes = "shades"
        if not mouth:
            # Humming along with whatever is in the middle of the mix.
            mid = self.levels[2] if d.offset in (2, 6) and self.vigor > 0.5 else 0
            mouth = f"sing{round(3*mid)}" if mid > 0.4 else "smile"
        if eyes == "bits":
            shown = f"bits{math.floor(self.pos) % 4}"
        elif eyes == "prompt":
            shown = f"prompt{int(self.pos % 1 < 0.6)}"
        else:
            shown = eyes
        if mouth == "sing":
            mouth = f"sing{round(4 * self.levels[2])}"
        d.face = (eyes, mouth)
        gx, gy = round(4 * gx), round(3 * gy)
        if eyes == "scan":
            gx, gy = round(7 * moves.swing(self.pos / 2)) * 2, 0
        elif eyes in ("smile", "closed", "shades", "star", "bits", "prompt", "dots", "equal"):
            gx = gy = 0
        st.put(get(("eyes", shown, gx, gy), _eyes(shown, gx, gy), outline=False),
               x + fx, y + 14 + fy)
        st.put(get(("mouth", mouth), _mouth(mouth), outline=False),
               x + fx, y + 22 + fy)

    def _gag_visor(self, d):
        p = self.pos - d.gag_from
        if p < 0:
            return ""
        if d.gag == "glitch":
            return "SEGV" if p < 3 else "reboot" if p < 6 else "OK" if p < 7 else ""
        return "spinner" if d.gag == "buffer" and p < 5 else ""

    def _paint_visor(self, kind, x, y, now):
        """What the agent hears, straight from the analyzer."""
        bar = self.stage.bar
        left, top = round(x) - 23, round(y) + 6
        g = self.groove
        if kind == "tempo" and g.period:
            text = f"{60/g.period:.0f}"
            w = len(text) * (self.font.width + 1)
            sprite = self.sprites.get(("tempo", text), lambda c, cx, cy: (
                c.text(cx - w//2 + 1, cy, text, self.font),
                c.text(cx - 13, cy + 12, "BPM", self.font)), outline=False)
            self.stage.put(sprite, x, top)
        elif kind in ("SEGV", "OK"):
            w = len(kind) * (self.font.width + 1)
            self.stage.put(self.sprites.get(("visor", kind), lambda c, cx, cy: c.text(
                cx - w//2 + 1, cy, kind, self.font), outline=False), x, top + 7)
        elif kind == "reboot":
            bar(left + 1, top + 7, 45, 8)
            bar(left + 2, top + 8, 43, 6, False)
            p = next((self.pos - d.gag_from - 3 for d in self.dancers
                      if d.gag == "glitch"), 0) / 3
            bar(left + 3, top + 9, round(41 * max(0, min(1, p**2))), 4)
        elif kind == "spinner":
            lit = int(now * 9) % 8
            for i in range(8):
                size = 4 if (lit - i) % 8 < 3 else 2
                bar(left + 22 + 9*math.cos(i*math.pi/4) - size//2,
                    top + 10 + 9*math.sin(i*math.pi/4) - size//2, size, size)
        elif kind == "bits":
            n = math.floor(self.pos) % 16
            for i in range(4):
                on = n >> (3 - i) & 1
                bar(left + 1 + i*12, top + 3, 9, 15)
                bar(left + 3 + i*12, top + 5, 5, 11, False)
                if on:
                    bar(left + 1 + i*12, top + 3, 9, 15)
        elif kind == "scope":
            for i in range(23):
                h = round(10 * self.wall[i])
                bar(left + 1 + i*2, top + 10 - h, 1, 2*h + 1)
        else:
            for i, band in enumerate((0, 0, 1, 1, 2, 2, 3, 3)):
                h = round(20 * self.levels[band] * (1 if i % 2 == 0 else 0.8))
                for k in range(0, max(2, h), 3):
                    bar(left + i*6, top + 19 - k, 5, 2)

    def _paint_hands(self, d, pose, x, now, sink=0.0):
        st, get = self.stage, self.sprites.get
        for side, (hx, hy, shape) in enumerate(pose.hands):
            frame = 0
            if shape == "glow":
                frame = int(self.pos * 4 + side*3) % 8
            elif shape == "lamp":
                frame = int(self.pos % 1 < 0.6)
            elif shape in ("stick", "iron"):
                frame = side
            solid = ((-7, 0, 15, 8),)
            # Lowered hands ride the body. Raised ones keep their own path.
            hy += sink * max(0.0, min(1.0, (hy - 14) / 30))
            if side == 1 and pose.prop == "record":
                st.put(get("record", _record), x + hx, hy - 7)
            st.put(get((shape, frame), _hand(shape, frame), solid), x + hx, hy)
            if side == 1 and pose.prop == "mug":
                steam = int(now * 4) % 2
                st.put(get(("mug", steam), _mug(steam)), x + hx, hy + 2)
        if pose.prop == "glint":
            st.put(get("star", _star), x + 22, 14 + pose.dip)
        elif pose.prop == "spark":
            tip = min((h for h in enumerate(pose.hands) if h[1][2] == "iron"),
                      default=(1, (23, 0, "")))
            st.put(get("star", _star), x + tip[1][0] + (17 if tip[0] == 0 else -17), 54)
        elif pose.prop == "five":
            hx, hy, _ = pose.hands[1]
            for dx, dy in ((8, -12), (-4, -9), (20, -9)):
                st.put(get("star", _star), x + hx + dx, hy + dy)
        elif pose.prop == "duck":
            hold = max(pose.hands, key=lambda hand: abs(hand[0]))
            st.put(get("duck", _duck), x + hold[0],
                   hold[1] + sink * max(0.0, min(1.0, (hold[1] - 14) / 30)) - 1)
        elif pose.prop == "clap":
            for dx, dy in ((-20, 34), (20, 34), (0, 30)):
                st.put(get("star", _star), x + dx, dy)
        elif pose.prop == "snap":
            for hx, hy, _ in pose.hands:
                st.put(get("star", _star), x + hx + math.copysign(12, hx), hy - 6)

    def _paint_booth(self, now):
        """Two decks and a mixer. The front panel is the live spectrum."""
        st, bar = self.stage, self.stage.bar
        x, y = self.booth_at, 48 + round(20 * (1 - moves.smooth(self.booth)))
        bar(x - 47, y - 1, 95, 18, False)
        for side in (-1, 1):
            cx = x + side*27
            for i, half in enumerate((9, 13, 15, 13, 9)):
                bar(cx - half, y - 1 + i, 2*half + 1, 1)
            # A label mark going round shows the record turning.
            mark = math.cos(self.spin * 2 + side)
            bar(cx + round(9*mark) - 2, y + 1, 5, 1, False)
            bar(cx - 1, y + 1, 3, 1, False)
        bar(x - 47, y + 5, 95, 13)
        bar(x - 45, y + 7, 91, 11, False)
        for i in range(15):
            band = min(3, abs(i - 7) // 2)
            h = round(8 * self.levels[band] * (1 - 0.12 * (i % 2)))
            bar(x - 43 + i*6, y + 15 - h, 4, h + 1)
        for i in (-6, 0, 6):
            bar(x + i - 1, y - round(2*self.levels[1 + (i > 0)]), 3, 4)

    def _paint_confetti(self, dt):
        for bit in self.confetti:
            bit[1] += bit[2] * dt
            self.stage.put(self.sprites.get(bit[3], _digit(bit[3])), bit[0], bit[1])
        self.confetti = [b for b in self.confetti if b[1] < lcd.HEIGHT]
