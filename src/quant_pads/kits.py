# Copyright (C) 2025 Krzysztof Suchcicki
# SPDX-License-Identifier: GPL-3.0-or-later

"""Kit definitions for Jam — data, not code.

Pad positions are FIXED across kits (muscle memory is the point),
in Maschine report-index order — idx 0 = pad 13 (top-left) ...
idx 12 = pad 1 (bottom-left):

    0:crash   1:ride    2:perc-2   3:perc-3
    4:tom-hi  5:tom-mid 6:tom-lo   7:cowbell
    8:rimshot 9:clap   10:shaker  11:tambourine
   12:kick   13:snare  14:hat-cl  15:hat-op

Choke groups: hats share one (closed chokes open), crash/ride share
one except in ACOUSTIC. Negative group = never choked.
"""

from __future__ import annotations

from . import synth

HATS = 0
CYMBALS = 1
RIDE = 2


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
            v(synth.clap, 0.5, gain=1.5),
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
            v(synth.cymbal_acoustic, 0.3, CYMBALS, tune=0.9,
              sustain=1.3, gain=0.9),
            v(synth.ride_acoustic, 0.68, RIDE, gain=0.85),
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
            v(synth.kick_acoustic, 0.5, decay=0.56),
            v(synth.snare_acoustic, 0.5),
            v(synth.hat_acoustic, 0.66, HATS, tune=0.92, gain=1.2),
            v(synth.hat_acoustic, 0.7, HATS, tune=0.92, open_hat=1.0,
              gain=1.2),
        ),
    },
    {
        "name": "PERCUSSION",
        "color": (10, 70, 25),         # green, the latin shelf
        "pads": lay(
            v(synth.cymbal_acoustic, 0.35, CYMBALS, sustain=1.0,
              gain=0.8),
            v(synth.cymbal_acoustic, 0.65, CYMBALS, tune=1.2,
              sustain=0.9, decay=0.7, gain=0.8),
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
    {
        "name": "TECHNO-9",
        "color": (90, 45, 0),          # industrial hot orange
        "pads": lay(
            v(synth.cymbal, 0.35, CYMBALS, tune=1.1, sustain=1.3,
              decay=0.8),
            v(synth.cymbal, 0.65, CYMBALS, tune=1.3, sustain=1.0,
              decay=0.5),
            v(synth.claves, 0.6, tune=1.1, gain=0.9),
            v(synth.rimshot, 0.55, tune=1.2),
            v(synth.tom, 0.4, pitch=1.45, decay=0.8),
            v(synth.tom, 0.47, pitch=1.15, decay=0.8),
            v(synth.tom, 0.53, pitch=0.9, decay=0.8),
            v(synth.cowbell, 0.62, tune=1.1, gain=0.9),
            v(synth.rimshot, 0.4, tune=1.05),
            v(synth.clap, 0.5, tune=1.1, gain=1.3),
            v(synth.shaker, 0.58, tune=1.2, gain=1.2),
            v(synth.tambourine, 0.62, tune=1.2, gain=1.0),
            v(synth.kick_909, 0.5),
            v(synth.snare_808, 0.5, tune=1.06, tone=0.8, snappy=0.6),
            v(synth.hat_closed, 0.66, HATS, tune=1.1, decay=0.75,
              gain=1.4),
            v(synth.hat_open, 0.7, HATS, tune=1.1, decay=0.8,
              gain=1.4),
        ),
    },
    {
        "name": "BOOM BAP",
        "color": (55, 30, 50),         # dusty mauve
        "pads": lay(
            v(synth.cymbal_acoustic, 0.35, CYMBALS, tune=0.75,
              sustain=0.9, gain=0.7),
            v(synth.cymbal_acoustic, 0.65, CYMBALS, tune=0.9,
              sustain=0.8, decay=0.6, gain=0.7),
            v(synth.claves, 0.6, tune=0.9),
            v(synth.cowbell, 0.55, tune=0.75, gain=0.8),
            v(synth.tom_acoustic, 0.4, pitch=1.2, decay=0.7),
            v(synth.tom_acoustic, 0.47, pitch=0.95, decay=0.7),
            v(synth.tom_acoustic, 0.54, pitch=0.75, decay=0.7),
            v(synth.cowbell, 0.62, tune=0.7, gain=0.7),
            v(synth.rimshot, 0.4, tune=0.8),
            v(synth.clap, 0.5, tune=0.75, gain=1.2),
            v(synth.shaker, 0.58, tune=0.85, gain=1.1),
            v(synth.tambourine, 0.62, tune=0.8, gain=0.9),
            # fat but tight: short decay, soft click, tuned a touch low
            v(synth.kick_808, 0.5, tune=0.92, decay=0.55, attack=0.3,
              gain=1.1),
            # the crack: acoustic snare tuned down, wires short
            v(synth.snare_acoustic, 0.5, tune=0.88, decay=0.7,
              snappy=0.6, gain=1.05),
            # dull dark hats
            v(synth.hat_acoustic, 0.66, HATS, tune=0.7, decay=0.8,
              gain=1.1),
            v(synth.hat_acoustic, 0.7, HATS, tune=0.7, decay=0.7,
              open_hat=1.0, gain=1.1),
        ),
    },
    {
        "name": "ELECTRO",
        "color": (20, 60, 70),         # chrome cyan
        "pads": lay(
            v(synth.cymbal, 0.35, CYMBALS, tune=1.25, sustain=1.0,
              decay=0.6, gain=0.8),
            v(synth.cymbal, 0.65, CYMBALS, tune=1.4, sustain=0.8,
              decay=0.5, gain=0.8),
            v(synth.claves, 0.6, tune=1.3),
            v(synth.cowbell, 0.55, tune=1.25, gain=0.9),
            v(synth.tom, 0.4, pitch=1.6, decay=0.6),
            v(synth.tom, 0.47, pitch=1.3, decay=0.6),
            v(synth.tom, 0.53, pitch=1.0, decay=0.6),
            v(synth.cowbell, 0.62, tune=1.4, gain=0.85),
            v(synth.rimshot, 0.4, tune=1.3),
            v(synth.clap, 0.5, tune=1.2, gain=1.2),
            v(synth.shaker, 0.58, tune=1.4, gain=1.2),
            v(synth.tambourine, 0.62, tune=1.35, gain=1.0),
            # thin tight snap: tuned up, short, click forward
            v(synth.kick_909, 0.5, tune=1.2, decay=0.6, click=0.8,
              drive=0.1),
            v(synth.snare_808, 0.5, tune=1.2, tone=0.3, snappy=0.75),
            v(synth.hat_closed, 0.66, HATS, tune=1.3, decay=0.6,
              gain=1.3),
            v(synth.hat_open, 0.7, HATS, tune=1.3, decay=0.65,
              gain=1.3),
        ),
    },
    {
        "name": "HOUSE",
        "color": (70, 10, 60),         # club purple
        "pads": lay(
            v(synth.cymbal_acoustic, 0.35, CYMBALS, sustain=1.2),
            # the ride is the star of this kit: bright and long
            v(synth.cymbal_acoustic, 0.65, CYMBALS, tune=1.2,
              sustain=1.15, decay=0.9, gain=1.1),
            v(synth.claves, 0.6),
            v(synth.cowbell, 0.55, tune=1.05),
            v(synth.tom, 0.4, pitch=1.35, decay=0.9),
            v(synth.tom, 0.47, pitch=1.1, decay=0.9),
            v(synth.tom, 0.53, pitch=0.9, decay=0.9),
            v(synth.cowbell, 0.62, tune=0.9),
            v(synth.rimshot, 0.4),
            # the house clap is everything
            v(synth.clap, 0.5, gain=1.6),
            v(synth.shaker, 0.58, gain=1.2),
            v(synth.tambourine, 0.62, gain=1.1),
            # deep round: tuned low, long, soft attack
            v(synth.kick_808, 0.5, tune=0.9, decay=1.3, attack=0.35,
              gain=1.05),
            v(synth.snare_808, 0.5, tone=0.45, snappy=0.55),
            v(synth.hat_closed, 0.66, HATS, decay=0.8, gain=1.3),
            # big open hat
            v(synth.hat_open, 0.7, HATS, decay=1.4, gain=1.5),
        ),
    },
    {
        "name": "TOYBOX",
        "color": (80, 70, 0),          # arcade yellow
        "pads": lay(
            v(synth.zap, 0.35, pitch=0.8),
            v(synth.zap, 0.65, pitch=1.3),
            v(synth.blip, 0.6, pitch=1.6),
            v(synth.blip, 0.55, pitch=2.0),
            v(synth.blip, 0.4, pitch=0.9),
            v(synth.blip, 0.47, pitch=1.1),
            v(synth.blip, 0.53, pitch=1.4),
            v(synth.cowbell, 0.62, tune=1.6),
            v(synth.zap, 0.4, pitch=2.2, gain=0.9),
            v(synth.clap, 0.5, tune=1.4, gain=1.1),
            v(synth.shaker, 0.58, tune=1.6, gain=1.2),
            v(synth.tambourine, 0.62, tune=1.5),
            # still needs a bottom: squelchy zappy kick
            v(synth.kick_909, 0.5, tune=0.85, decay=0.7, drive=0.6,
              click=0.9),
            v(synth.blip, 0.5, pitch=0.6, gain=1.1),
            v(synth.hat_closed, 0.66, HATS, tune=1.5, gain=1.2),
            v(synth.hat_open, 0.7, HATS, tune=1.5, gain=1.2),
        ),
    },
]

# group A-H order as designed: the boxes first, then the rest
_ORDER = ["BOX-8", "TECHNO-9", "ACOUSTIC", "BOOM BAP", "PERCUSSION",
          "ELECTRO", "HOUSE", "TOYBOX"]
KITS.sort(key=lambda k: _ORDER.index(k["name"]))
DEFAULT_KIT = _ORDER.index("ACOUSTIC")


# short display names per pad slot for the peek-mode pad map.
# Positional by default — the slots ARE the layout — but voices that
# fundamentally break the slot family override (a conga is never a
# kick, wherever it sits).
_POSITION_LABELS = [
    "CRASH", "RIDE", "PRC2", "PRC3",
    "TOMH", "TOMM", "TOML", "COWB",
    "RIM", "CLAP", "SHAK", "TAMB",
    "KICK", "SNARE", "HATC", "HATO",
]
_VOICE_LABELS = {
    "conga": "CONGA", "zap": "ZAP", "blip": "BLIP", "claves": "CLAV",
}


def pad_label(kit_idx: int, pad: int) -> str:
    fn = KITS[kit_idx]["pads"][pad]["fn"].__name__
    return _VOICE_LABELS.get(fn, _POSITION_LABELS[pad])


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
