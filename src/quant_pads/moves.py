# Copyright (C) 2026 Krzysztof Suchcicki
# SPDX-License-Identifier: AGPL-3.0-or-later

"""The dance steps, for robots.

Heads are rigid boxes. They never tilt or bend. They travel straight down
and up, slide sideways, and rise on a telescopic neck. Faces, hands and
gadgets do the talking. Servos move fast and then stand still. That
stillness matters twice, because the LCD blurs whatever keeps moving.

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
    shift: float = 0.0          # pixels the head slides sideways
    hands: tuple = REST
    eyes: str = ""              # empty follows the dancer's attention
    mouth: str = ""
    look: tuple | None = None   # where the pupils go, -1 to 1
    prop: str = ""
    neck: float = 0.0           # pixels the telescope is out


def smooth(x):
    x = max(0.0, min(1.0, x))
    return x * x * (3 - 2*x)


def step(b, keys, travel=0.4):
    """Hold each beat's pose, then move to arrive on the next."""
    k = math.floor(b)
    s = smooth((b - k - 1 + travel) / travel)
    return tuple(p + (q-p)*s for p, q in
                 zip(keys[k % len(keys)], keys[(k+1) % len(keys)]))


def nod(b):
    """Down on every beat, deep on the kick, lighter on the snare.

    Drops within a quarter beat, stays, returns, and rests again. The head
    stands still for more than half of the time.
    """
    k = math.floor(b + 0.25)
    p = b - k
    depth = 1 + p/0.25 if p < 0 else 1 - max(0.0, min(1.0, (p - 0.3) / 0.2))
    return depth * (0.65 if k % 2 else 1)


def kick(b):
    """1 on the kick, 0 on the snare."""
    return step(b, ((1,), (0,)), 0.25)[0]


def swing(b):
    """From side to side, -1 on the kick, 1 on the snare."""
    return 1 - 2*kick(b)


def _nod(b, a):
    n, k = nod(b), kick(b)
    return Pose((4 + 5*a) * n, 0, ((-22, 44 + 6*k, "mitt"), (22, 50 - 6*k, "mitt")))


def _float(b, a):
    s = math.cos(math.pi * b / 4)
    drift = 4 * math.sin(math.pi * b / 4)
    return Pose(3 * nod(b), 5*s,
                ((-35 + 5*s, 43 + drift, "f7"), (35 + 5*s, 43 - drift, "f7")), "closed")


def _conduct(b, a):
    x, y = step(b, ((30, 45), (22, 32), (49, 28), (42, 10)), 0.5)
    return Pose((3 + 4*a) * nod(b), 0,
                ((-24, 48 - 0.25*(45-y), "mitt"), (x, y, "baton")), "closed")


def _lantern(b, a):
    s, = step(b / 2, ((-1,), (1,)), 0.2)
    return Pose((3 + 3*a) * nod(b), 3*s, ((-22, 50, "mitt"), (41 + 6*s, 15, "lamp")))


def _chin(b, a):
    n = nod(b)
    return Pose((4 + 4*a) * n, 0, ((-13, 53, "mitt"), (11, 46 + 2*n, "f0")),
                "closed", "smirk")


def _snap(b, a):
    s = swing(b)
    snap = "snap" if 1 <= b % 2 < 1.35 else ""
    return Pose((3 + 4*a) * nod(b), 3*s,
                ((-32 + 5*s, 42 - 4*s, "f1" if snap else "f0"),
                 (32 + 5*s, 42 + 4*s, "f4" if snap else "f0")), prop=snap)


def _clap(b, a):
    x = 9 + 21*kick(b)          # together on the snare, open on the kick
    y = 40 + 3*nod(b)
    return Pose((4 + 4*a) * nod(b), 0, ((-x, y, "f7"), (x, y, "f7")),
                prop="clap" if 1 <= b % 2 < 1.3 else "")


