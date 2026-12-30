# Copyright (C) 2026 Krzysztof Suchcicki
# SPDX-License-Identifier: AGPL-3.0-or-later

"""Pixel animation for the MK2's 256 x 64 monochrome agent display."""

from functools import partial
import math
import textwrap
from typing import NamedTuple

from . import activity, console, lcd, personas, ui


STAR = ("...#...", "...#...", "..###..", "#######", "..###..", "...#...", "...#...")
ZED = ("######", "######", "...##.", "..##..", ".##...", "######", "######")


def smiling_eye(c, x, y):
    for i in range(-6, 7):
        c.fill_rect(x + i, y - 2 + abs(i) * 2 // 3, 1, 3)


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


def _scope(c, x, y, phase):
    for i in range(47):
        a = i * 0.28 - phase * 4 * math.pi
        c.fill_rect(x - 23 + i, y + round(5*math.sin(a)) - 1, 1, 3)


_VISORS = {"shell": console.shell, "binary": _binary, "scope": _scope}


def draw(c: lcd.Canvas, mode, t, gesture, phase, gaze, *, gaze_y=0, offset=0,
         agent=""):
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
        y = max(10, y + gaze_y)  # keep the antenna on screen

    head(c, x, y, mode, t, gesture, phase, gaze, gaze_y, agent)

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
                console.stamp(c, offset + (3 if side < 0 else 83), 44, STAR)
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


def _rounded(c, x, y, w, h, on=True):
    fill = c.fill_rect
    fill(x + 4, y, w - 8, 1, on)
    fill(x + 2, y + 1, w - 4, 1, on)
    fill(x + 1, y + 2, w - 2, 2, on)
    fill(x, y + 4, w, h - 8, on)
    fill(x + 1, y + h - 4, w - 2, 2, on)
    fill(x + 2, y + h - 2, w - 4, 1, on)
    fill(x + 4, y + h - 1, w - 8, 1, on)


def sunglasses(c, x, y):
    c.fill_rect(x - 25, y, 51, 3)
    for lens in (x - 22, x + 3):
        _rounded(c, lens, y, 20, 15)
        _rounded(c, lens + 2, y + 2, 16, 11, False)
        for i in range(6):
            c.fill_rect(lens + 9 - i, y + 4 + i, 2, 1)
            c.fill_rect(lens + 13 - i, y + 4 + i, 1, 1)


def head(c, x, y, mode, t, gesture="", phase=0.0, gaze=0, gaze_y=0,
         agent=""):
    """Helmet and expression shared by the desktop and mode splashes."""
    helmet(c, x, y, t, mode == "active", agent)
    _face(c, x, y, mode, t, gesture, phase, gaze, gaze_y)


def helmet(c, x, y, t, active, agent=""):
    """Everything that tells one agent from another, without a face."""
    fill = c.fill_rect
    rounded = partial(_rounded, c)
    tick = int(t * 10)
    persona = personas.PERSONAS.get(agent)
    if persona is None:
        # Spring aerial.
        tip = x + round(3 * math.sin(t * (7 if active else 2)))
        for i in range(6):
            fill(x - 1 + round((tip - x) * i / 5), y - i - 1, 3, 1)
        fill(tip - 3, y - 9, 7, 4)
        fill(tip - 2, y - 10, 5, 6)
        if active and tick % 4 < 2:
            fill(tip - 1, y - 8, 3, 2, False)
    if persona is None or persona.ears is None:
        # Headphones.
        for side in (-1, 1):
            ear = x + side * 33
            fill(ear - 2, y + 10, 5, 15)
            fill(ear - 3, y + 12, 7, 11)
            for i in range(3):
                fill(ear - 1, y + 13 + 3*i, 3, 1, False)
    if persona and persona.square:
        fill(x - 29, y + 1, 59, 33)
        fill(x - 28, y, 57, 35)
        fill(x - 26, y + 4, 53, 27, False)
    else:
        rounded(x - 29, y, 59, 35)
        rounded(x - 26, y + 4, 53, 27, False)
    if persona:
        personas.draw(c, persona, x, y, t, active)


def _face(c, x, y, mode, t, gesture, phase, gaze, gaze_y):
    fill = c.fill_rect
    rounded = partial(_rounded, c)
    active = mode == "active"
    cheer = mode == "relief"
    looking = gesture == "look"
    asleep = gesture == "doze"
    tick = int(t * 10)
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
            py = ey + (2 if active else gaze_y)
            fill(px - 3, py - 3, 7, 7, False)
            fill(px - 2, py - 2, 2, 2)
    if shades:
        # Drop the sunglasses, hold, then pop them back up.
        sy = y + 7 - round(17 * max(0, 1 - min(phase, 1 - phase) * 6))
        sunglasses(c, x, sy)

    if asleep:
        for i in range(2):
            drift = (phase * 2 + i * 0.5) % 1
            console.stamp(c, x + 30 + round(drift * 11), 16 - round(drift * 15), ZED)
    elif cheer or gesture in ("grin", "wink", "shades"):
        for i, sx in enumerate((3, 14, 72, 84)):
            if (tick // 2 + i) % 3:
                console.stamp(c, x - 46 + sx, 3 + (i * 13 + int(phase * 23)) % 15, STAR)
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


LINE_SECS = 4       # each line an agent says on a shared workspace
ROSTER_W = lcd.WIDTH - 102

# 17 cells at the MK2's 8px font. Keep the quips distinct from real commands.
WORK_LINES = (
    "Think in hex",
    "Mind the stack",
    "Bits in flight",
    "In the bitstream",
    "Warm cache club",
    "Zero-based hero",
    "Follow the bytes",
    "No place like ~",
    "Keep it Unix",
    "In the zone 0x2A",
    "One bit at a time",
    "Shift happens",
)


class Row(NamedTuple):
    """One agent of a shared workspace."""

    name: str
    status: str             # its timer while it works, else a word
    lit: bool = False       # a solid bar: it works or has just finished
    shown: bool = False     # the robot on show is this agent
    title: str = ""
    line: int = 0           # the part of a long title on show


def title_lines(title, count, small):
    """The parts of a session name, when `count` rows leave space for one."""
    if count > 3:
        return []
    return textwrap.wrap(lcd.display_text(title), (ROSTER_W - 8)//(small.width + 1))


def roster(c, rows, small):
    """Who works, for how long and on what, next to who is free."""
    x, width, step = 99, ROSTER_W, small.width + 1
    inner = width - 8
    count = min(len(rows), 64 // step)
    if count < len(rows):
        # Never hide the ones that work.
        rows = sorted(rows, key=lambda row: not row.lit)
        rows = rows[:count-1] + [Row(f"+{len(rows)-count+1} more", "")]
    # The glyphs leave their top row blank. Pad the ink, not the cell, or the
    # bar looks cut off below the text.
    ink = small.height - 1
    titled = count <= 3
    # Under a bar follow a gap of pad + 1 and the session name.
    pad = min(3, (64//count - 2*ink - 2)//3 if titled else (64//count - ink)//2)
    bar = ink + 2*pad
    for i, row in enumerate(rows):
        mid = (2*i+1)*32//count
        lines = title_lines(row.title, count, small)
        top = mid - (bar + (pad + 1 + ink if lines else 0))//2
        if row.lit:
            c.fill_rect(x+1, top, width-2, bar)
            c.fill_rect(x, top+1, width, bar-2)
        if row.shown:
            # A speech bubble's tail ties the robot to its row.
            for dx in range(3):
                c.fill_rect(x-1-dx, top + bar//2 - 2 + dx, 1, 5 - 2*dx)
        y = top + pad - 1
        room = inner - (len(row.status)*step + step//2 if row.status else 0)
        ui.label(c, x+4, y, room, row.name, small, on=not row.lit)
        ui.label(c, x+4, y, inner, row.status, small, "right", on=not row.lit)
        if lines:
            c.text(x+4, top + bar + pad, lines[row.line % len(lines)], small)


def caption(c, name, mode, gesture, t, font, small, agent="", elapsed=None, says=()):
    """Status, name and a line for one agent. `says` are up to two rows shown
    instead of the usual lines."""
    x = 99
    width = lcd.WIDTH - x - 3
    state = {"active": "WORKING", "relief": "READY", "idle": "IDLE"}[mode]
    w = (small.width + 1) * len(state) + 7
    c.fill_rect(x, 4, w, small.height + 4)
    c.text(x + 4, 6, state, small, on=False)
    left, right, mid = x + w + 4, x + width, 6 + small.height//2
    c.text(x, 31 - font.height//2, name[:width//(font.width+1)], font)
    if elapsed is None:
        c.fill_rect(left, mid, right - left, 1)
    else:
        # The timer sits in the middle of the rule.
        timer = activity.stopwatch(elapsed)
        tw = (small.width + 1) * len(timer) - 1
        tx = left + (right - left - tw)//2
        c.fill_rect(left, mid, tx - 4 - left, 1)
        c.fill_rect(tx + tw + 4, mid, right - tx - tw - 4, 1)
        c.text(tx, 6, timer, small)
    if says:
        # One row sits where the usual lines do, two fill the space around it.
        rows = (54,) if len(says) == 1 else (48, 58)
        for mid, row in zip(rows, says):
            c.text(x, mid - small.height//2, row, small)
        return
    persona = personas.PERSONAS.get(agent)
    if mode == "active":
        lines = persona.work if persona else WORK_LINES
        line = lines[int(t // 6) % len(lines)]
    elif mode == "relief":
        line = persona.done if persona else "Prompt is yours"
    else:
        idle = persona.idle if persona else ("Ready for input",)
        line = {
            "shell": "Shell mode",
            "binary": "Fluent in bits",
            "scope": "Signal trace",
            "wink": "Nice shortcut",
            "shades": "Dark mode on",
            "doze": "Low power mode",
            "look": "Input received",
        }.get(gesture, idle[int(t // 8) % len(idle)])
    c.text(x, 54 - small.height//2, line[:width//(small.width+1)], small)
