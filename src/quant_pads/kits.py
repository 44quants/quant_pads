# Copyright (C) 2025 Krzysztof Suchcicki
# SPDX-License-Identifier: GPL-3.0-or-later

"""Jam presets in MK2 report order, top left to bottom right."""

from . import synth as s

HATS, CYMBALS, RIDE = range(3)


def voice(label, fn, *, pan=0.5, gain=1.0, group=-1, **kw):
    return dict(label=label, fn=fn, pan=pan, gain=gain, group=group, kw=kw)


def kit(name, color, accents, fills, kick, snare, closed, opened):
    # Both hands get a full kit. The mirrored copies have independent
    # knob edits (stored by pad index), and all four hats share a pedal.
    core = [kick, snare, closed, opened]
    return dict(name=name, color=color, pads=accents + fills + core[::-1] + core)


def hats(tune, length, *, acoustic=False):
    def hat(opened):
        fn = s.hat_open if opened else s.hat_closed
        kw = {}
        if acoustic:
            fn = s.hat_acoustic
            kw["open_hat"] = float(opened)
        return voice("OPEN" if opened else "HAT", fn, group=HATS,
                     tune=tune, decay=length, pan=0.58,
                     gain=0.68 if opened else 0.81, **kw)
    return hat(False), hat(True)


def metals(tune, length):
    return [
        voice("CRASH", s.cymbal_acoustic, group=CYMBALS, pan=0.32,
              tune=tune, gain=0.63, decay=length),
        voice("RIDE", s.ride_acoustic, group=RIDE, pan=0.68,
              tune=tune, gain=0.82, decay=length),
    ]


def roll(labels, fn, pitches, **kw):
    return [voice(label, fn, tune=pitch, pan=pan, gain=0.83, **kw)
            for label, pitch, pan in zip(labels.split(), pitches,
                                         (0.32, 0.44, 0.56, 0.68), strict=True)]


