# Copyright (C) 2025 Krzysztof Suchcicki
# SPDX-License-Identifier: GPL-3.0-or-later

"""Kit definitions for Hypr Jam — data, not code.

Pad positions are FIXED across kits (muscle memory is the point),
in Maschine report-index order — idx 0 = pad 13 (top-left) ...
idx 12 = pad 1 (bottom-left):

    0:crash   1:ride    2:perc-2   3:perc-3
    4:tom-hi  5:tom-mid 6:tom-lo   7:cowbell
    8:rimshot 9:clap   10:shaker  11:tambourine
   12:kick   13:snare  14:hat-cl  15:hat-op

Choke groups: hats share one (closed chokes open), crash/ride share
one. Negative group = never choked.
"""

from __future__ import annotations

from . import synth

HATS = 0
CYMBALS = 1


def v(fn, pan: float = 0.5, group: int = -1, gain: float = 1.0,
      **kw) -> dict:
    return {"fn": fn, "pan": pan, "group": group, "gain": gain,
            "kw": kw}


# canonical layout — each kit fills the same 16 slots; helper builds
# them positionally in the visual order above
def lay(crash, ride, perc2, perc3, tomhi, tommid, tomlo, cowb,
        rim, clap, shaker, tamb, kick, snare, hatc, hato) -> list:
    return [crash, ride, perc2, perc3, tomhi, tommid, tomlo, cowb,
            rim, clap, shaker, tamb, kick, snare, hatc, hato]


KITS: list[dict] = [
    {
        "name": "BOX-8",
        "color": (90, 20, 4),          # warm red-orange, the 808
        "pads": lay(
            v(synth.cymbal, 0.35, CYMBALS, sustain=1.4),
            v(synth.cymbal, 0.65, CYMBALS, tune=1.15, sustain=1.2,
              decay=0.7),
            v(synth.claves, 0.6, gain=0.9),
            v(synth.cowbell, 0.55, gain=0.9),
            v(synth.tom, 0.4, pitch=1.4),
            v(synth.tom, 0.47, pitch=1.1),
            v(synth.tom, 0.53, pitch=0.85),
            v(synth.cowbell, 0.62, tune=0.82),
            v(synth.rimshot, 0.4),
            v(synth.clap, 0.5),
            v(synth.shaker, 0.58, gain=1.2),
            v(synth.tambourine, 0.62, gain=1.1),
            v(synth.kick_808, 0.5),
            v(synth.snare_808, 0.5),
            v(synth.hat_closed, 0.66, HATS, gain=1.3),
            v(synth.hat_open, 0.7, HATS, gain=1.3),
        ),
    },
    {
        "name": "ACOUSTIC",
        "color": (80, 55, 10),         # woody amber
        "pads": lay(
            v(synth.cymbal, 0.3, CYMBALS, tune=0.9, sustain=1.8,
              gain=0.9),
            v(synth.cymbal, 0.68, CYMBALS, tune=1.05, sustain=1.5,
              decay=0.8, gain=0.9),
            v(synth.tambourine, 0.6, tune=1.1),
            v(synth.shaker, 0.62, tune=0.9, gain=1.2),
            v(synth.tom_acoustic, 0.4, pitch=1.35),
            v(synth.tom_acoustic, 0.47, pitch=1.05),
            v(synth.tom_acoustic, 0.54, pitch=0.8),
            v(synth.cowbell, 0.62, tune=0.9, gain=0.8),
            v(synth.rimshot, 0.4, tune=0.9),
            v(synth.clap, 0.5, tune=0.85, gain=0.9),
            v(synth.shaker, 0.58, gain=1.2),
            v(synth.tambourine, 0.62),
            v(synth.kick_acoustic, 0.5),
            v(synth.snare_acoustic, 0.5),
            v(synth.hat_closed, 0.66, HATS, tune=0.92, gain=1.2),
            v(synth.hat_open, 0.7, HATS, tune=0.92, gain=1.2),
        ),
    },
    {
        "name": "PERCUSSION",
        "color": (10, 70, 25),         # green, the latin shelf
        "pads": lay(
            v(synth.cymbal, 0.35, CYMBALS, sustain=1.2, gain=0.8),
            v(synth.cymbal, 0.65, CYMBALS, tune=1.2, sustain=1.1,
              decay=0.7, gain=0.8),
            v(synth.claves, 0.6),
            v(synth.claves, 0.55, tune=1.2, gain=0.9),
            v(synth.conga, 0.4, pitch=1.3),
            v(synth.conga, 0.47, pitch=1.1),
            v(synth.conga, 0.54, pitch=0.9),
            v(synth.cowbell, 0.62),
            v(synth.rimshot, 0.4, tune=1.1),
            v(synth.clap, 0.5, gain=0.9),
            v(synth.shaker, 0.58, gain=1.3),
            v(synth.tambourine, 0.62, gain=1.2),
            v(synth.conga, 0.5, pitch=0.7, gain=1.1),
            v(synth.conga, 0.5, pitch=0.85, gain=1.05),
            v(synth.shaker, 0.66, HATS, tune=1.3, decay=0.6,
              gain=1.2),
            v(synth.shaker, 0.7, HATS, tune=1.15, decay=1.4,
              gain=1.2),
        ),
    },
]

# pad visual families for the idle LED guide — dim colors per slot
FAMILY = [
    "cymbal", "cymbal", "perc", "perc",
    "tom", "tom", "tom", "perc",
    "snare", "snare", "perc", "perc",
    "kick", "snare", "hat", "hat",
]
FAMILY_COLOR = {
    "kick": (70, 8, 4),       # red — the low end
    "snare": (70, 35, 4),     # orange — the crack family
    "hat": (10, 40, 60),      # cyan-blue — the metal sizzle
    "cymbal": (50, 45, 90),   # violet — the wash
    "tom": (60, 50, 8),       # yellow — the round mids
    "perc": (8, 55, 20),      # green — the toys
}
