# SPDX-License-Identifier: GPL-3.0-or-later
"""Agent arrival and farewell, timed across both displays and the pad matrix."""

from functools import cache
import math

from . import console, lcd, robot
from .splash import _disc, _line

FPS = 15
BOOT = 30
BYE = 21
BLANK = bytes(lcd.ROW_BYTES * lcd.HEIGHT)
_BITS = ((".##.", "#..#", "#..#", "#..#", "#..#", ".##."),
         ("..#.", ".##.", "..#.", "..#.", "..#.", ".###"))


def _assemble(c, f, seed):
    """Falling columns condense into staggered eight-pixel strips."""
    if f >= 19:
        return
    for col in range(32):
        key = (col * 37 + seed) ^ (col * 93 >> 2)
        edge = max(0, min(64, 82 - f * 5 + (key * 13 % 21) - 10))
        for y in range(edge):
            c.buf[y * lcd.ROW_BYTES + col] = 0
        for bit in range(4):
            y = (key + f * (3 + key % 4) - bit * 9) % 94 - 12
            if y + 6 <= edge:
                digit = (key * 7 + bit * 3 + f // 3) % 2
                console.stamp(c, col * 8 + 2, y, _BITS[digit])
        if 0 < edge < 64:
            c.fill_rect(col*8, edge-1, 7, 2)


def _badge(c, f, bye):
    if bye:
        lcd.logo_text(c, "EXIT 0", 23, 14, 6, 5)
    else:
        lcd.logo_text(c, "QUANT PADS", 10, 18, 4, 4)
    for y in (5, 57):
        c.fill_rect(10, y, 236, 1)
        for side in (-1, 1):
            d = (f if bye else BOOT-1-f) * 112 // (16 if bye else BOOT-1)
            c.fill_rect(124 + side*(112-d), y-2, 8, 5)


def _agent(c, f, bye):
    if bye:
        robot.draw(c, "idle", 1 + f/FPS, "wave", f/16, 0, offset=82)
        return
    x = 128
    y = 12 + round(1.5 * math.sin(f * 0.5))
    # Small armoured torso with an inset power light.
    c.fill_rect(x-18, y+36, 37, 14)
    c.fill_rect(x-21, y+39, 43, 9)
    c.fill_rect(x-13, y+38, 27, 10, False)
    c.fill_rect(x-7, y+41, 15, 4)
    for side in (-1, 1):
        hx = x + side * 31
        _line(c, x+side*20, y+40, hx, y+44, 4)
        _disc(c, hx, y+44, 6)
        c.fill_rect(hx-3, y+43, 7, 2, False)
    gesture = "wink" if 22 <= f <= 25 else ""
    robot.head(c, x, y, "idle", 1 + f/FPS, gesture, f/BOOT, 0)
    # Pairs of stars wink in sequence as the last bits settle.
    for side in (-1, 1):
        for i in range(4):
            sx = 128 + side * (78 + i*11)
            sy = 9 + (i*29 + side*8) % 45
            if (f + i*3) % 11 < 5:
                console.stamp(c, sx-3, sy-3, robot.STAR)
            else:
                c.fill_rect(sx, sy, 2, 2)


def _pads(f, bye):
    for i in range(16):
        row, col = divmod(i, 4)
        radius = math.hypot(row-1.5, col-1.5)
        if bye:
            # Drain the cyan scan inwards, in sync with the CRT collapse.
            age = f - (1.5 - abs(col-1.5))*3 - row
            level = max(0, 1 - abs(age-9)/7) * min(1, (BYE-1-f)/4)
            yield (30*level**3, 110*level**2, 125*level)
        elif f < 17:
            age = ((f - (2, 5, 0, 3)[col]) % 10) - row*1.6
            level = max(0, 1 - abs(age-0.5)/3.2)
            yield (30*level**3, 110*level**2, 125*level)
        else:
            pulse = max(0, 1 - abs(f-17-radius*2.7)/3)
            glow = min(1, (BOOT-f)/7)
            yield (glow*(25+90*pulse), glow*(5+120*pulse), glow*(65+60*pulse))


@cache
def frames(bye=False):
    """Pre-render before any audio starts, including for USB reconnects."""
    result = []
    for f in range(BYE if bye else BOOT):
        left, right = lcd.Canvas(), lcd.Canvas()
        if bye and f >= 17:
            # CRT power-down, from a bright slit to a single dot.
            width, height = ((218, 6), (156, 2), (46, 2), (4, 2))[f-17]
            for c in (left, right):
                c.fill_rect(128-width//2, 32-height//2, width, height)
        else:
            _badge(left, f, bye)
            _agent(right, f, bye)
            if not bye:
                _assemble(left, f, 17)
                _assemble(right, f, 73)
        result.append((bytes(left.buf), bytes(right.buf), tuple(_pads(f, bye))))
    return tuple(result)
