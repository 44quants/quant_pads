# SPDX-License-Identifier: GPL-3.0-or-later

"""Two-screen MK2 mode transitions, rendered once before the mixer starts."""

from functools import cache
import math

from . import console, lcd, robot

FPS = 24          # the display loop runs at 28
BEATS = 15        # scenes are choreographed on ten beats a second
DURATION = BEATS / 10
COUNT = round(DURATION * FPS)


def _disc(c, x, y, radius, on=True):
    for dy in range(-radius, radius + 1):
        half = math.isqrt(radius**2 - dy**2)
        c.fill_rect(x - half, y + dy, 2 * half + 1, 1, on)


def _line(c, x, y, u, v, size=2):
    n = max(abs(u - x), abs(v - y), 1)
    for i in range(n + 1):
        c.fill_rect(x + round((u-x)*i/n), y + round((v-y)*i/n), size, size)


def _between(key, f):
    """Glide from one beat's pose to the next."""
    k = int(f)
    return tuple(a + (b-a)*(f-k) for a, b in zip(key(k), key(k+1)))


def _title(c, mode, f):
    if mode == "control":
        _control_title(c, f)
        return
    # Fixed baseline keeps the entire name readable on a fast switch.
    hypr = mode == "audio"
    if hypr:
        lcd.logo_text(c, "HYPR", 82, 2, 4, 2)
        for x in (6, 184):
            c.fill_rect(x, 8, 66, 2)
    sx = {"audio": 7, "jam": 11, "games": 7}[mode]
    width = (6*len(mode) - 1)*sx
    lcd.logo_text(c, mode.upper(), (256-width)//2, 22 if hypr else 6,
                  sx, 4 if hypr else 6)
    for i in range(BEATS):
        x = 9 + i*16
        c.fill_rect(x, 58, 14, 1)
        c.fill_rect(x, 56, round(14 * min(1, max(0, f + 1 - i))), 5)


def _control_title(c, f):
    # The original Control lettering has a lean and a separate shadow.
    def letter(ch, x, y, sx, sy, on=True):
        for row, bits in enumerate(lcd.LOGO_FONT[ch]):
            for col, bit in enumerate(bits):
                if bit == "1":
                    c.fill_rect(x + (6-row)//2 + col*sx, y + row*sy, sx, sy, on)

    for i, ch in enumerate("HYPR"):
        letter(ch, 77 + i*26, 2 + i%2*2, 4, 2)
    for side in (-1, 1):
        for i in range(3):
            w = 53 - 11*i
            x = 68 - w if side < 0 else 188
            c.fill_rect(x, 5 + 5*i, w, 2)
            c.fill_rect(x + int(f*5 % w), 5 + 5*i, 6, 2, False)
    for i, ch in enumerate("CONTROL"):
        y = 23 + round(3 * math.sin(f * 0.65 - i * 1.15))
        for offset, on in ((3, True), (1, False), (0, True)):
            letter(ch, 5 + 35*i + offset, y + offset, 6, 5, on)


def _control(c, f):
    # A giant pointer clicks the desktop window into a good mood.
    fill = c.fill_rect
    for i in range(16):
        x, y = 6 + i%4*14, 5 + i//4*14
        if (i%4 + i//4 - int(f)) % 6 < 2:
            fill(x, y, 11, 11)
        else:
            c.frame_rect(x, y, 11, 11)
    bot = lcd.Canvas()
    robot.draw(bot, "active" if f < 9 else "relief", 1 + f/10, "",
               max(0, f-9)/6, 0)
    for row in range(64):
        base = row * lcd.ROW_BYTES
        c.buf[base+9:base+21] = bot.buf[base:base+12]
    y = 9 + (4 if 9 <= f < 10 else 0)
    fill(186, y, 63, 45)
    fill(189, y+9, 57, 33, False)
    for i in range(3):
        fill(190 + i*5, y+3, 3, 3, False)
    if f < 9:
        for x in (205, 225):
            fill(x, y+16, 5, 8)
        fill(211, y+29, 13, 3)
    else:
        for x in (207, 227):
            robot.smiling_eye(c, x, y+19)
        fill(211, y+32, 13, 2)
        for x in (209, 224):
            fill(x, y+29, 2, 4)
    d = abs(f-9)
    x, y = round(199 - 3*d), round(33 + d)
    # Draw an outline around the arrow where it crosses the window.
    rows = [(0, i+1) for i in range(12)] + [(0, 7), (0, 4), (0, 3), (0, 2)]
    rows += [(6+i//2, 4) for i in range(8)]
    for pad in (1, 0):
        for i, (dx, w) in enumerate(rows):
            dy = i if i < 16 else i-6
            fill(x + dx - pad, y + dy - pad, w + 2*pad, 1 + 2*pad, not pad)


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
    # Alternate stick arcs, then crash both cymbals on the last beat.
    robot.head(c, 128, 11 + int(f)%3, "idle", 1 + f/10,
               "grin" if f >= 12 else "look", gaze_y=2 if f < 12 else 0)
    fill = c.fill_rect
    for side in (-1, 1):
        x = 128 + side*94
        hit = f >= 12
        tilt = 3 * math.cos((f-12)*2.4) * math.exp(-(f-12)*0.45) if hit else 0
        fill(x-1, 28, 3, 33)
        _line(c, x, 52, x-10, 60)
        _line(c, x, 52, x+10, 60)
        for i in range(-25, 26):
            fill(x+i, 26 + round(tilt*i/25) + abs(i)//8, 1, 4)
        fill(x-5, 23, 11, 4)
        fill(x-1, 20, 3, 3)
        beat = (int(f) + (2 if side == 1 else 0)) % 4
        drum = 128 + side*45
        top = 43 + (2 if beat == 0 and not hit else 0)
        fill(drum-22, top, 45, 61-top)
        fill(drum-20, top+4, 41, 59-top-4, False)
        for i in range(-2, 3):
            fill(drum+i*9, top+4, 3, 55-top)
        hand = 128 + side*42

        def tip(k):
            if k == 11:
                return 51, 4
            if k >= 12:
                return 82, 24 - (k-12)*7
            pose = (k + (2 if side == 1 else 0)) % 4
            return (58, 61, 50, 55)[pose], (40, 22, 6, 19)[pose]

        reach, height = _between(tip, f)
        tx, ty = 128 + side*round(reach), round(height)
        if hit:
            console.stamp(c, x-20, 5 + int(f)%3, robot.STAR)
            console.stamp(c, x+12, round(11 - (f-12)*4), robot.STAR)
        _disc(c, hand, 34, 6)
        _line(c, hand, 34, tx, ty, 3)
        _disc(c, tx+1, ty+1, 3)
    for r, on in ((13, False), (12, True), (10, False)):
        _disc(c, 128, 51, r, on)
    _line(c, 128, 44, 123, 51, 3)
    fill(124, 51, 9, 2)
    _line(c, 131, 51, 126, 57, 2)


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
    """576 KiB of immutable frame data. No rasterization during playback."""
    frames = {}
    for mode, scene in SCENES.items():
        pairs = []
        for f in range(COUNT):
            left, right = lcd.Canvas(), lcd.Canvas()
            beat = f * 10 / FPS
            _title(left, mode, beat)
            scene(right, beat)
            pairs.append((bytes(left.buf), bytes(right.buf)))
        frames[mode] = tuple(pairs)
    return frames
