# Copyright (C) 2026 Krzysztof Suchcicki
# SPDX-License-Identifier: AGPL-3.0-or-later

"""Headgear, ears and lines that tell the agent robots apart.

The helmet, eyes and gestures stay shared, so every agent keeps the same
behavior. Headgear lives in the ten rows above the helmet, and ears within
42 pixels of its center, which keeps both inside the 96-pixel panel.
"""

import math
from typing import NamedTuple


def _stamp(c, x, y, rows):
    """Centered bitmap. fill_rect clips it when a cheer lifts the head."""
    left = x - len(rows[0]) // 2
    for dy, row in enumerate(rows):
        for dx, dot in enumerate(row):
            if dot == "#":
                c.fill_rect(left + dx, y + dy, 1, 1)


def _stalk(c, x, y, tip):
    for i in range(3):
        c.fill_rect(x - 1 + round((tip - x) * i / 2), y - i - 1, 3, 1)


# -- headgear: draw(c, x, y, t, sway, active), y is the top of the helmet ----

_BURST = (("........##........", ".###....##....###.", "..####..##..####..",
           "....##########....", "##################", "##################",
           "....##########....", "..####..##..####..", ".###....##....###.",
           "........##........"),
          (".....##....##.....", ".....###..###.....", "###...######...###",
           ".######.##.######.", "....##########....", "....##########....",
           ".######.##.######.", "###...######...###", ".....###..###.....",
           ".....##....##....."))


def _burst(c, x, y, t, sway, active):
    # Eight rays turning in half steps, faster while thinking.
    turn = int(t * (6 if active else 1.5)) % 2
    _stamp(c, x, y - 10, _BURST[turn])


def _prompt(c, x, y, t, sway, active):
    # A little terminal tab with a blinking cursor.
    c.fill_rect(x - 14, y - 10, 29, 10)
    for i in range(6):
        c.fill_rect(x - 10 + min(i, 5 - i) * 2, y - 8 + i, 3, 1, False)
    if t * (4 if active else 1.5) % 1 < 0.6:
        c.fill_rect(x + 1, y - 4, 9, 2, False)


_SPARK = (".....###.....", ".....###.....", "....#####....", "..#########..",
          "#############", "..#########..", "....#####....", ".....###.....",
          ".....###.....")
_SPARK_SMALL = ("...#...", "..###..", "#######", "..###..", "...#...")


