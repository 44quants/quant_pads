# SPDX-License-Identifier: GPL-3.0-or-later
"""The dance steps. Every one arrives at its pose exactly on the beat.

A move maps the beat position b, whose whole numbers are beats, and the
energy a from 0 to 1 to a Pose. The party passes its own hit(b), which
follows the track's kick and bass instead of every beat. Snares sit on the odd beats. Hands are
(x, y, shape) from the dancer's center and the top of the screen. Shapes
f0 to f7 raise the mitt's three fingers as the bits of a number. Skip f2,
a middle finger on its own is not the greeting we want.
"""

import math
from typing import NamedTuple

REST = ((-22, 50, "mitt"), (22, 50, "mitt"))


class Pose(NamedTuple):
    dip: float = 0.0            # pixels down, the nod
    lean: float = 0.0           # pixels the head leans over
    shift: float = 0.0          # pixels sideways
    hands: tuple = REST
    eyes: str = ""              # empty follows the dancer's attention
    mouth: str = ""
    look: tuple | None = None   # where the pupils go, -1 to 1
    prop: str = ""


def smooth(x):
    x = max(0.0, min(1.0, x))
    return x * x * (3 - 2*x)


def pulse(b):
    """1 on the beat. Falls quickly, then dives into the next one."""
    p = b % 1
    return max((max(0.0, 1 - p/0.6))**2, (max(0.0, p - 0.76) / 0.24)**2)


hit = pulse


def step(b, keys, travel=0.45):
    """Hold each beat's pose, then glide to arrive on the next."""
    k = math.floor(b)
    s = smooth((b - k - 1 + travel) / travel)
    return tuple(p + (q-p)*s for p, q in
                 zip(keys[k % len(keys)], keys[(k+1) % len(keys)]))


def _sway(b, beats=2):
    return math.cos(math.pi * b * 2 / beats)


def _nod(b, a, hit=hit):
    tap = 5 * (1 - hit(b))
    left = int(b % 2 >= 0.5 and b % 2 < 1.5)
    return Pose(2 + 4*a, 2 * _sway(b, 4), 0,
                ((-22, 50 - tap * (not left), "mitt"), (22, 50 - tap*left, "mitt")))


def _float(b, a, hit=hit):
    s = _sway(b, 4)
    return Pose(1.5, 8*s, 5*s,
                ((-35 + 5*s, 43 + 4*math.sin(math.pi*b/2), "f7"),
                 (35 + 5*s, 43 - 4*math.sin(math.pi*b/2), "f7")), "closed")


def _conduct(b, a, hit=hit):
    x, y = step(b, ((30, 45), (22, 34), (49, 30), (42, 10)), 0.6)
    return Pose(1 + 2*a, 0.06*(x-30), 0, ((-24, 48 - 0.25*(45-y), "mitt"), (x, y, "baton")),
                "closed")


def _lantern(b, a, hit=hit):
    s = _sway(b, 4)
    return Pose(1.5, 5*s, 3*s, ((-22, 50, "mitt"), (42 + 7*s, 14 + abs(3*s), "lamp")))


def _chin(b, a, hit=hit):
    return Pose(2 + 3*a, 3, 0, ((-13, 53, "mitt"), (11, 46 + 1.5*hit(b), "f0")),
                "closed", "smirk")


def _snap(b, a, hit=hit):
    s, = step(b, ((-1,), (1,)))
    snap = "snap" if b % 2 >= 1 and b % 1 < 0.22 else ""
    return Pose(2 + 3*a, 5*s, 4*s,
                ((-30 + 9*s, 44 - 5*s, "f1" if snap else "f0"),
                 (30 + 9*s, 44 + 5*s, "f4" if snap else "f0")), prop=snap)


def _clap(b, a, hit=hit):
    near = pulse(b) if round(b) % 2 else 0      # claps stay on the snare
    x = 32 - 24*near
    return Pose(2 + 3*a, 0, 0, ((-x, 42 - 4*near, "f7"), (x, 42 - 4*near, "f7")),
                prop="clap" if b % 2 >= 1 and b % 1 < 0.2 else "")


