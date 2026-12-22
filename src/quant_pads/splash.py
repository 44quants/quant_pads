# SPDX-License-Identifier: GPL-3.0-or-later

"""Two-screen MK2 cartoons, rendered once before the mixer starts."""

from functools import cache
import math

from . import lcd, robot
from .games.gopher import GOPHER_ICON

FPS = 10
COUNT = 15
DURATION = COUNT / FPS


def _disc(c, x, y, radius, on=True):
    for dy in range(-radius, radius + 1):
        half = math.isqrt(radius**2 - dy**2)
        c.fill_rect(x - half, y + dy, 2 * half + 1, 1, on)


def _line(c, x, y, u, v, size=2):
    n = max(abs(u - x), abs(v - y), 1)
    for i in range(n + 1):
        c.fill_rect(x + round((u-x)*i/n), y + round((v-y)*i/n), size, size)


def _title(c, mode, f):
    # Keep every letter visible even on the first frame of a fast switch.
    if mode in ("audio", "control"):
        lcd.logo_text(c, "HYPR", 77, 2, 4, 2)
        for side in (-1, 1):
            for i in range(3):
                w = 53 - 11*i
                x = 68 - w if side < 0 else 188
                c.fill_rect(x, 5 + 5*i, w, 2)
                c.fill_rect(x + (f*5 % w), 5 + 5*i, 6, 2, False)
    sx, sy, gap, top = {
        "control": (6, 5, 5, 23), "audio": (8, 5, 8, 23),
        "jam": (11, 7, 13, 5), "games": (8, 7, 8, 6),
    }[mode]
    pitch = sx * 5 + gap
    start = (256 - len(mode)*pitch + gap - 5) // 2
    for i, ch in enumerate(mode.upper()):
        bounce = round(3 * math.sin(f * 0.65 - i * 1.15))
        x = start + pitch*i
        # A separated shadow gives the block letters depth on a 1-bit LCD.
        for offset, on in ((3, True), (1, False), (0, True)):
            for row, bits in enumerate(lcd.LOGO_FONT[ch]):
                lean = (6 - row) if mode == "jam" else (6 - row)//2
                for col, bit in enumerate(bits):
                    if bit == "1":
                        c.fill_rect(x + lean + col*sx + offset,
                                    top + bounce + row*sy + offset, sx, sy, on)
    if mode == "jam":
        for side in (-1, 1):
            x = 128 + side*113
            for i in range(3):
                _line(c, x, 30 + (i-1)*7, x + side*(8 + f%4), 30 + (i-1)*17, 3)


