# SPDX-License-Identifier: GPL-3.0-or-later
"""The dance steps. All of them ride one slow pulse.

People do not nod at every sound. They go down on the kick, come up on the
snare and rest for a moment at both ends. That rest matters twice here,
because the LCD blurs whatever keeps moving. So every step glides to its
pose, arrives on the beat and holds it.

A move maps the beat position b, whose whole numbers are beats, and the
energy a from 0 to 1 to a Pose. Kicks sit on even beats, snares on odd.
Hands are (x, y, shape) from the dancer's center and the top of the
screen. Shapes f0 to f7 raise the mitt's three fingers as the bits of a
number. Skip f2, a middle finger on its own is not the greeting we want.
"""

import math
from typing import NamedTuple

REST = ((-22, 50, "mitt"), (22, 50, "mitt"))


class Pose(NamedTuple):
    dip: float = 0.0            # pixels down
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


def step(b, keys, travel=0.6):
    """Hold each beat's pose, then glide to arrive on the next."""
    k = math.floor(b)
    s = smooth((b - k - 1 + travel) / travel)
    return tuple(p + (q-p)*s for p, q in
                 zip(keys[k % len(keys)], keys[(k+1) % len(keys)]))


def nod(b):
    """The main pulse. 1 on the kick, 0 on the snare, resting at both."""
    return step(b, ((1,), (0,)), 0.66 if math.floor(b) % 2 else 0.8)[0]


def swing(b):
    """From side to side, -1 to 1, arriving with every second kick."""
    return step(b / 2, ((-1,), (1,)), 0.6)[0]


def _nod(b, a):
    n = nod(b)
    return Pose((3 + 5*a) * n, 0, 0, ((-22, 50, "mitt"), (22, 45 + 5*n, "mitt")))


def _float(b, a):
    s = math.cos(math.pi * b / 4)
    drift = 4 * math.sin(math.pi * b / 4)
    return Pose(2 + 2*nod(b), 4*s, 5*s,
                ((-35 + 5*s, 43 + drift, "f7"), (35 + 5*s, 43 - drift, "f7")), "closed")


def _conduct(b, a):
    x, y = step(b / 2, ((30, 45), (22, 32), (49, 28), (42, 10)))
    return Pose((3 + 3*a) * nod(b), 0, 0,
                ((-24, 48 - 0.25*(45-y), "mitt"), (x, y, "baton")), "closed")


def _lantern(b, a):
    s = swing(b)
    return Pose((2 + 3*a) * nod(b), 2*s, 3*s, ((-22, 50, "mitt"), (41 + 6*s, 15, "lamp")))


def _chin(b, a):
    n = nod(b)
    return Pose((3 + 4*a) * n, 2, 0, ((-13, 53, "mitt"), (11, 46 + 2*n, "f0")),
                "closed", "smirk")


def _snap(b, a):
    s = swing(b)
    snap = "snap" if 1 <= b % 2 < 1.35 else ""
    return Pose((3 + 4*a) * nod(b), 0, 4*s,
                ((-32 + 5*s, 42 - 3*s, "f1" if snap else "f0"),
                 (32 + 5*s, 42 + 3*s, "f4" if snap else "f0")), prop=snap)


def _clap(b, a):
    n = nod(b)
    x = 9 + 21*n                # together on the snare, open on the kick
    return Pose((3 + 4*a) * n, 0, 0, ((-x, 40 + 3*n, "f7"), (x, 40 + 3*n, "f7")),
                prop="clap" if 1 <= b % 2 < 1.3 else "")


