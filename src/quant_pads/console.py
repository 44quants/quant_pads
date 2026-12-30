# Copyright (C) 2026 Krzysztof Suchcicki
# SPDX-License-Identifier: AGPL-3.0-or-later

"""Pixel animation for the MK2's 256 x 64 monochrome agent display."""

import time

from . import lcd, ui


def stamp(c, x, y, rows):
    for dy, row in enumerate(rows):
        for dx, dot in enumerate(row):
            if dot == '#':
                c.set(x + dx, y + dy)


def shell(c, x, y, phase):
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


def draw(c: lcd.Canvas, mode, t, gesture="", phase=0.0):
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
        c.frame_rect(x-7, y-7, 15, 15)
        fill(x-11, y-1, 23, 3)
        fill(x-1, y-11, 3, 23)
    elif gesture == "shell":
        shell(c, x, y, phase)
    elif gesture == "standby":
        fill(25, y, 46, 1)
        fill(25 + tick % 42, y-2, 5, 5)
    else:
        _prompt(c, x, y, tick)


DAYS = ("MON", "TUE", "WED", "THU", "FRI", "SAT", "SUN")
DECODE_SECS = 0.6


def _digit(c, x, y, ch, dot):
    for row, bits in enumerate(lcd.LOGO_FONT[ch]):
        for col, bit in enumerate(bits):
            if bit == "1":
                c.fill_rect(x + col*dot, y + row*dot, dot, dot)


def clock_panel(c, font, ws, now):
    """Workspace, time and date beside the terminal, x 104 to 253.

    `now` is wall time. Digits that change with the minute are decoded from
    noise first, left to right.
    """
    at = time.localtime(now)
    name = f"WORKSPACE {ws}"
    w = min(150, (font.width + 1)*len(name) + 7)
    ui.badge(c, 104, 0, w, name, font)
    c.fill_rect(104 + w + 4, 6, 150 - w - 4, 1)

    hhmm = time.strftime("%H%M", at)
    before = time.strftime("%H%M", time.localtime(now - 60))
    phase = at.tm_sec + now % 1
    for i, (x, ch) in enumerate(zip((104, 128, 162, 186), hhmm)):
        if ch != before[i] and phase < DECODE_SECS*(i + 1)/4:
            ch = str((int(phase*20)*7 + i*3 + int(ch)) % 10)
        _digit(c, x, 16, ch, 4)
    if now % 1 < 0.5:
        for y in (24, 32):
            c.fill_rect(152, y, 4, 4)

    ui.label(c, 218, 16, 36, DAYS[at.tm_wday], font, "right")
    for x, ch in zip((230, 243), f"{at.tm_sec:02d}"):
        _digit(c, x, 30, ch, 2)

    # The divider fills up once a minute.
    c.fill_rect(104, 49, 150, 1)
    c.fill_rect(104, 48, 150*at.tm_sec//59, 3)
    c.text(104, 55, time.strftime("%Y-%m-%d", at), font)
    ui.label(c, 218, 55, 36, time.strftime("W%V", at), font, "right")