def _control(c, f):
    # A giant pointer clicks the desktop window into a good mood.
    fill = c.fill_rect
    for i in range(16):
        x, y = 6 + i%4*14, 5 + i//4*14
        if (i%4 + i//4 - f) % 6 < 2:
            fill(x, y, 11, 11)
        else:
            c.frame_rect(x, y, 11, 11)
    bot = lcd.Canvas()
    robot.draw(bot, "active" if f < 9 else "relief", 1 + f/FPS, "",
               max(0, f-9)/6, 0)
    for row in range(64):
        base = row * lcd.ROW_BYTES
        c.buf[base+9:base+21] = bot.buf[base:base+12]
    y = 9 + (4 if f == 9 else 0)
    fill(186, y, 63, 45)
    fill(189, y+9, 57, 33, False)
    for i in range(3):
        fill(190 + i*5, y+3, 3, 3, False)
    if f < 9:
        for x in (205, 225):
            fill(x, y+16, 5, 8)
        fill(211, y+29, 13, 3)
    else:
        for x in (201, 221):
            robot.stamp(c, x, y+14, robot.HEART)
        fill(211, y+32, 13, 2)
        for x in (209, 224):
            fill(x, y+29, 2, 4)
    d = abs(f-9)
    x, y = 199 - 3*d, 33 + d
    # Draw an outline around the arrow where it crosses the window.
    rows = [(0, i+1) for i in range(12)] + [(0, 7), (0, 4), (0, 3), (0, 2)]
    rows += [(6+i//2, 4) for i in range(8)]
    for pad in (1, 0):
        for i, (dx, w) in enumerate(rows):
            dy = i if i < 16 else i-6
            fill(x + dx - pad, y + dy - pad, w + 2*pad, 1 + 2*pad, not pad)


def _audio(c, f):
    # The shades drop on the first bass hit.
    beat = (0, 3, 7, 3, 1)[f % 5]
    x = 128 + round(5 * math.sin(f * 0.65))
    robot.head(c, x, 19 - beat, "idle", 1 + f/FPS, "shades", min(f/18, 0.5))
    for side in (-1, 1):
        box = 128 + side*100
        c.fill_rect(box-23, 3, 47, 58)
        c.fill_rect(box-20, 6, 41, 52, False)
        for r, on in ((6, True), (3, False)):
            _disc(c, box, 14, r, on)
        for r, on in ((15 + beat//2, True), (13 + beat//2, False),
                      (9 + beat//2, True), (7 + beat//2, False), (4, True)):
            _disc(c, box, 39, r, on)
        for i in range(3):
            y = 48 - (f*3 + i*17) % 47
            nx = 128 + side*(57 + round(7*math.sin(0.5*f+i*2)))
            _disc(c, nx, y+10, 3)
            c.fill_rect(nx+1, y, 3, 11)
            c.fill_rect(nx+3, y, 5, 3)
        for i in range(8):
            h = 2 + round(6*abs(math.sin(i*0.7 + f*0.65)))
            c.fill_rect(126 + side*(5*i+3), 63-h, 4, h)


def _jam(c, f):
    # Alternate stick arcs, then crash both cymbals on the last beat.
    robot.head(c, 128, 11 + f%3, "idle", 1 + f/FPS,
               "love" if f >= 12 else "look", gaze=0)
    fill = c.fill_rect
    for side in (-1, 1):
        x = 128 + side*94
        hit = f >= 12
        tilt = (3, -2, 1)[f-12] if hit else 0
        fill(x-1, 28, 3, 33)
        _line(c, x, 52, x-10, 60)
        _line(c, x, 52, x+10, 60)
        for i in range(-25, 26):
            fill(x+i, 26 + round(tilt*i/25) + abs(i)//8, 1, 4)
        fill(x-5, 23, 11, 4)
        fill(x-1, 20, 3, 3)
        beat = (f + (2 if side == 1 else 0)) % 4
        drum = 128 + side*45
        top = 43 + (2 if beat == 0 and not hit else 0)
        fill(drum-22, top, 45, 61-top)
        fill(drum-20, top+4, 41, 59-top-4, False)
        for i in range(-2, 3):
            fill(drum+i*9, top+4, 3, 55-top)
        hand = 128 + side*42
        if f == 11:
            tx, ty = 128 + side*51, 4
        elif hit:
            tx, ty = x - side*12, 24 - (f-12)*7
            robot.stamp(c, x-20, 5 + f%3, robot.STAR)
            robot.stamp(c, x+12, 11 - (f-12)*4, robot.STAR)
        else:
            tx = 128 + side*(58, 61, 50, 55)[beat]
            ty = (40, 22, 6, 19)[beat]
        _disc(c, hand, 34, 6)
        _line(c, hand, 34, tx, ty, 3)
        _disc(c, tx+1, ty+1, 3)
    for r, on in ((13, False), (12, True), (10, False)):
        _disc(c, 128, 51, r, on)
    _line(c, 128, 44, 123, 51, 3)
    fill(124, 51, 9, 2)
    _line(c, 131, 51, 126, 57, 2)


def _games(c, f):
    # The gophers duck. Guess who takes the mallet instead?
    bonk = f >= 8
    for x in (37, 219):
        c.fill_rect(x-33, 54, 67, 5)
        c.fill_rect(x-27, 59, 55, 2)
    for x, delay in ((37, 0), (219, 2)):
        height = (30, 39, 43, 41, 32, 15, 3, 0, 0, 0, 8, 21, 33, 40, 42)
        y = 54 - height[max(0, f-delay)]
        for row, bits in enumerate(GOPHER_ICON):
            if y + 2*row >= 54:
                break
            for col, bit in enumerate(bits):
                if bit == "#":
                    c.fill_rect(x-24+col*2, y+row*2, 2, 2)
    y = (32, 26, 19, 13, 11, 11, 11, 12, 24, 23, 19, 16, 15, 17, 18)[f]
    robot.head(c, 128, y, "idle", 1 + f/FPS, "bonk" if bonk else "",
               gaze=-3 if f < 4 else 3)
    c.fill_rect(88, 54, 81, 10, False)
    c.fill_rect(95, 55, 67, 4)
    if 4 <= f <= 10:
        y = (0, 1, 3, 6, 10, 7, 2)[f-4]
        c.fill_rect(108, y, 40, 13)
        for x in (111, 143):
            c.fill_rect(x, y, 2, 13, False)
        c.fill_rect(148, y+4, 39, 5)
    if bonk:
        for i in range(4):
            angle = f*0.55 + i*math.pi/2
            robot.stamp(c, 125 + round(48*math.cos(angle)),
                         10 + round(8*math.sin(angle)), robot.STAR)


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
