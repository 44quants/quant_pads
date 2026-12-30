# Copyright (C) 2026 Krzysztof Suchcicki
# SPDX-License-Identifier: AGPL-3.0-or-later

"""One 512 x 64 ocean, sliced at the physical LCD seam."""
import math

from .. import ui


def waves(c, offset, y, t):
    for x in range(256):
        phase = (x + offset) * 0.13 + t * 3
        c.set(x, y + round(1.5*math.sin(phase) + math.sin(phase*0.47)))


def _ship(c, scale, sink, t):
    # Hull, bridge, running lights and aerial. Rotate about the waterline
    # and clip each vertical slice at the surface as the stern goes under.
    for u in range(-64, 65):
        x = 151 + round(u*scale)
        y = 31 + round(math.sin(t*5) + sink*(47 + u*0.38))
        if abs(u) < 52 or u > 0:
            height = 11
        else:
            height = 11 - (-52-u)//2
        if -33 <= u <= 19:
            height = 17
        if -18 <= u <= 9:
            height = 24
        if -8 <= u <= -6:
            height = 30
        for v in range(height):
            if v < 9 and abs(u) > 49 + v*1.6:
                continue
            if (v in (19, 20, 21) and u % 7 < 4) or (v in (6, 7) and u % 12 < 3):
                continue
            yy = y - round(v*scale)
            if yy <= 32:
                c.set(x, yy)


def _burst(c, age, hit):
    # Ballistic spray and debris, then rising smoke.
    for i in range(42):
        dx = math.sin(7.7*i) * (22 + i*2)
        speed = 42 + (i*37) % 106
        x = 151 + round(dx * age)
        y = 32 + round(146*age**2 - speed*age)
        if 0 <= y <= 37:
            c.fill_rect(x, y, 2 + i%3, 2 if hit else 4)
    if hit:
        for i in range(7):
            a = age - i*0.09
            if 0 <= a < 0.65:
                x = 151 + round(math.sin(4*i)*15 + a*14)
                y = 24 - round(a*39)
                r = round(3 + 9*a)
                for dy in range(-r, r+1):
                    w = round(math.sqrt(r*r-dy*dy))
                    c.fill_rect(x-w, y+dy, 2*w+1, 1)
                    if w > 2:
                        c.fill_rect(x-w+2, y+dy, 2*w-3, 1, False)


def draw(c, half, elapsed, flight, contact, result, font):
    t = max(0, elapsed)
    age = max(0, t-flight)
    progress = min(1, t/flight)
    offset = half * 256
    waves(c, offset, 31, t)
    for i in range(32):
        x = (i*137 - int(t*(15+i%11))) % 512 - offset
        y = 36 + (i*23) % 26
        c.fill_rect(x, y, 3+i%9, 1)
    if half == 0:
        msg = {None: "TORPEDO AWAY", "hit": "DIRECT HIT",
               "miss": "MISS", "sunk": "SHIP SUNK"}[result]
        ui.badge(c, 6, 3, 138, msg, font)
        # Periscope range ticks and a moving range marker.
        for i in range(22):
            c.fill_rect(8+11*i, 21, 1, 5 if i%5 == 0 else 2)
        c.fill_rect(6+round(231*progress), 18, 5, 3)
        if result:
            note = {"hit": "Hit! Fire again", "sunk": "Both halves sunk",
                    "miss": "Grey = miss"}[result]
            c.fill_rect(24, 38, 208, 21, False)
            ui.label(c, 24, 44, 208, note, font, "center")
    elif contact:
        _ship(c, 0.12 + 0.88*progress**2, max(0, age-0.18)*0.82 if result == "sunk" else 0, t)
    if result is None:
        x = round(25 + 382*progress) - offset
        y = 52 - round(20*progress**2)
        for i in range(1, 34):
            dy = round((1 + i/6)*math.sin(18*t+i))
            c.fill_rect(x-33-4*i, y+dy, 2+i%4, 1)
        c.fill_rect(x-29, y-3, 26, 7)
        c.fill_rect(x-3, y-2, 3, 5)
        c.fill_rect(x-34, y-5, 5, 11)
        c.fill_rect(x-22, y-2, 2, 5, False)
        c.fill_rect(x-17, y-2, 10, 1, False)
    elif half:
        _burst(c, age, contact)
