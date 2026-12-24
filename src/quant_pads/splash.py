# SPDX-License-Identifier: GPL-3.0-or-later

"""Two-screen MK2 mode transitions, rendered once before the mixer starts."""

from functools import cache
import math

from . import lcd

FPS = 10
COUNT = 15
DURATION = COUNT / FPS


def _line(c, x, y, u, v, size=2):
    n = max(abs(u - x), abs(v - y), 1)
    for i in range(n + 1):
        c.fill_rect(x + round((u-x)*i/n), y + round((v-y)*i/n), size, size)


def _title(c, mode, f):
    # Fixed baseline keeps the entire name readable on a fast switch.
    hypr = mode in ("audio", "control")
    if hypr:
        lcd.logo_text(c, "HYPR", 82, 2, 4, 2)
        for x in (6, 184):
            c.fill_rect(x, 8, 66, 2)
    sx = {"control": 5, "audio": 7, "jam": 11, "games": 7}[mode]
    width = (6*len(mode) - 1)*sx
    lcd.logo_text(c, mode.upper(), (256-width)//2, 22 if hypr else 6,
                  sx, 4 if hypr else 6)
    for i in range(COUNT):
        x = 9 + i*16
        if i <= f:
            c.fill_rect(x, 56, 14, 5)
        else:
            c.fill_rect(x, 58, 14, 1)


def _control(c, f):
    # Three PCB traces on each side carry packets to a rotating wireframe.
    for side in (-1, 1):
        for i in (-1, 0, 1):
            y = 31 + 19*i
            x = 128 + side*50
            _line(c, x, y-10*i, x+side*10, y)
            _line(c, x+side*10, y, x+side*65, y)
            c.frame_rect(x+side*69-3, y-3, 7, 8)
            c.fill_rect(x+side*(64-(f*4+i*17)%51)-4, y-2, 9, 6)
    points = []
    a = f * math.pi / 29 + 0.3
    for i in range(8):
        x, y, z = (1 if i & bit else -1 for bit in (1, 2, 4))
        u = x*math.cos(a) - z*math.sin(a)
        v = x*math.sin(a) + z*math.cos(a)
        points.append((127 + round(22*u), 31 + round(17*y + 8*v)))
        for bit in (1, 2, 4):
            if i & bit:
                _line(c, *points[i], *points[i-bit])


def _audio(c, f):
    # Stereo scope with a dotted graticule and segmented level meters.
    for x in range(32, 225, 8):
        for y in range(8, 64, 8):
            c.set(x, y)
    for channel in range(2):
        level = 0.7 + 0.3*math.sin(f*0.7 + channel)
        for i in range(round(14*level)):
            c.fill_rect(5 + channel*233, 57 - 4*i, 13, 3)
        for x in range(26, 229):
            a = x * 0.088 - f*0.52 + channel*1.6
            y = 16 + channel*31 + round(level*(9*math.sin(a) + 3*math.sin(3*a)))
            if x > 26:
                _line(c, x-1, prev, x, y)
            prev = y


def _jam(c, f):
    # Pad hit and the corresponding decaying impulse on a scrolling scope.
    for i in range(16):
        x, y = 5 + 15*(i%4), 3 + 15*(i//4)
        c.frame_rect(x, y, 12, 12)
        age = f - (i*7 % 16)
        if 0 <= age < 3:
            d = age*2
            c.fill_rect(x+d, y+d, 12-2*d, 12-2*d)
    for x in range(74, 251):
        d = (x + f*9) % 54
        y = 31 + round(30 * math.exp(-d/17) * math.sin(d*0.52))
        if x > 74:
            _line(c, x-1, prev, x, y)
        prev = y
        if d == 0:
            c.fill_rect(x, 3, 2, 5)
            c.fill_rect(x, 56, 2, 5)


def _games(c, f):
    # Fly through a perspective grid, banking around a fixed reticle.
    x = 128 + round(28 * math.sin(f*0.32))
    for u in range(0, 257, 32):
        for v in (0, 63):
            _line(c, x, 32, u, v, 1)
    for i in range(7):
        scale = ((i + f/5) % 7 / 7)**2
        w, h = round(256*scale), round(64*scale)
        if h > 4:
            c.frame_rect(round(x*(1-scale)), 32-h//2, w, h)
    c.fill_rect(x-18, 26, 37, 13, False)
    c.fill_rect(x-8, 31, 17, 2)
    c.fill_rect(x-1, 27, 3, 10)


SCENES = {"control": _control, "audio": _audio, "jam": _jam, "games": _games}


@cache
def prepare():
    """240 KiB of immutable frame data. No rasterization during playback."""
    frames = {}
    for mode, scene in SCENES.items():
        pairs = []
        for f in range(COUNT):
            left, right = lcd.Canvas(), lcd.Canvas()
            _title(left, mode, f)
            scene(right, f)
            pairs.append((bytes(left.buf), bytes(right.buf)))
        frames[mode] = tuple(pairs)
    return frames
