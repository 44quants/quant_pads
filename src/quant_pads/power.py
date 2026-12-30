# Copyright (C) 2026 Krzysztof Suchcicki
# SPDX-License-Identifier: AGPL-3.0-or-later

"""Agent arrival and farewell, timed across both displays and the pad matrix."""

from functools import cache
import math

from . import console, lcd, robot
from .splash import _disc, _line

FPS = 15
BOOT = 30
BYE = 31
# Arrival beats, shared by both screens and the pads.
WAKE = 15     # the visor scan opens into two eyes
SHOCK = 17    # a ring leaves the helmet and starts the meters
SHADES = 23   # sunglasses land
# Farewell beats.
EXIT = 9      # LOGOUT tears into EXIT 0
DISSOLVE = 17 # the wave ends and both screens turn back into bits
COLLAPSE = 27 # CRT power-down
_KEYS = (12, 9, 14, 7, 10, 5)  # pads struck while LOGOUT is typed
BLANK = bytes(lcd.ROW_BYTES * lcd.HEIGHT)
_BITS = ((".##.", "#..#", "#..#", "#..#", "#..#", ".##."),
         ("..#.", ".##.", "..#.", "..#.", "..#.", ".###"))


def _assemble(c, f, seed):
    """Falling columns condense into staggered eight-pixel strips."""
    if f >= 16:
        return
    for col in range(32):
        key = (col * 37 + seed) ^ (col * 93 >> 2)
        edge = max(0, min(64, 82 - f * 6 + (key * 13 % 21) - 10))
        for y in range(edge):
            c.buf[y * lcd.ROW_BYTES + col] = 0
        for bit in range(4):
            y = (key + f * (3 + key % 4) - bit * 9) % 94 - 12
            if y + 6 <= edge:
                digit = (key * 7 + bit * 3 + f // 3) % 2
                console.stamp(c, col * 8 + 2, y, _BITS[digit])
        if 0 < edge < 64:
            c.fill_rect(col*8, edge-1, 7, 2)


def _dissolve(c, f, seed):
    """The arrival in reverse: columns erode downwards as bits fly up."""
    if f < DISSOLVE:
        return
    for col in range(32):
        key = (col * 37 + seed) ^ (col * 93 >> 2)
        edge = max(0, min(64, (f-DISSOLVE)*9 - 8 + key * 13 % 21))
        for y in range(edge):
            c.buf[y * lcd.ROW_BYTES + col] = 0
        for bit in range(4):
            y = (key - f * (4 + key % 4) + bit * 9) % 94 - 12
            if y + 6 <= edge:
                digit = (key * 7 + bit * 3 + f // 3) % 2
                console.stamp(c, col * 8 + 2, y, _BITS[digit])
        if 0 < edge < 64:
            c.fill_rect(col*8, edge, 7, 2)


def _tear(c, f):
    """Slide bands of the title sideways while the text changes."""
    if not EXIT-1 <= f <= EXIT+2:
        return
    reach = (10, 26, 14, 5)[f-EXIT+1]
    for band in range(12, 52, 5):
        shift = round(reach * math.sin(band*2.3 + f*1.9))
        for y in range(band, band+5):
            base = y * lcd.ROW_BYTES
            row = int.from_bytes(c.buf[base:base+lcd.ROW_BYTES], "big")
            row = row >> shift if shift >= 0 else row << -shift
            c.buf[base:base+lcd.ROW_BYTES] = (
                row & (1 << lcd.WIDTH) - 1).to_bytes(lcd.ROW_BYTES, "big")


def _badge(c, f, bye):
    if bye and f < EXIT:
        # A shell prompt, one letter per frame, with a block cursor.
        for i in range(14):
            c.fill_rect(12 + min(i, 13-i)*2, 18 + i*2, 5, 2)
        typed = "LOGOUT"[:f]
        lcd.logo_text(c, typed, 42, 18, 5, 4)
        if f != EXIT-2:
            c.fill_rect(42 + 30*len(typed), 18, 20, 28)
    elif bye:
        lcd.logo_text(c, "EXIT 0", 23, 14, 6, 5)
    else:
        lcd.logo_text(c, "QUANT PADS", 10, 18, 4, 4)
    for y in (5, 57):
        c.fill_rect(10, y, 236, 1)
        for side in (-1, 1):
            d = (min(f, 16) if bye else BOOT-1-f) * 112 // (16 if bye else BOOT-1)
            c.fill_rect(124 + side*(112-d), y-2, 8, 5)


def _agent(c, f, bye):
    if bye:
        robot.draw(c, "idle", 1 + f/FPS, "wave", min(1, f/16), 0, offset=82)
        _dissolve(c, f, 73)
        # The sunglasses hang in mid-air for a moment, then drop.
        y = 19 + round(math.sin(2 * (1 + min(f, DISSOLVE-1)/FPS)))
        if f >= COLLAPSE-4:
            y = (21, 27, 37, 48)[f-COLLAPSE+4]
        if f >= DISSOLVE:
            c.fill_rect(103, y-3, 51, 18, False)
        robot.sunglasses(c, 128, y)
        return
    x = 128
    y = 12 + round(1.5 * math.sin(f * 0.5))
    if f >= SHADES:
        # The landing knocks the head down before it springs back.
        y = 12 + (3, 1, -1)[f-SHADES] if f < SHADES+3 else 12
    _shockwave(c, x, 30, f)
    _meters(c, x, f)
    # Small armoured torso with a power light that charges during the scan.
    c.fill_rect(x-18, y+36, 37, 14)
    c.fill_rect(x-21, y+39, 43, 9)
    c.fill_rect(x-13, y+38, 27, 10, False)
    charge = min(10, f * 10 // WAKE)
    c.fill_rect(x-charge, y+41, 2*charge+1, 4)
    for side in (-1, 1):
        hx = x + side * 31
        _line(c, x+side*20, y+40, hx, y+44, 4)
        _disc(c, hx, y+44, 6)
        c.fill_rect(hx-3, y+43, 7, 2, False)
    robot.head(c, x, y, "idle", 1 + f/FPS)
    if f < WAKE + 2:
        _visor(c, x, y + 14, f)
    drop = SHADES - f
    if drop < 4:
        robot.sunglasses(c, x, y + 7 - max(0, drop) * 11)
    if 0 <= f - SHADES - 1 < 4:
        # A glint flares off the frame, clear of the white helmet.
        size = (3, 6, 4, 2)[f-SHADES-1]
        gx, gy = x + 37, y + 1
        c.fill_rect(gx-size, gy, 2*size+1, 1)
        c.fill_rect(gx, gy-size, 1, 2*size+1)
        _disc(c, gx, gy, size//3)


def _visor(c, x, y, f):
    """Sweep a dark visor, then open both eyes together."""
    if f < WAKE:
        c.fill_rect(x-24, y-6, 49, 13, False)
        at = x + round(17 * math.sin((f-9) * 1.1))
        c.fill_rect(x-22, y, 45, 1)
        c.fill_rect(at-5, y-2, 11, 5)
        return
    shut = 5 - 3*(f-WAKE)
    for top in (y-6, y+7-shut):
        c.fill_rect(x-24, top, 49, shut, False)


def _radius(f):
    return 38 + (f-SHOCK) * 22


def _shockwave(c, x, y, f):
    if f < SHOCK:
        return
    # A solid front with a thin echo, clipped by the panel edges.
    for radius, width in ((_radius(f), 4), (_radius(f)-11, 1)):
        for row in range(lcd.HEIGHT):
            if radius > abs(row-y):
                dx = round(math.sqrt(radius**2 - (row-y)**2))
                c.fill_rect(x+dx-width, row, width, 1)
                c.fill_rect(x-dx, row, width, 1)


def _meters(c, x, f):
    """Mirrored level meters start as the ring passes them."""
    for i in range(7):
        dx = 50 + i*11
        if f < SHOCK or _radius(f) < dx + 12:
            continue
        level = 4.5 + 2.5*math.sin(f*0.9 - i*1.1) + 1.5*math.sin(f*1.7 + i*2.3)
        level += max(0, 4 - abs(f - SHADES - i*0.4) * 1.5)
        for n in range(max(1, min(11, round(level)))):
            for left in (x+dx, x-dx-7):
                c.fill_rect(left, 58 - n*5, 8, 3)


def _gleam(c, f):
    """Carry the ring over the title as a slanted inverted band."""
    if f < SHOCK + 4:
        return
    edge = 256 - (f-SHOCK-4) * 38
    for row in range(14, 50):
        for x in range(max(0, edge-row//2), min(lcd.WIDTH, edge-row//2+30)):
            c.buf[row*lcd.ROW_BYTES + (x >> 3)] ^= 0x80 >> (x & 7)


def _pads(f, bye):
    for i in range(16):
        row, col = divmod(i, 4)
        radius = math.hypot(row-1.5, col-1.5)
        if bye:
            if f < EXIT:
                # Every typed letter hits a pad and leaves a short trail.
                hit = _KEYS.index(i) + 1 if i in _KEYS else BYE
                level = max(0.2, 1 - (f-hit)/4 if f >= hit else 0)
            elif f < DISSOLVE:
                level = max(0.2, 1 - abs(f-EXIT-radius*2)/2.5)
            elif f < COLLAPSE:
                # Bits stream up each column with the ones on screen.
                age = (f - DISSOLVE + (2, 5, 0, 3)[col]) % 7 - (3-row)*1.6
                level = max(0.08, 1 - abs(age-0.5)/2.5)
            else:
                # Close on the four center pads with the CRT dot.
                level = max(0, (1, 0.8, 0.5, 0)[f-COLLAPSE]
                            - max(0, radius-0.8)*(f-COLLAPSE+1)*0.4)
            yield (30*level**3, 110*level**2, 125*level)
        elif f < SHOCK:
            age = ((f - (2, 5, 0, 3)[col]) % 10) - row*1.6
            level = max(0, 1 - abs(age-0.5)/3.2)
            yield (30*level**3, 110*level**2, 125*level)
        else:
            # One ripple for the ring, a quicker one when the shades land.
            pulse = max(0, 1 - abs(f-SHOCK-radius*2.7)/3,
                        1 - abs(f-SHADES-radius*1.5)/2)
            glow = min(1, (BOOT-f)/7)
            yield (glow*(25+90*pulse), glow*(5+120*pulse), glow*(65+60*pulse))


@cache
def frames(bye=False):
    """Pre-render before any audio starts, including for USB reconnects."""
    result = []
    for f in range(BYE if bye else BOOT):
        left, right = lcd.Canvas(), lcd.Canvas()
        if bye and f >= COLLAPSE:
            # CRT power-down, from a bright slit to a single dot.
            width, height = ((218, 6), (156, 2), (46, 2), (4, 2))[f-COLLAPSE]
            for c in (left, right):
                c.fill_rect(128-width//2, 32-height//2, width, height)
        else:
            _badge(left, f, bye)
            _agent(right, f, bye)
            if bye:
                _tear(left, f)
                _dissolve(left, f, 17)
            else:
                _gleam(left, f)
                _assemble(left, f, 17)
                _assemble(right, f, 73)
        result.append((bytes(left.buf), bytes(right.buf), tuple(_pads(f, bye))))
    return tuple(result)