KITS = [
    kit("BOX-8", (90, 20, 4), [
        voice("CYM", s.cymbal, group=CYMBALS, pan=0.35, gain=0.67),
        voice("BELL", s.cowbell, pan=0.62, gain=0.68),
        voice("RIM", s.rimshot),
        voice("CLAP", s.clap, gain=1.16),
    ], roll("HI MID LOW DEEP", s.tom, (1.55, 1.24, 1, 0.78), decay=0.93),
        voice("KICK", s.kick_808, tune=0.94, decay=1.15, drive=0.12),
        voice("SNARE", s.snare_808, tone=0.64, snappy=0.58, gain=1.1),
        *hats(1, 1)),

    kit("TECHNO-9", (96, 42, 3), metals(1.13, 0.7) + [
        voice("RIM", s.rimshot, tune=1.15),
        voice("CLAP", s.clap, tune=1.16, decay=0.72),
    ], roll("HI MID LOW SUB", s.punch, (4, 3, 2.24, 1.5),
            decay=0.57, sweep=0.65, attack=0.21, drive=0.62),
        voice("KICK", s.kick_909, click=1.18, decay=0.88, drive=0.57),
        voice("SNARE", s.backbeat, tune=1.11, spread=0.12, snappy=0.77,
              decay=0.82, drive=0.64),
        *hats(1.13, 0.77, acoustic=True)),

    kit("ACOUSTIC", (80, 55, 10), metals(0.94, 1.04) + [
        voice("RIM", s.rimshot, tune=0.83),
        voice("GHOST", s.snare_acoustic, snappy=0.24, decay=0.67, gain=0.37),
    ], roll("RACK MID FLOOR LOW", s.tom_acoustic, (1.47, 1.16, 0.91, 0.69),
            decay=0.93),
        voice("KICK", s.kick_acoustic, decay=0.56),
        voice("SNARE", s.snare_acoustic, tune=0.97, gain=1.12),
        *hats(0.92, 1, acoustic=True)),

    kit("BOOM BAP", (76, 19, 51), [
        voice("CRASH", s.cymbal_acoustic, group=CYMBALS, tune=0.78,
              decay=0.53, gain=0.57),
        voice("TAMB", s.tambourine, tune=0.71, gain=0.57),
        voice("STICK", s.claves, tune=0.55, gain=0.75),
        voice("CLAP", s.dust, source=s.clap, tune=0.83, decay=0.89),
    ], [
        voice("TOM", s.dust, source=s.tom_acoustic, tune=1.09, decay=0.57),
        voice("FLOOR", s.dust, source=s.tom_acoustic, tune=0.73, decay=0.64),
        voice("GHOST", s.dust, tune=0.83, gain=0.38, decay=0.42),
        voice("SUB", s.kick_808, tune=0.82, decay=0.72, gain=0.81),
    ], voice("KICK", s.dust, source=s.kick_acoustic, tune=0.88, decay=0.41),
        voice("SNARE", s.dust, tune=0.86, snappy=1.12, decay=0.69),
        *hats(0.74, 0.63, acoustic=True)),

    kit("PERCUSSION", (9, 75, 29), [
        voice("TAMB", s.tambourine, pan=0.35, gain=0.66),
        voice("BELL", s.cowbell, tune=0.79, pan=0.63, gain=0.7),
        voice("CLAVE", s.claves, gain=0.68),
        voice("CLAP", s.clap, tune=0.94, decay=0.77),
    ], roll("BONGO QUIN CONGA TUMBA", s.hand_drum, (1.72, 1.29, 1, 0.77),
            slap=0.31),
        voice("BASS", s.hand_drum, tune=0.46, slap=0.04, decay=1.24),
        voice("SLAP", s.hand_drum, tune=1.21, slap=1, decay=0.65),
        voice("SHAKE", s.shaker, group=HATS, decay=0.62, gain=0.8),
        voice("SWISH", s.shaker, group=HATS, decay=1.72, tune=0.84, gain=0.71)),

    kit("ELECTRO", (5, 65, 87), [
        voice("CYM", s.cymbal, group=CYMBALS, tune=1.18, decay=0.58, gain=0.6),
        voice("BELL", s.cowbell, tune=1.24, decay=0.53, gain=0.68),
        voice("ZAP", s.zap, pitch=0.24, gain=0.64),
        voice("CLAP", s.clap, tune=1.3, decay=0.58),
    ], roll("FX1 FX2 FX3 FX4", s.blip, (0.74, 0.56, 0.37, 0.28)),
        voice("KICK", s.punch, tune=1.13, sweep=4.2, decay=0.62, drive=0.71),
        voice("SNARE", s.snare_808, tune=1.23, tone=0.35, snappy=0.92, decay=0.67),
        *hats(1.18, 0.66)),

    kit("HOUSE", (35, 18, 95), metals(1.02, 0.88) + [
        voice("SHAKE", s.shaker, pan=0.36, gain=0.74),
        voice("TAMB", s.tambourine, pan=0.67, gain=0.57),
    ], [
        voice("HI", s.hand_drum, tune=1.38, pan=0.35, decay=0.73),
        voice("LOW", s.hand_drum, tune=0.92, pan=0.62, decay=0.87),
        voice("RIM", s.rimshot, tune=0.94),
        voice("CLAP", s.clap, decay=1.14),
    ], voice("KICK", s.punch, tune=0.96, sweep=1.92, decay=1.07, attack=0.35),
        voice("STACK", s.backbeat, spread=1.16, snappy=1.13, drive=0.22),
        *hats(1.04, 1.19, acoustic=True)),

    kit("TOYBOX", (89, 11, 76),
        roll("C5 A4 G4 E4", s.mallet, (2, 1.6818, 1.4983, 1.2599),
             ratio=2.76, decay=0.89),
        roll("D4 C4 A3 G3", s.mallet, (1.1225, 1, 0.8409, 0.7492),
             ratio=3.99, decay=0.69),
        voice("KICK", s.punch, tune=1.234, sweep=3.5, decay=0.54, drive=0.08),
        voice("POP", s.hand_drum, tune=1.41, slap=0.78, decay=0.42),
        voice("TICK", s.claves, group=HATS, tune=1.26, gain=0.63),
        voice("DING", s.mallet, group=HATS, tune=3, ratio=2, gain=0.62)),
]
DEFAULT_KIT = 2


def pad_label(kit_idx, pad):
    return KITS[kit_idx]["pads"][pad]["label"]


FAMILY = [
    "cymbal", "cymbal", "perc", "perc",
    "tom", "tom", "tom", "tom",
    "hat", "hat", "snare", "kick",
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
