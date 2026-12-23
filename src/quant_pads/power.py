# SPDX-License-Identifier: GPL-3.0-or-later
"""Agent arrival and farewell, timed across both displays and the pad matrix."""

from functools import cache
import math

from . import lcd, robot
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
                robot.stamp(c, col * 8 + 2, y, _BITS[digit])
        if 0 < edge < 64:
            c.fill_rect(col*8, edge-1, 7, 2)


def _badge(c, f, bye):
    if bye:
        lcd.logo_text(c, "BYE", 66, 13, 7, 5)
        for side in (-1, 1):
            x = 128 + side * 88
            y = 31 + round(3 * math.sin(f*0.65 + side))
            for row, bits in enumerate(robot.HEART):
                for i, dot in enumerate(bits):
                    if dot == "#":
                        c.fill_rect(x - 13 + 2*i, y - 10 + 2*row, 2, 2)
    else:
        lcd.logo_text(c, "QUANT PADS", 6, 17, 4, 4)
    for y in (6, 56):
        for side in (-1, 1):
            for i in range(3):
                x = 128 + side * (9 + i * 9)
                c.fill_rect(x-2, y-1, 5, 4)
            x = 15 if side < 0 else 163
            c.fill_rect(x, y, 78, 1)
            c.fill_rect(x + (f*5 if side > 0 else -f*5) % 70, y-1, 8, 3)


def _wave(c, f, x, y):
    """Pivot the forearm about the elbow, with a second hinge at the wrist."""
    swing = math.sin(f * math.pi / 4)
    elbow = (x + 45, y + 42)
    wrist = (x + 63 + round(7*swing), y + 25 + round(2*swing))
    for a, b in (((x+17, y+39), elbow), (elbow, wrist)):
        _line(c, a[0]-2, a[1]-2, b[0]-2, b[1]-2, 5)
    _disc(c, *elbow, 5)
    _disc(c, *elbow, 2, False)
    angle = swing * 0.62

    def point(dx, dy):
        return (wrist[0] + round(dx*math.cos(angle) - dy*math.sin(angle)),
                wrist[1] + round(dx*math.sin(angle) + dy*math.cos(angle)))

    _disc(c, *point(0, -6), 8)
    for i in (-1, 0, 1):
        a, b = point(i*5, -9), point(i*7, -21 + abs(i)*3)
        _line(c, a[0]-2, a[1]-2, b[0]-2, b[1]-2, 5)
        _disc(c, *b, 2)
    _line(c, *point(-6, -6), *point(-13, -12), 5)
    _disc(c, *point(0, -6), 3, False)
    _disc(c, *point(0, -6), 1)


def _agent(c, f, bye):
    x = 108 if bye else 128
    y = 12 + round(1.5 * math.sin(f * 0.5))
    # Small armoured torso with an inset power light.
    c.fill_rect(x-18, y+36, 37, 14)
    c.fill_rect(x-21, y+39, 43, 9)
    c.fill_rect(x-13, y+38, 27, 10, False)
    c.fill_rect(x-7, y+41, 15, 4)
    for side in (-1, 1):
        if bye and side == 1:
            _wave(c, f, x, y)
            continue
        hx = x + side * 31
        _line(c, x+side*20, y+40, hx, y+44, 4)
        _disc(c, hx, y+44, 6)
        c.fill_rect(hx-3, y+43, 7, 2, False)
    gesture = "wink" if (bye and 9 <= f <= 14) or (not bye and 22 <= f <= 25) else ""
    robot.head(c, x, y, "idle", 1 + f/FPS, gesture, f/BOOT, 2 if bye else 0)
    # Pairs of stars wink in sequence as the last bits settle.
    for side in (-1, 1):
        for i in range(4):
            sx = 128 + side * (78 + i*11)
            sy = 9 + (i*29 + side*8) % 45
            if (f + i*3) % 11 < 5:
                robot.stamp(c, sx-3, sy-3, robot.STAR)
            else:
                c.fill_rect(sx, sy, 2, 2)


def _pads(f, bye):
    for i in range(16):
        row, col = divmod(i, 4)
        radius = math.hypot(row-1.5, col-1.5)
        if bye:
            # Heartbeat, then pull the light back into the centre.
            lit = ("1001", "1111", "1111", "0110")[row][col] == "1"
            level = (0.65 + 0.35*math.cos(f*math.pi/4)) if lit else 0.04
            level *= max(0, min(1, (22 - f - 2*radius)/5))
            yield (110*level, 5*level, 30*level)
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
