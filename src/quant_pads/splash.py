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


SLAM = 9.5        # the beat when Control's robot hits ENTER


def _digits(c, f, left, right):
    """Binary rain between two columns, every stream at its own speed."""
    for i in range(left // 6, right // 6 + 1):
        x = 6*i + 1
        if not left <= x <= right - 4:
            continue
        head = (i*37 % 90 + f*(9 + i*5 % 7)) % 90
        for k in range(3 + i*7 % 5):
            y = 7 * (int(head) // 7 - k)
            if (i*5 + k + int(f)) % 3:
                c.frame_rect(x, y, 4, 6)
            else:
                c.fill_rect(x + 2, y, 1, 6)


def _agent(c, x, y, f, online):
    """One agent's tile: asleep, then online and working, then done."""
    fill = c.fill_rect
    c.frame_rect(x, y, 35, 30)
    awake = f >= online
    fill(x + 16, y + 3, 3, 3)
    robot._rounded(c, x + 6, y + 5, 23, 16)
    robot._rounded(c, x + 8, y + 7, 19, 12, False)
    for side in (-1, 1):
        ex = x + 17 + side*5
        if not awake:
            fill(ex - 2, y + 13, 5, 1)
        elif f >= SLAM:
            for i in range(-3, 4):
                fill(ex + i, y + 11 + abs(i)*2//3, 1, 2)
        else:
            fill(ex - 2, y + 10, 5, 6)
            fill(ex + int(f + online) % 3 - 1, y + 12, 2, 2, False)
    done = min(1, max(0, (f - online) / (SLAM - online)))
    fill(x + 3, y + 24, 29, 1)
    fill(x + 3, y + 23, round(29*done), 4)
    if 0 <= f - online < 0.8:
        _invert(c, x, y, 35, 30)


def _invert(c, x, y, w, h):
    left, right = max(0, x), min(lcd.WIDTH, x + w)
    if left >= right:
        return
    mask = (1 << right - left) - 1 << lcd.WIDTH - right
    for row in range(max(0, y), min(lcd.HEIGHT, y + h)):
        i = row * lcd.ROW_BYTES
        bits = int.from_bytes(c.buf[i:i + lcd.ROW_BYTES], "big") ^ mask
        c.buf[i:i + lcd.ROW_BYTES] = bits.to_bytes(lcd.ROW_BYTES, "big")


def _window(c, rect, f, seed, focused):
    x, y, w, h = rect
    if w < 8 or h < 8:
        return
    fill = c.fill_rect
    fill(x, y, w, h, False)
    c.frame_rect(x, y, w, h)
    if focused:
        fill(x, y, w, 6)
    else:
        fill(x, y + 5, w, 1)
    for i in range(3):
        fill(x + 3 + 4*i, y + 2, 2, 2, not focused)
    # Source lines scroll up. The last one is still being typed.
    rows = (h - 9) // 4
    scroll = int(f*1.5) + seed
    for i in range(rows):
        n = scroll + i
        indent = 3 + n*5 % 3 * 3
        room = w - indent - 3
        length = min(room, 8 + n*11 % 23)
        if i == rows - 1:
            length = round(length * (f*1.5 % 1))
        fill(x + indent, y + 8 + 4*i, length, 2)
        if length > 9:
            fill(x + indent + 4 + n % 3, y + 8 + 4*i, 2, 2, False)


# Tiles of a dwindle layout: (x, y, w, h) by window, one row per step.
# A window that isn't open yet waits as a sliver on the edge it slides from.
_TILES = (
    (2,    ((184, 1, 71, 62), (255, 1, 0, 62), (255, 63, 0, 0))),
    (4.5,  ((184, 1, 35, 62), (220, 1, 35, 62), (220, 63, 35, 0))),
    (7,    ((184, 1, 35, 62), (220, 1, 35, 30), (220, 32, 35, 31))),
    (10,   ((220, 1, 35, 30), (184, 32, 71, 31), (184, 1, 35, 30))),
)


def _tiles(f):
    at = max(i for i, (beat, _) in enumerate(_TILES) if i == 0 or f >= beat)
    beat, now = _TILES[at]
    if at == 0:
        return now
    p = 1 - (1 - min(1, (f - beat) / 1.5))**3
    return tuple(tuple(round(a + (b-a)*p) for a, b in zip(old, new))
                 for old, new in zip(_TILES[at-1][1], now))


def _control(c, f):
    # The robot wakes four agents on its left, tiles the desktop on its
    # right, then hits ENTER and everything answers at once.
    fill = c.fill_rect
    online = (2.5, 4, 5.5, 7)
    for i, beat in enumerate(online):
        _agent(c, 1 + i%2*36, 1 + i//2*32, f, beat)
    focus = 0 if f < 4.5 else 1 if f < 7 else 2 if f < 10 else 1
    tiles = _tiles(f)
    for i in sorted(range(3), key=lambda i: i == focus):
        _window(c, tiles[i], f, 4*i, i == focus)

    # Bits run from the agents into the robot and out to the windows.
    for i in range(4):
        y = 12 + 11*i
        for x, live in ((74, f >= online[i]), (165, f >= 2 + 1.5*i)):
            if live:
                fill(x, y, 17, 1)
                fill(x + int(f*7 + 5*i) % 14, y - 1, 4, 3)

    # ENTER tears a few scanlines. The robot is drawn later because a torn
    # smile looks angry.
    wave = f - SLAM
    if 0 <= wave < 1.2:
        for row in range(64):
            shift = (0, 5, 0, -7, 3, 0, -4, 0)[(row//5 + int(f*2.4)) % 8]
            i = row * lcd.ROW_BYTES
            bits = int.from_bytes(c.buf[i:i + lcd.ROW_BYTES], "big")
            bits = bits >> shift if shift >= 0 else bits << -shift
            c.buf[i:i + lcd.ROW_BYTES] = (
                bits & (1 << lcd.WIDTH) - 1).to_bytes(lcd.ROW_BYTES, "big")

    if f < SLAM:
        robot.draw(c, "active", 1 + f/10, "binary", f/BEATS, 0, offset=82)
    else:
        robot.draw(c, "relief", 1 + f/10, "shades",
                   min(0.5, (f - SLAM)/10), 0, offset=82)

    # Rain covers the panel until the scan opens it from the middle.
    edge = round(128 * min(1, max(0, (f - 0.7) / 2.3)))
    if edge < 128:
        for x, w in ((0, 128 - edge), (128 + edge, 128 - edge)):
            fill(x, 0, w, 64, False)
        _digits(c, f, 0, 128 - edge)
        _digits(c, f, 128 + edge, 256)
        for x in (128 - edge, 126 + edge):
            fill(x, 0, 2, 64)

    # ENTER sends an inverted wave outwards.
    if 0 <= wave < 2.6:
        near = 36 + round(wave * 46)
        for x in (128 - near - 16, 128 + near):
            _invert(c, x, 0, 16, 64)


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