def _type(b, a):
    tick = int(b * 2)
    hands = []
    for side in (0, 1):
        down = (tick + side) % 2 == 0 and tick % 8 != 6
        reach = (3, -4, 0, 5)[(tick // 2 + 3*side) % 4]
        hands.append(((side*2 - 1)*21 + reach, 48 + (2 if down else -3), "mitt"))
    return Pose((3 + 3*a) * nod(b), 0, 0, tuple(hands), "", "o",
                ((-0.7, 0.7)[int(b / 2) % 2], 1), "keys")


def _count(b, a):
    """Counts the bars on the fingers. In unary, a polite subset of binary."""
    n = nod(b)
    return Pose((3 + 4*a) * n, 0, 0,
                ((-22, 48 + 2*n, "mitt"), (41, 18 + 5*n, f"f{(4, 6, 7, 0)[int(b / 2) % 4]}")),
                look=(0.9, -0.3))


def _roof(b, a):
    n = nod(b)
    y = 27 - (13 + 4*a) * n     # the hands push up as the knees give in
    return Pose((4 + 4*a) * n, 0, 0, ((-41, y, "palm"), (41, y, "palm")), look=(0, -0.8))


def _disco(b, a):
    x, y, lean = step(b / 2, ((44, 9, 3), (6, 48, -2)))
    return Pose((3 + 4*a) * nod(b), lean, 0,
                ((-30, 50, "f0"), (x, y, "f4" if y < 28 else "f0")))


def _twist(b, a):
    s = swing(b)
    return Pose((2 + 3*a) * nod(b), -2*s, 5*s,
                ((-31 - 3*s, 42 + 6*s, "f7"), (31 - 3*s, 42 - 6*s, "f7")), "smile")


def _pump(b, a):
    side = 1 if b % 16 < 8 else -1
    up = (41*side, 28 - 18*nod(b), "f0")
    rest = (-24*side, 49, "f0")
    return Pose((4 + 5*a) * nod(b), 0, 0, (up, rest) if side < 0 else (rest, up), "", "grin")


def _horns(b, a):
    n = nod(b)
    return Pose((5 + 5*a) * n, 0, 0, ((-42, 10 + 7*n, "f5"), (42, 10 + 7*n, "f5")),
                "closed", "grin")


def _drums(b, a):
    n = nod(b)                  # one stick for the kick, one for the snare
    return Pose((3 + 4*a) * n, 0, 0, ((-39, 34 + 13*n, "stick"), (39, 47 - 13*n, "stick")),
                look=(0, 0.8), mouth="o")


def _glow(b, a):
    s = swing(b)
    return Pose((3 + 4*a) * nod(b), 2*s, 0,
                ((-37 + 5*s, 24 + 9*s, "glow"), (37 + 5*s, 24 - 9*s, "glow")), "smile")


_ANGLES = ((-41, 16, 30, 50, 3), (-34, 48, 42, 16, -3), (-41, 30, 41, 30, 0),
           (-10, 50, 42, 12, 3), (-41, 12, 10, 50, -3), (-38, 44, 38, 20, 0))


def _robot(b, a):
    # The Robot, by robots. Joints lock, then wait for the next kick.
    lx, ly, rx, ry, lean = step(b / 2, _ANGLES, 0.3)
    return Pose(2 * nod(b), lean, 0, ((lx, ly, "f7"), (rx, ry, "f7")), "flat", "flat")


def _sprinkler(b, a):
    """One hand behind the head, the other waters the lawn. Dad of all moves."""
    x, = step(b, ((14,), (22,), (30,), (38,), (46,), (46,), (30,), (14,)), 0.5)
    return Pose((2 + 3*a) * nod(b), 0, 0, ((-30, 18, "f7"), (x, 47, "f0")),
                "", "grin", ((x - 30) / 18, 0.4))


def _dab(b, a):
    k = b / 2
    lx, ly, rx, ry, lean, down = step(k, (
        (-28, 46, 28, 46, 0, 0), (12, 27, 47, 10, 4, 5),
        (-28, 46, 28, 46, 0, 0), (-47, 10, -12, 27, -4, 5)), 0.5)
    hit = down > 4
    return Pose(down + 3*a*nod(b), lean, 0,
                ((lx, ly, "f0"), (rx, ry, "f7" if hit and rx > 40 else "f0")),
                "closed" if hit else "", "grin" if hit else "")


def _jump(b, a):
    n = nod(b)
    return Pose(-5 + (11 + 2*a) * n, 0, 0, ((-41, 8 + 5*n, "palm"), (41, 8 + 5*n, "palm")),
                "smile", "grin")


CALM = {"nod": _nod, "float": _float, "conduct": _conduct, "lantern": _lantern,
        "chin": _chin, "snap": _snap}
GROOVY = {"nod": _nod, "snap": _snap, "clap": _clap, "type": _type, "count": _count,
          "roof": _roof, "disco": _disco, "twist": _twist, "robot": _robot, "sprinkler": _sprinkler,
          "dab": _dab}
HOT = {"pump": _pump, "horns": _horns, "drums": _drums, "glow": _glow, "roof": _roof,
       "robot": _robot, "clap": _clap, "type": _type, "disco": _disco, "jump": _jump, "dab": _dab}
MOVES = {**CALM, **GROOVY, **HOT}

# Everyone can do everything. These come up more often.
TASTE = {
    "claude": ("conduct", "count", "chin"), "codex": ("type", "robot", "count"),
    "opencode": ("pump", "type", "glow"), "gemini": ("glow", "float", "clap"),
    "devin": ("drums", "pump", "nod"), "cursor-agent": ("disco", "type", "snap"),
    "aider": ("clap", "sprinkler", "snap"), "amp": ("horns", "roof", "pump"),
    "goose": ("twist", "dab", "float"), "ollama": ("horns", "nod", "twist"),
    "chatgpt": ("disco", "lantern", "roof"), "perplexity": ("chin", "count", "disco"),
    "copilot": ("robot", "sprinkler", "lantern"), "grok": ("float", "dab", "glow"),
}


def pick(rng, name, drive, taken):
    """A step that fits the energy and that nobody else is doing."""
    pool = CALM if drive < 0.42 else GROOVY if drive < 0.645 else HOT
    free = [m for m in pool if m not in taken] or list(pool)
    liked = TASTE.get(name, ())
    return rng.choices(free, [3 if m in liked else 1 for m in free])[0]