def _twins(c, x, y, t, sway, active):
    # The twin stars take turns shining.
    beat = int(t * (5 if active else 1)) % 2
    for side in (-1, 1):
        at = x + side * 15
        _stalk(c, at, y, at + side + sway // 2)
        big = beat == (side > 0)
        _stamp(c, at + side + sway // 2, y - (10 if big else 8),
               _SPARK if big else _SPARK_SMALL)


def _hard_hat(c, x, y, t, sway, active):
    for i, half in enumerate((9, 14, 17, 19, 21, 22, 23, 24, 24, 24)):
        c.fill_rect(x - half, y - 9 + i, 2 * half + 1, 1)
    c.fill_rect(x - 34, y + 1, 69, 3)
    for side in (-1, 1):
        c.fill_rect(x + side * 7 - 1, y - 7, 2, 7, False)
    # The headlamp flashes on the job.
    if not active or t * 3 % 1 < 0.5:
        c.fill_rect(x - 2, y - 5, 5, 4, False)


_BOLT = (".......#######.", "......######...", ".....######....",
         "....######.....", "...############", "..############.",
         "......#####....", "....#####......", "..####.........",
         "###............")


def _bolt(c, x, y, t, sway, active):
    _stamp(c, x, y - 10, _BOLT)
    # Sparks jump off the bolt while the local GPU is hot.
    if active:
        for side in (-1, 1):
            d = 12 + int(t * 10 + side) % 3 * 3
            c.fill_rect(x + side * d - 1, y - 6, 3, 2)


_POINTER = ("##.......", "####.....", "######...", "########.", "#########",
            "######...", "###.###..", "##..###..", ".....###.", ".....##..")


def _pointer(c, x, y, t, sway, active):
    tap = active and int(t * 6) % 3 == 0
    _stamp(c, x + sway, y - (9 if tap else 10), _POINTER)


def _headset(c, x, y, t, sway, active):
    # Band over the helmet, plus a boom mic beside the cheek.
    for i, half in enumerate((16, 22, 26, 29, 31, 33)):
        c.fill_rect(x - half, y - 6 + i, 2 * half + 1, 1)
        inner = half - 5
        if i > 2:
            c.fill_rect(x - inner, y - 6 + i, 2 * inner + 1, 1, False)
    c.fill_rect(x - 35, y, 4, 11)
    c.fill_rect(x + 32, y, 4, 11)
    for i in range(8):
        c.fill_rect(x + 36 - i, y + 25 + i, 3, 2)
    c.fill_rect(x + 22, y + 31, 9, 5)


def _levels(c, x, y, t, sway, active):
    for i in range(7):
        h = 2 + round(3 * (1 + math.sin(t * (9 if active else 2) + i * 1.9)))
        if active:
            h += i % 2 * 2
        c.fill_rect(x - 20 + i * 6, y - h, 4, h)


_GOOSE = ("...#####.....", "..##.####....", "#########....", "#########....",
          ".....####....", ".....####....", ".....####..##", "....#########",
          "...##########", "...#########.")


def _goose(c, x, y, t, sway, active):
    hop = int(active and int(t * 5) % 2)
    _stamp(c, x + sway, y - 10 + hop, _GOOSE)


def _llama(c, x, y, t, sway, active):
    # Tall ears, one of which flicks, and a tuft between them.
    flick = 2 if t % 2.5 < 0.25 else 0
    for side in (-1, 1):
        for i in range(10):
            w = (3, 5, 6, 7, 7, 7, 7, 8, 8, 8)[i]
            at = x + side * (18 + (flick if side > 0 else 0) * (9 - i) // 9)
            c.fill_rect(at - w // 2, y - 10 + i, w, 1)
        c.fill_rect(x + side * 18 - 1, y - 6, 2, 6, False)
    for i in (-6, -1, 4):
        c.fill_rect(x + i, y - 4 - (i == -1) * 2, 4, 6)


def _bubble(c, x, y, t, sway, active):
    c.fill_rect(x - 13, y - 10, 27, 8)
    c.fill_rect(x - 14, y - 9, 29, 6)
    for i in range(3):
        c.fill_rect(x - 6 + i, y - 2 + i, 5 - i, 1)
    lit = int(t * 4) % 4 if active else 3
    for i in range(lit):
        c.fill_rect(x - 8 + i * 7, y - 7, 3, 3, False)


_LENS = ("..#####.....", ".##...##....", "##.....##...", "##.....##...",
         "##.....##...", ".##...##....", "..######....", "......###...",
         ".......###..", "........###.")


def _lens(c, x, y, t, sway, active):
    at = x + round((6 if active else 2) * math.sin(t * (3 if active else 1)))
    _stamp(c, at, y - 10, _LENS)


def _goggles(c, x, y, t, sway, active):
    # Aviator goggles pushed up on the forehead.
    c.fill_rect(x - 28, y - 3, 57, 3)
    for side in (-1, 1):
        at = x + side * 11
        c.fill_rect(at - 8, y - 9, 17, 9)
        c.fill_rect(at - 6, y - 10, 13, 11)
        c.fill_rect(at - 6, y - 7, 13, 5, False)
        glint = int(t * (8 if active else 2)) % 9
        c.fill_rect(at - 5 + glint, y - 7, 3, 5)
    c.fill_rect(x - 3, y - 6, 7, 2)


def _planet(c, x, y, t, sway, active):
    for i, half in enumerate((2, 4, 5, 5, 5, 5, 5, 4, 2)):
        c.fill_rect(x - half, y - 10 + i, 2 * half + 1, 1)
    # A tilted ring, with a moon that laps it.
    for i in range(-13, 14):
        c.fill_rect(x + i, y - 6 - round(i * 0.25), 1, 1, abs(i) > 6)
        if abs(i) > 6:
            c.fill_rect(x + i, y - 5 - round(i * 0.25), 1, 1)
    moon = round(17 * math.cos(t * (4 if active else 1)))
    c.fill_rect(x + moon - 1, y - 7 - round(moon * 0.2), 3, 3)


# -- ears: right-hand bitmaps, mirrored for the left -------------------------

_BRACE = ("###....", ".###...", "..##...", "..##...", "..##...", "..###..",
          "...###.", "....###", "...###.", "..###..", "..##...", "..##...",
          "..##...", ".###...", "###....")
_PINS = ("#######", "#######", ".......", ".......") * 3 + ("#######",) * 2
_NUB = ("#######",) * 9
_CUP = ("####...", "######.", "#######", "#######", "##.####", "##.####",
        "##.####", "##.####", "##.####", "#######", "#######", "######.",
        "####...")
_DIAL = ("..###..", ".#####.", "###.###", "###.###", "###.###", "#######",
         ".#####.", "..###..")
_WING = ("######.", "#######", "######.", "#####..", "######.", "####...",
         "##.....")


class Persona(NamedTuple):
    gear: object
    ears: tuple | None      # None keeps the original headphones
    work: tuple             # rotating lines, at most 17 cells each
    idle: tuple
    done: str
    square: bool = False


PERSONAS = {
    "claude": Persona(_burst, _NUB, (
        "Thinking deeply", "Reading it twice", "Big context mood",
        "Weighing options", "Nuance engaged", "Poetry in code"),
        ("Happy to help", "Good question!", "Context is king"),
        "Done, with care"),
    "codex": Persona(_prompt, _BRACE, (
        "Braces for impact", "Thinks in diffs", "Semicolon surfer",
        "Sandbox is warm", "{ deep in code }", "Tokens to spare"),
        ("Got a spec?", "Sandbox is open", "{ your idea }"),
        "Braces closed", True),
    "opencode": Persona(_bolt, _PINS, (
        "Local AI power", "Your GPU, my gym", "Weights at home",
        "No cloud needed", "Runs on your iron", "Open by default"),
        ("VRAM and chill", "Offline is fine", "Own your stack"),
        "Locally sourced", True),
    "gemini": Persona(_twins, _DIAL, (
        "Twin star power", "Seeing double", "Multimodal mood",
        "Million-token eye", "Stars aligning", "Long context trip"),
        ("Twins on standby", "Sparkle mode", "Stargazing"),
        "Stars aligned"),
    "devin": Persona(_hard_hat, None, (
        "Engineer on duty", "Hard hat on", "Blueprint to code",
        "Shift in progress", "Measure twice", "Heavy machinery"),
        ("Coffee break", "Got a ticket?", "Tools are packed"),
        "Site is clear"),
    "cursor-agent": Persona(_pointer, _NUB, (
        "Tab, tab, tab", "Right on target", "Autocomplete me",
        "On the pointer"),
        ("Point me at it", "Blinking politely"), "Nailed the point", True),
    "aider": Persona(_headset, _CUP, (
        "Pair programming", "You drive, I type", "Four-handed code",
        "Talking it out"),
        ("Headset on", "Your turn, pal"), "Good pairing"),
    "amp": Persona(_levels, _DIAL, (
        "Turned up to 11", "Signal boosted", "Gain staging",
        "No clipping here"),
        ("Humming quietly", "Volume at zero"), "Mic drop", True),
    "goose": Persona(_goose, _WING, (
        "Honk if it builds", "Wild goose chase", "Ducks in a row",
        "Flying in a V"),
        ("Floating by", "Silly but ready"), "Honk!"),
    "ollama": Persona(_llama, _NUB, (
        "Llama at home", "No prob-llama", "Spitting tokens",
        "Local herd power"),
        ("Grazing on VRAM", "Herd on standby"), "Alpaca my bags"),
    "chatgpt": Persona(_bubble, None, (
        "Let me explain", "Word by word", "In short: a lot",
        "Chatting away"),
        ("Say anything", "Let's chat"), "Over to you"),
    "perplexity": Persona(_lens, _DIAL, (
        "Citing sources", "Follow the trail", "Down rabbit holes",
        "Footnotes ready"),
        ("Curious?", "Ask why, twice"), "Case closed"),
    "copilot": Persona(_goggles, _CUP, (
        "Cruising altitude", "Flaps up", "Co-piloting",
        "Clear skies ahead"),
        ("Cleared to taxi", "Seatbelts, please"), "Smooth landing"),
    "grok": Persona(_planet, _WING, (
        "Grokking it", "Deep space ping", "Orbiting the bug",
        "42, probably"),
        ("Low orbit", "Don't panic"), "Splashdown"),
}


def draw(c, persona, x, y, t, active):
    """Headgear and ears, drawn before the helmet."""
    sway = round(2 * math.sin(t * (7 if active else 2)))
    if persona.ears:
        top = y + 17 - len(persona.ears) // 2
        for dy, row in enumerate(persona.ears):
            for dx, dot in enumerate(row):
                if dot == "#":
                    c.fill_rect(x + 31 + dx, top + dy, 1, 1)
                    c.fill_rect(x - 31 - dx, top + dy, 1, 1)
    persona.gear(c, x, y, t, sway, active)