def _type(b, a, hit=hit):
    tick = int(b * 4)
    hands = []
    for side in (0, 1):
        down = (tick + side) % 2 == 0 and tick % 8 != 6
        reach = ((3, -4, 0, 5, -2, 2, -5, 1)[(tick // 2 + 3*side) % 8])
        hands.append(((side*2 - 1)*21 + reach, 48 + (2 if down else -4), "mitt"))
    return Pose(1.5 + 2*a, 0, 0, tuple(hands), "", "o",
                ((-0.7, 0.7, 0, 0.7)[int(b) % 4], 1), "keys")


def _count(b, a, hit=hit):
    """Counts the bar in on the fingers. In unary, a polite subset of binary."""
    n = (4, 6, 7, 0)[math.floor(b) % 4]
    return Pose(2 + 3*a, -2, 0,
                ((-22, 50 - 3*(1 - hit(b)), "mitt"), (43, 20 + 4*hit(b), f"f{n}")),
                look=(0.9, -0.3))


def _roof(b, a, hit=hit):
    y = 29 - (15 + 5*a) * hit(b)
    return Pose(3 + 3*a, 0, 0, ((-43, y, "palm"), (43, y, "palm")), look=(0, -0.8))


def _disco(b, a, hit=hit):
    x, y, lean = step(b, ((46, 8, 6), (4, 49, -4)), 0.5)
    return Pose(2 + 2*a, lean, lean/2, ((-32, 51, "f0"), (x, y, "f4" if y < 28 else "f0")))


def _shimmy(b, a, hit=hit):
    s = math.sin(2 * math.pi * b)
    return Pose(2 + 2*a, -3*s, 5*s, ((-31, 45 + 4*s, "f7"), (31, 45 - 4*s, "f7")), "smile")


def _pump(b, a, hit=hit):
    side = 1 if b % 8 < 4 else -1
    up = (43*side, 30 - 22*hit(b), "f0")
    rest = (-24*side, 49, "f0")
    return Pose(3 + 4*a, 3*side, 0, (up, rest) if side < 0 else (rest, up), "", "grin")


def _horns(b, a, hit=hit):
    y = 10 + 9*hit(b)
    return Pose(5 + 5*a, 0, 0, ((-44, y, "f5"), (44, y, "f5")), "closed", "grin")


def _drums(b, a, hit=hit):
    hands = []
    for side in (0, 1):
        # Kick hand on the beat, the other rolls between.
        h = hit(b) if side == 0 else hit(b*2 + 1) * (0.55 + 0.45 * (b % 2 >= 1))
        hands.append(((side*2-1)*(34 - 7*h), 33 + 15*h, "stick"))
    return Pose(3 + 3*a, 2*_sway(b, 2), 0, tuple(hands), look=(0, 0.8), mouth="o")


def _glow(b, a, hit=hit):
    angle = math.pi * b
    return Pose(3 + 3*a, 4*math.cos(angle), 0, tuple(
        (side * (37 + 8*math.cos(angle)), 25 + 13*math.sin(angle + (side > 0)*math.pi),
         "glow") for side in (-1, 1)), "smile")


_ANGLES = ((-44, 16, 30, 50, 5), (-34, 48, 44, 16, -5), (-44, 30, 44, 30, 0),
           (-10, 50, 44, 12, 6), (-44, 12, 10, 50, -6), (-40, 44, 40, 20, 0))


def _robot(b, a, hit=hit):
    # The Robot, by robots. Joints lock early and overshoot by a pixel or two.
    lx, ly, rx, ry, lean = step(b, _ANGLES, 0.16)
    jolt = 2 * math.exp(-9 * (b % 1)) * math.cos(40 * (b % 1))
    return Pose(1, lean + jolt, 0, ((lx, ly + jolt, "f7"), (rx, ry - jolt, "f7")), "flat", "flat")


def _jump(b, a, hit=hit):
    y = -7 * math.sin(math.pi * (b % 1))
    return Pose(0, 0, 0, ((-43, 9 + y/2, "palm"), (43, 9 - y/3, "palm")), "smile", "grin")


CALM = {"nod": _nod, "float": _float, "conduct": _conduct, "lantern": _lantern,
        "chin": _chin, "snap": _snap}
GROOVY = {"nod": _nod, "snap": _snap, "clap": _clap, "type": _type, "count": _count,
          "roof": _roof, "disco": _disco, "shimmy": _shimmy, "robot": _robot}
HOT = {"pump": _pump, "horns": _horns, "drums": _drums, "glow": _glow, "roof": _roof,
       "robot": _robot, "clap": _clap, "type": _type, "disco": _disco, "jump": _jump}
MOVES = {**CALM, **GROOVY, **HOT}

# Everyone can do everything. These come up more often.
TASTE = {
    "claude": ("conduct", "count", "chin"), "codex": ("type", "robot", "count"),
    "opencode": ("pump", "type", "glow"), "gemini": ("glow", "float", "clap"),
    "devin": ("drums", "pump", "nod"), "cursor-agent": ("disco", "type", "snap"),
    "aider": ("clap", "nod", "snap"), "amp": ("horns", "roof", "pump"),
    "goose": ("shimmy", "horns", "float"), "ollama": ("horns", "nod", "shimmy"),
    "chatgpt": ("disco", "lantern", "roof"), "perplexity": ("chin", "count", "disco"),
    "copilot": ("robot", "roof", "lantern"), "grok": ("float", "robot", "glow"),
}


def pick(rng, name, drive, taken):
    """A step that fits the energy and that nobody else is doing."""
    pool = CALM if drive < 0.42 else GROOVY if drive < 0.645 else HOT
    free = [m for m in pool if m not in taken] or list(pool)
    liked = TASTE.get(name, ())
    return rng.choices(free, [3 if m in liked else 1 for m in free])[0]
