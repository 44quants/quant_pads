# Copyright (C) 2025 Krzysztof Suchcicki
# SPDX-License-Identifier: GPL-3.0-or-later

"""Pixel animation for the MK2's 256 x 64 monochrome agent display."""

import math

from . import lcd


def stamp(c, x, y, rows):
    for dy, row in enumerate(rows):
        for dx, dot in enumerate(row):
            if dot == '#':
                c.set(x + dx, y + dy)


def _shell(c, x, y, phase):
    # Type RUN after the prompt, then blink the cursor.
    for i in range(-5, 6):
        c.fill_rect(x - 18 - abs(i), y + i, 3, 2)
    count = min(3, int(phase * 6))
    for j, ch in enumerate("RUN"[:count]):
        for row, bits in enumerate(lcd.LOGO_FONT[ch]):
            for col, bit in enumerate(bits):
                if bit == "1":
                    c.fill_rect(x - 12 + j*11 + col*2, y - 7 + row*2, 2, 2)
    if count < 3 or int(phase * 8) % 2 == 0:
        c.fill_rect(x - 12 + count*11, y + 5, 5, 2)


def _binary(c, x, y, phase):
    # Stagger the streams and clip partial digits at the viewport edges.
    for i in range(8):
        left = x - 23 + i*6
        shift = int(phase * (28 + 7*(i % 3))) + i*5
        for row in range(14):
            digit, line = divmod(row - shift, 7)
            if line >= 5:
                continue
            top = y - 7 + row
            if (digit + i) % 3 == 0:
                if line == 1:
                    c.set(left, top)
                elif line == 4:
                    c.fill_rect(left, top, 4, 1)
                c.fill_rect(left + 1, top, 2, 1)
            elif line in (0, 4):
                c.fill_rect(left, top, 4, 1)
            else:
                c.set(left, top)
                c.set(left + 3, top)


def _merge(c, x, y, phase):
    # Draw the commit graph from left to right, holding the merge at the end.
    end = min(40, int(phase * 50))
    for i in range(end + 1):
        c.fill_rect(x - 20 + i, y + 4, 1, 2)
        if 5 <= i <= 35:
            c.fill_rect(x - 20 + i, y + 4 - min(i - 5, 9, 35 - i), 1, 2)
    for i, dy in ((5, 4), (20, -5), (35, 4)):
        if i <= end:
            c.fill_rect(x - 23 + i, y + dy - 2, 7, 6)
            c.fill_rect(x - 21 + i, y + dy, 3, 2, False)


def _prompt(c, x, y, tick):
    for i in range(-9, 10):
        c.fill_rect(x - 6 - abs(i), y + i, 5, 2)
    if tick % 10 < 7:
        c.fill_rect(x + 2, y + 7, 15, 4)


def _trace(c, x, y, tick):
    # Scroll a small stack of indented source lines.
    for i in range(5):
        row = (tick // 2 + i) % 9
        start = x - 22 + 4 * (row % 3)
        top = y - 11 + i * 5
        c.fill_rect(start, top, 6, 3)
        c.fill_rect(start + 9, top, 10 + row * 7 % 17, 3)


def _scope(c, x, y, phase):
    for i in range(47):
        a = i * 0.28 - phase * 4 * math.pi
        c.fill_rect(x - 23 + i, y + round(7*math.sin(a) + 3*math.sin(2*a)) - 1, 1, 4)


_SEQUENCES = {"shell": _shell, "binary": _binary, "merge": _merge, "scope": _scope}


def draw(c: lcd.Canvas, mode, t, gesture="", phase=0.0, side=0):
    """96-pixel terminal with PCB traces and a moving bus indicator."""
    tick = int(t * 10)
    fill = c.fill_rect
    c.frame_rect(15, 7, 66, 50)
    c.frame_rect(16, 8, 64, 48)
    fill(17, 9, 62, 6)
    for i in range(3):
        fill(20 + i*5, 10, 3, 3, False)
    fill(64, 11, 11, 2, False)
    for i in range(10):
        for y in (2, 57):
            fill(19 + 6*i, y, 4, 5)
    for i in range(5):
        for x in (2, 81):
            y = 16 + 8*i
            fill(x, y, 13, 1)
            fill(x + (tick + i*3) % 10, y-1, 4, 3)
    for i in range(14):
        if (i - tick) % 14 < 4:
            fill(20 + 4*i, 51, 3, 2)

    x, y = 48, 33
    if mode == "active":
        _trace(c, x, y, tick)
    elif mode == "relief" or gesture == "ok":
        for i in range(29):
            fill(x - 16 + i, y + 7 - abs(i - 9), 5, 5)
    elif gesture == "error":
        for i in range(-10, 11):
            for sign in (-1, 1):
                fill(x + i - 2, y + sign*i - 2, 5, 5)
    elif gesture == "locked":
        c.frame_rect(40, 20, 16, 12)
        c.frame_rect(41, 21, 14, 11)
        fill(36, 29, 24, 16)
        fill(46, 33, 4, 8, False)
    elif gesture == "look":
        # Place the crosshair over the corresponding third of the screen.
        x += side * 15
        c.frame_rect(x-7, y-7, 15, 15)
        fill(x-11, y-1, 23, 3)
        fill(x-1, y-11, 3, 23)
    elif gesture in _SEQUENCES:
        _SEQUENCES[gesture](c, x, y, phase)
    elif gesture == "standby":
        fill(25, y, 46, 1)
        fill(25 + tick % 42, y-2, 5, 5)
    else:
        _prompt(c, x, y, tick)


def caption(c, names, mode, gesture, t, font, small):
    """Use spare rows for a caption only on single-agent workspaces."""
    x = 99
    width = lcd.WIDTH - x - 3
    if len(names) > 1:
        rows = min(len(names), 64 // (small.height + 1))
        if rows < len(names):
            names = names[:rows-1] + [f"+{len(names)-rows+1} more"]
        for i, name in enumerate(names):
            c.text(x, (2*i+1)*32//rows - small.height//2,
                   name[:width//(small.width+1)], small)
        return
    state = {"active": "WORKING", "relief": "READY", "idle": "IDLE"}[mode]
    w = (small.width + 1) * len(state) + 7
    c.fill_rect(x, 4, w, small.height + 4)
    c.text(x + 4, 6, state, small, on=False)
    c.fill_rect(x + w + 4, 6 + small.height//2, width - w - 4, 1)
    c.text(x, 31 - font.height//2, names[0][:width//(font.width+1)], font)
    if mode == "active":
        line = "Processing" + "." * (1 + int(t * 2) % 3)
    elif mode == "relief":
        line = "Prompt is yours"
    else:
        line = {
            "shell": "$ ./run",
            "binary": "0b01010001",
            "merge": "git merge",
            "scope": "Signal trace",
            "look": "Input received",
        }.get(gesture, "Ready for input")
    c.text(x, 54 - small.height//2, line[:width//(small.width+1)], small)