def _type(b, a):
    tick = int(b * 2)
    hands = []
    for side in (0, 1):
        down = (tick + side) % 2 == 0 and tick % 8 != 6
        reach = (3, -4, 0, 5)[(tick // 2 + 3*side) % 4]
        hands.append(((side*2 - 1)*21 + reach, 48 + (2 if down else -3), "mitt"))
    return Pose((3 + 4*a) * nod(b), 0, tuple(hands), "", "o",
                ((-0.7, 0.7)[int(b / 2) % 2], 1), "keys")


def _count(b, a):
    """Counts the bar on the fingers. In unary, a polite subset of binary."""
    n = nod(b)
    return Pose((4 + 4*a) * n, 0,
                ((-22, 48 + 2*n, "mitt"), (41, 18 + 5*n, f"f{(4, 6, 7, 0)[int(b) % 4]}")),
                look=(0.9, -0.3))


def _roof(b, a):
    n = nod(b)
    y = 27 - (13 + 4*a) * n     # the hands push up as the body goes down
    return Pose((4 + 5*a) * n, 0, ((-41, y, "palm"), (41, y, "palm")), look=(0, -0.8))


def _disco(b, a):
    x, y = step(b, ((44, 9), (6, 48)))
    return Pose((3 + 5*a) * nod(b), 0,
                ((-30, 50, "f0"), (x, y, "f4" if y < 28 else "f0")))


def _twist(b, a):
    s = swing(b)
    return Pose((3 + 3*a) * nod(b), 5*s,
                ((-31 - 3*s, 42 + 6*s, "f7"), (31 - 3*s, 42 - 6*s, "f7")), "smile")


def _pump(b, a):
    n, side = nod(b), 1 if b % 16 < 8 else -1
    up = (41*side, 28 - 18*n, "f0")
    rest = (-24*side, 49, "f0")
    return Pose((4 + 6*a) * n, 0, (up, rest) if side < 0 else (rest, up), "", "grin")


def _horns(b, a):
    n = nod(b)
    return Pose((5 + 6*a) * n, 0, ((-42, 10 + 7*n, "f5"), (42, 10 + 7*n, "f5")),
                "closed", "grin")


def _drums(b, a):
    k = kick(b)                 # one stick for the kick, one for the snare
    return Pose((4 + 4*a) * nod(b), 0,
                ((-39, 34 + 13*k, "stick"), (39, 47 - 13*k, "stick")),
                look=(0, 0.8), mouth="o")


def _glow(b, a):
    s = swing(b)
    return Pose((3 + 5*a) * nod(b), 2*s,
                ((-37 + 5*s, 24 + 9*s, "glow"), (37 + 5*s, 24 - 9*s, "glow")), "smile")


_ANGLES = ((-41, 16, 30, 50, 4), (-34, 48, 42, 16, -4), (-41, 30, 41, 30, 0),
           (-10, 50, 42, 12, 4), (-41, 12, 10, 50, -4), (-38, 44, 38, 20, 0))


def _robot(b, a):
    # The Robot, by robots. Joints lock, then wait for the next beat.
    lx, ly, rx, ry, slide = step(b, _ANGLES, 0.25)
    return Pose(3 * nod(b), slide, ((lx, ly, "f7"), (rx, ry, "f7")), "flat", "flat")


def _specs(b, a):
    """Pushes the glasses up on the snare. Well, actually."""
    up = 1 - kick(b)
    return Pose((3 + 4*a) * nod(b), 0,
                ((-22, 50, "mitt"), (24 - 21*up, 50 - 14*up, "f4" if up > 0.5 else "f0")),
                "glasses", "smirk", (0.3, -0.2), "glint" if 1 <= b % 2 < 1.35 else "")


def _vulcan(b, a):
    """Live long and prosper, to the beat."""
    n = nod(b)
    return Pose((4 + 4*a) * n, 0, ((-22, 48 + 2*n, "mitt"), (40, 14 + 6*n, "vulcan")),
                "brow", "flat")


def _scope(b, a):
    """Holds an oscilloscope and admires the low end."""
    n = nod(b)
    return Pose((3 + 4*a) * n, 0, ((-31, 47 + 2*n, "mitt"), (31, 47 + 2*n, "mitt")),
                look=(0, 1), prop="scope")


JACKS = (-24, -12, 0, 12, 24)


def _patch(b, a):
    """Patches a modular synth, one jack per beat."""
    x, = step(b, ((12,), (24,), (0,), (12,), (24,), (-12,)), 0.35)
    lift = 7 * math.sin(math.pi * max(0.0, (b % 1 - 0.65) / 0.35))
    return Pose((3 + 4*a) * nod(b), 0, ((-33, 48, "f0"), (x, 45 - lift, "f0")),
                look=(x / 24, 1), prop="patch")


def _solder(b, a):
    """Touches the iron to the board on every beat. It is not smoking, it is flux."""
    n = nod(b)
    return Pose((3 + 3*a) * n, 0, ((-28, 49, "mitt"), (23, 38 + 5*n, "iron")),
                look=(0.2, 1), prop="spark" if n > 0.6 and b % 1 < 0.3 else "board")


def _jump(b, a):
    n = nod(b)
    return Pose(-5 + (11 + 2*a) * n, 0, ((-41, 8 + 5*n, "palm"), (41, 8 + 5*n, "palm")),
                "smile", "grin")


def _piston(b, a):
    """The neck fires on the snare and is hammered back in by the kick."""
    out = 1 - kick(b)
    y = 49 - 5*out
    return Pose(6 - 10*out, 0, ((-27, y, "f0"), (27, y, "f0")),
                "big" if out > 0.5 else "", "o" if out > 0.5 else "flat",
                (0, 0), neck=8*out)


def _jack(b, a):
    """Cranks its own head up, click by click, then drops it on the one."""
    up, = step(b, ((0,), (1/3,), (2/3,), (1,)), 0.25)
    crank = 43 - 5 * (int(b * 2) % 2)
    return Pose(6 - 10*up, 0, ((-24, 50, "mitt"), (34, crank, "f0")),
                "", "grin" if up < 0.1 else "flat", (0, 0.8 - 1.6*up), neck=9*up)


def _rail(b, a):
    """The head runs along a rail, one stop per beat."""
    x, = step(b, ((-6,), (0,), (6,), (0,)), 0.25)
    return Pose((2 + 3*a) * nod(b), x, ((-30, 46, "f7"), (30, 46, "f7")),
                "flat", "smirk", (x / 6, 0))


CALM = {"nod": _nod, "float": _float, "conduct": _conduct, "lantern": _lantern,
        "chin": _chin, "snap": _snap, "scope": _scope, "patch": _patch}
GROOVY = {"nod": _nod, "snap": _snap, "clap": _clap, "type": _type, "count": _count,
          "roof": _roof, "disco": _disco, "twist": _twist, "robot": _robot,
          "piston": _piston, "jack": _jack, "rail": _rail, "specs": _specs,
          "vulcan": _vulcan, "scope": _scope, "patch": _patch, "solder": _solder}
HOT = {"pump": _pump, "horns": _horns, "drums": _drums, "glow": _glow, "roof": _roof,
       "robot": _robot, "clap": _clap, "type": _type, "disco": _disco, "jump": _jump,
       "piston": _piston, "jack": _jack, "vulcan": _vulcan, "patch": _patch,
       "solder": _solder}
MOVES = {**CALM, **GROOVY, **HOT}
ON_SNARE = {"snap", "clap", "drums"}     # these only make sense on the beat
ACTED = {"robot", "piston", "jack", "rail", "type", "specs", "vulcan"}   # the face is part of it
PEAK = ("jump", "pump", "horns", "roof", "glow", "piston", "drums")     # after a drop

# Everyone can do everything. These come up more often.
TASTE = {
    "claude": ("conduct", "specs", "chin"), "codex": ("type", "solder", "rail"),
    "opencode": ("pump", "type", "patch"), "gemini": ("glow", "float", "vulcan"),
    "devin": ("drums", "solder", "jack"), "cursor-agent": ("disco", "type", "rail"),
    "aider": ("clap", "scope", "snap"), "amp": ("horns", "patch", "pump"),
    "goose": ("twist", "horns", "float"), "ollama": ("horns", "piston", "scope"),
    "chatgpt": ("disco", "lantern", "specs"), "perplexity": ("chin", "count", "specs"),
    "copilot": ("piston", "solder", "lantern"), "grok": ("vulcan", "robot", "glow"),
}

# Where in the music somebody lives. Everybody is in time, not in unison.
FEELS = {"down": lambda b: b,           # deep on the kick
         "up": lambda b: b + 0.5,       # goes down between the beats, pops up on them
         "back": lambda b: b + 1,       # waits for the snare
         "slow": lambda b: b / 2}       # every second beat will do
CROWD = {"up": 2, "back": 1, "slow": 1}     # at most, and OFFBEAT of them together
OFFBEAT = 3

# Eyes and mouth. Empty eyes look around. These are geeks having a good
# time: curious, focused or impressed. Never angry, never silly.
MOODS = {
    "happy": ("", "smile"), "joy": ("smile", "grin"), "lost": ("closed", "smile"),
    "cool": ("flat", "smirk"), "wink": ("wink", "smirk"), "calm": ("dots", "smile"),
    "focus": ("equal", "flat"), "scan": ("scan", "grille"), "nerd": ("glasses", "smile"),
    "geek": ("glasses", "grin"), "curious": ("brow", "o"), "hmm": ("brow", "smirk"),
    "prompt": ("prompt", "flat"), "bits": ("bits", "smile"), "wow": ("big", "o"),
    "nice": ("star", "grin"), "singer": ("closed", "sing"), "whistle": ("", "whistle"),
    "machine": ("", "grille"), "signal": ("smile", "wave"),
}
SHOCK = (("big", "o"), ("star", "grin"), ("glasses", "o"), ("brow", "shout"),
         ("smile", "shout"), ("bits", "o"))

# How each one moves, where they like to be in the beat, the faces they
# make and the one for when they are pleased.
CHARACTER = {
    "claude": ("glide", "back", ("lost", "nerd", "singer", "curious"), "joy"),
    "codex": ("still", "down", ("prompt", "cool", "machine", "focus"), "nice"),
    "opencode": ("deep", "down", ("prompt", "happy", "signal", "focus"), "geek"),
    "gemini": ("glide", "up", ("nice", "joy", "wink", "wow"), "nice"),
    "devin": ("bounce", "down", ("hmm", "whistle", "focus", "bits"), "joy"),
    "cursor-agent": ("neck", "up", ("wink", "whistle", "cool", "prompt"), "wink"),
    "aider": ("still", "back", ("singer", "nerd", "machine", "calm"), "geek"),
    "amp": ("deep", "down", ("signal", "cool", "wow", "joy"), "nice"),
    "goose": ("neck", "up", ("whistle", "curious", "happy", "geek"), "joy"),
    "ollama": ("bounce", "slow", ("calm", "lost", "bits", "signal"), "joy"),
    "chatgpt": ("glide", "slow", ("happy", "geek", "singer", "wow"), "nice"),
    "perplexity": ("neck", "back", ("hmm", "curious", "nerd", "whistle"), "wow"),
    "copilot": ("still", "slow", ("scan", "cool", "bits", "machine"), "geek"),
    "grok": ("bounce", "up", ("hmm", "scan", "wow", "calm"), "wink"),
}

# What geeks shout at a party. Five characters fit between two heads.
QUIPS = ("oh!", "0xFF", "42", "1337", "O(1)", "i++", "sudo", "~/")
TALKS = (("ping", "pong"), ("SYN", "ACK"), ("tick", "tock"), ("0", "1"), ("6*9", "42?"))


def feel(rng, name, others):
    """Where in the beat to dance, so that most stay on it and some do not."""
    used = [f for f in others if f != "down"]
    free = ["down"] + [f for f, most in CROWD.items()
                       if len(used) < OFFBEAT and used.count(f) < most]
    # The first off beat ones are wanted, the rest is a matter of taste.
    keen = 3 if len(used) < 2 else 1
    return rng.choices(free, [(1 if f == "down" else keen) *
                              (3 if f == CHARACTER[name][1] else 1) for f in free])[0]


def quirk(pose, name, b):
    """The same step looks different on everybody."""
    way = CHARACTER[name][0]
    n = nod(b)
    if way == "deep":
        return pose._replace(dip=pose.dip * 1.25)
    if way == "still":              # too cool for big moves
        return pose._replace(dip=pose.dip * 0.6)
    if way == "glide" and not pose.shift:
        return pose._replace(dip=pose.dip * 0.8, shift=4 * swing(b))
    if way == "neck" and not pose.neck:
        return pose._replace(dip=pose.dip - 3*(1-n), neck=5 * (1-n))
    if way == "bounce" and not pose.neck:   # a small one in between
        return pose._replace(dip=pose.dip + 3 * nod(b + 0.5) * (n < 0.01))
    return pose


def mirror(pose):
    """The other way round. Raised fingers change hands too."""
    flip = {"f1": "f4", "f4": "f1", "f3": "f6", "f6": "f3"}
    return pose._replace(
        shift=-pose.shift, look=pose.look and (-pose.look[0], pose.look[1]),
        hands=tuple((-x, y, flip.get(shape, shape)) for x, y, shape in reversed(pose.hands)))


def pick(rng, name, drive, taken):
    """A step that fits the energy and that nobody else is doing."""
    pool = CALM if drive < 0.42 else GROOVY if drive < 0.645 else HOT
    free = [m for m in pool if m not in taken] or list(pool)
    liked = TASTE.get(name, ())
    return rng.choices(free, [3 if m in liked else 1 for m in free])[0]
