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


HEART = ("..###...###..", ".#####.#####.", "#############", "#############",
         ".###########.", "..#########..", "...#######...", "....#####....",
         ".....###.....", "......#......")
STAR = ("...#...", "...#...", "..###..", "#######", "..###..", "...#...", "...#...")
ZED = ("######", "######", "...##.", "..##..", ".##...", "######", "######")


def smiling_eye(c, x, y):
    for i in range(-6, 7):
        c.fill_rect(x + i, y - 2 + abs(i) * 2 // 3, 1, 3)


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
    # Stagger the streams and clip partial digits at both visor edges.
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


_VISORS = {"shell": _shell, "binary": _binary, "merge": _merge}


def draw(c: lcd.Canvas, mode, t, gesture, phase, gaze, *, offset=0):
    """Draw the robot at a desk starting at offset. Phase runs from 0 to 1."""
    fill = c.fill_rect
    active = mode == "active"
    cheer = mode == "relief"
    looking = gesture == "look"
    asleep = gesture == "doze"
    tick = int(t * 10)
    # Head follows the keystrokes with a smaller, slower bounce.
    center = offset + 46
    x = center + (gaze if looking else 0)
    y = 12 + round(math.sin(t * (8 if active else 2)))
    if cheer:
        y = 13 - round(4 * abs(math.sin(phase * math.pi * 3)) * (1 - phase))
    elif asleep:
        y += round(4 * math.sin(math.pi * phase))
    elif looking:
        y += 2

    head(c, x, y, mode, t, gesture, phase, gaze)

    # Keyboard, space bar and two little three-fingered mitts.
    fill(offset + 12, 53, 69, 9)
    fill(offset + 10, 56, 73, 5)
    for i in range(11):
        fill(offset + 15 + i * 6, 55, 3, 2, False)
        if i < 3 or i > 7:
            fill(offset + 15 + i * 6, 58, 3, 2, False)
    fill(offset + 33, 58, 27, 2, False)
    for side in (-1, 1):
        hand = center + side * 21
        hy = 48
        reach = 0
        sway = 0
        if active or (gesture == "shell" and phase < 0.55):
            beat = (tick + side) % 4
            hy += (3, 0, -4, 0)[beat]
            hand += (tick // 4 % 3 - 1) * 4
            if beat == 0:
                stamp(c, offset + (3 if side < 0 else 83), 44, STAR)
        elif cheer:
            lift = min(1, phase * 7, (1 - phase) * 6)
            hand += side * round(17 * lift)
            hy -= round((18 + 4 * math.sin(phase * 24)) * lift)
        elif gesture == "wave" and side == 1:
            # Slide clear of the cheek before lifting the same little mitt.
            lift = min(1, phase * 4, (1 - phase) * 4)
            sway = math.sin((phase - 0.25) * 6 * math.pi) * lift
            hand += round(27 * min(1, lift * 1.45) + 2 * sway)
            hy -= round(17 * lift**2)
            reach = round(4 * lift)
        fill(hand - 8, hy - 1, 17, 10, False)
        fill(hand - 7, hy + 2, 15, 5)
        for i in (-5, 0, 5):
            fill(hand + i - 1, hy, 3, 8)
            fill(hand + i - 2, hy + 5, 1, 3, False)
            for dy in range(1, reach + 1):
                fill(hand + i - 1 + round(sway * dy / 2), hy - dy, 3, 1)


def head(c, x, y, mode, t, gesture="", phase=0.0, gaze=0):
    """Helmet and expression shared by the desktop and mode splashes."""
    fill = c.fill_rect

    def rounded(x, y, w, h, on=True):
        fill(x + 4, y, w - 8, 1, on)
        fill(x + 2, y + 1, w - 4, 1, on)
        fill(x + 1, y + 2, w - 2, 2, on)
        fill(x, y + 4, w, h - 8, on)
        fill(x + 1, y + h - 4, w - 2, 2, on)
        fill(x + 2, y + h - 2, w - 4, 1, on)
        fill(x + 4, y + h - 1, w - 8, 1, on)

    active = mode == "active"
    cheer = mode == "relief"
    looking = gesture == "look"
    asleep = gesture == "doze"
    tick = int(t * 10)
    # Spring aerial and headphones.
    tip = x + round(3 * math.sin(t * (7 if active else 2)))
    for i in range(6):
        fill(x - 1 + round((tip - x) * i / 5), y - i - 1, 3, 1)
    fill(tip - 3, y - 9, 7, 4)
    fill(tip - 2, y - 10, 5, 6)
    if active and tick % 4 < 2:
        fill(tip - 1, y - 8, 3, 2, False)
    for side in (-1, 1):
        ear = x + side * 33
        fill(ear - 2, y + 10, 5, 15)
        fill(ear - 3, y + 12, 7, 11)
        for i in range(3):
            fill(ear - 1, y + 13 + 3*i, 3, 1, False)
    rounded(x - 29, y, 59, 35)
    rounded(x - 26, y + 4, 53, 27, False)
    # Visor, cheeks and a tiny mouth.
    if gesture in _VISORS and phase >= 0.9:
        gesture = "grin"
    for side in (-1, 1):
        for i in (-2, 1):
            fill(x + side * 20 + i, y + 23, 2, 3)
    if active or looking or asleep:
        fill(x - 2, y + 21, 5, 6)
        fill(x - 1, y + 22, 3, 4, False)
    else:
        fill(x - 4, y + 24, 9, 2)
        for side in (-1, 1):
            fill(x + 5 * side - 1, y + 22, 3, 3)
        if cheer or gesture == "grin":
            fill(x - 3, y + 22, 7, 6)

    if gesture in _VISORS:
        _VISORS[gesture](c, x, y + 13, phase / 0.9)
        return

    shades = gesture == "shades"
    for side in (-1, 1):
        ex, ey = x + side * 12, y + 14
        if gesture == "bonk":
            for i in range(-5, 6):
                fill(ex + i, ey + i - 1, 2, 3)
                fill(ex + i, ey - i - 1, 2, 3)
        elif cheer or gesture == "grin" or (gesture == "wink" and side == 1):
            smiling_eye(c, ex, ey)
        elif asleep or (t % 3.7 < 0.14 and not looking):
            fill(ex - 6, ey + 2, 13, 2)
        else:
            rounded(ex - 7, ey - 6, 15, 13)
            dx = gaze
            if active:
                dx = (-3, 0, 3, 0)[tick // 3 % 4]
            px = ex + dx
            py = ey + (2 if looking or active else 0)
            fill(px - 3, py - 3, 7, 7, False)
            fill(px - 2, py - 2, 2, 2)
    if shades:
        # Drop the sunglasses, hold, then pop them back up.
        sy = y + 7 - round(17 * max(0, 1 - min(phase, 1 - phase) * 6))
        fill(x - 25, sy, 51, 3)
        for lens in (x - 22, x + 3):
            rounded(lens, sy, 20, 15)
            rounded(lens + 2, sy + 2, 16, 11, False)
            for i in range(6):
                fill(lens + 9 - i, sy + 4 + i, 2, 1)
                fill(lens + 13 - i, sy + 4 + i, 1, 1)

    if asleep:
        for i in range(2):
            drift = (phase * 2 + i * 0.5) % 1
            stamp(c, x + 30 + round(drift * 11), 16 - round(drift * 15), ZED)
    elif cheer or gesture in ("grin", "wink", "shades"):
        for i, sx in enumerate((3, 14, 72, 84)):
            if (tick // 2 + i) % 3:
                stamp(c, x - 46 + sx, 3 + (i * 13 + int(phase * 23)) % 15, STAR)
    elif active:
        # One bead of sweat goes flying every few seconds.
        step = tick % 37
        if step < 9:
            dx = x + 30 + step * 2
            dy = 16 - step * 3 + step * step // 2
            fill(dx, dy, 3, 5)
            fill(dx - 1, dy + 2, 5, 2)
        for i in range(3):
            fill(x - 43 + 3*i, 11 - i*3, 2, 4)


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
        lines = ("Think in diffs", "Follow the stack", "Keep it Unix", "Find the signal")
        line = lines[int(t // 7) % len(lines)]
    elif mode == "relief":
        line = "Prompt is yours"
    else:
        line = {
            "shell": "$ ./run",
            "binary": "Fluent in bits",
            "merge": "Meet on main",
            "wink": "Nice shortcut",
            "shades": "Dark mode on",
            "doze": "$ sleep 3",
            "look": "Input received",
        }.get(gesture, "Ready for input")
    c.text(x, 54 - small.height//2, line[:width//(small.width+1)], small)
