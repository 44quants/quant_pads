# Copyright (C) 2025 Krzysztof Suchcicki
# SPDX-License-Identifier: GPL-3.0-or-later

"""Jam presets in MK2 report order, top left to bottom right."""

from . import synth as s

HATS = 0


def voice(label, fn, *, pan=0.5, gain=1.0, group=-1, grab=False, **kw):
    return dict(label=label, fn=fn, pan=pan, gain=gain, group=group, grab=grab or group >= 0, kw=kw)


def kit(name, color, accents, fills, kick, snare, closed, opened):
    # Both hands get a full kit. The mirrored copies have independent
    # knob edits (stored by pad index), and all four hats share a pedal.
    core = [kick, snare, closed, opened]
    return dict(name=name, color=color, pads=accents + fills + core[::-1] + core)


# Static gains calibrated across takes at FixVel and all three DynVel
# layers. Compare the first 400 ms with K-weighting after pan and tanh.
# Keep the backbeat forward and leave space for repeated hats and fills.
def hats(tune, length, closed_gain=0.74, open_gain=0.41):
    return [
        voice(label, s.hat_acoustic, group=HATS, tune=tune, decay=length,
              pan=0.58, gain=gain, open_hat=opened)
        for label, gain, opened in (("HAT", closed_gain, 0), ("OPEN", open_gain, 1))
    ]


def metals(tune, length, plate=0):
    return [
        voice("CRASH", s.cymbal_acoustic, grab=True, pan=0.32,
              tune=tune, gain=0.39 if plate else 0.32, decay=length, plate=plate),
        voice("RIDE", s.ride_acoustic, grab=True, pan=0.68,
              tune=tune, gain=0.55 if plate else 0.82, decay=length, plate=plate),
    ]


def hit(label, sample, **kw):
    return voice(label, s.recorded, sample=sample, **kw)


def layer(label, sample, body, blend, **kw):
    return voice(label, s.layered, sample=sample, body=body, blend=blend, **kw)


def fills(labels, samples, pitches, gains, **kw):
    return [hit(label, sample, tune=pitch, pan=pan, gain=gain, **kw)
            for label, sample, pitch, gain, pan in zip(
                labels.split(), samples.split(), pitches, gains, (0.32, 0.44, 0.56, 0.68),
                strict=True)]


def dusty(label, sample, **kw):
    return voice(label, s.dust, source=s.recorded, sample=sample, **kw)


KITS = [
    kit("ACOUSTIC", (80, 55, 10), metals(0.94, 1.04) + [
        hit("RIM", "rim"),
        hit("GHOST", "snare", soft=True, decay=0.67, gain=0.37),
    ], fills("RACK MID FLOOR LOW", "rack rack floor floor", (1.36, 1.08, 1, 0.81),
             (0.92, 0.88, 0.83, 0.81)),
        hit("KICK", "bass", tune=0.81, decay=0.55, attack=0.85, gain=0.91),
        hit("SNARE", "snare", tune=0.97, gain=1.04),
        *hats(0.92, 1)),

    kit("TECHNO-9", (96, 42, 3), metals(1.13, 0.7, plate=1) + [
        hit("RIM", "rim", tune=1.15),
        hit("CLAP", "clap", tune=1.16, decay=0.72, drive=0.48),
    ], fills("HI MID LOW SUB", "rack rack floor floor", (1.65, 1.26, 1, 0.72),
             (0.74, 0.66, 0.61, 0.58), decay=0.52, drive=0.84),
        layer("KICK", "cajon", s.kick_909, 0.52, click=1.18, decay=0.88, drive=0.57, gain=0.53),
        layer("SNARE", "tight", s.backbeat, 1.1, tune=1.11, spread=0.12,
              snappy=0.77, decay=0.82, drive=0.64, gain=0.84),
        *hats(1.13, 0.77, 0.81, 0.44)),

    kit("BOX-8", (90, 20, 4), [
        voice("CYM", s.cymbal_acoustic, grab=True, pan=0.35, gain=0.32, decay=0.8),
        hit("BELL", "bell", pan=0.62, gain=0.68),
        hit("RIM", "rim"),
        layer("CLAP", "clap", s.clap, 0.85),
    ], [layer(label, "rack", s.tom, 0.38, tune=tune, decay=0.93, pan=pan, gain=gain)
        for label, tune, pan, gain in zip(
            ("HI", "MID", "LOW", "DEEP"), (1.55, 1.24, 1, 0.78),
            (0.32, 0.44, 0.56, 0.68), (0.79, 0.65, 0.57, 0.53), strict=True)],
        layer("KICK", "bass", s.kick_808, 0.36, tune=0.94, decay=1.15, drive=0.12, gain=0.66),
        layer("SNARE", "snare", s.snare_808, 0.78, tone=0.64, snappy=0.58),
        *hats(1, 1)),

    kit("BOOM BAP", (76, 19, 51), [
        voice("CRASH", s.cymbal_acoustic, grab=True, tune=0.78,
              decay=0.53, gain=0.32),
        hit("TAMB", "tamb", tune=0.78, gain=0.45),
        hit("STICK", "stick", tune=0.79, gain=0.95),
        dusty("CLAP", "clap", tune=0.83, decay=0.89, gain=0.86),
    ], [
        dusty("TOM", "rack", tune=1.09, decay=0.57, gain=0.61),
        dusty("FLOOR", "floor", tune=0.81, decay=0.64, gain=0.56),
        dusty("GHOST", "tight", soft=True, tune=0.83, gain=0.26, decay=0.42),
        layer("SUB", "bass", s.kick_808, 0.33, tune=0.82, decay=0.72, gain=0.81),
    ], dusty("KICK", "bass", tune=0.73, decay=0.39, gain=0.65),
        dusty("SNARE", "tight", tune=0.86, decay=0.69, gain=0.65),
        *hats(0.74, 0.63)),

    kit("PERCUSSION", (9, 75, 29), [
        hit("TAMB", "tamb", pan=0.35, gain=0.50),
        hit("BELL", "bell", tune=0.79, pan=0.63, gain=0.7),
        hit("CLAVE", "clave", gain=1.05),
        hit("CLAP", "clap", tune=0.94, decay=0.77),
    ], fills("BONGO QUIN CONGA TUMBA", "bongo quinto conga tumba", (1, 1, 1, 1),
             (0.95, 0.56, 0.66, 0.7)),
        hit("BASS", "cajon", tune=0.88),
        hit("SLAP", "slap", decay=0.86),
        hit("SHAKE", "shaker", group=HATS, gain=0.75),
        hit("SWISH", "swish", group=HATS, tune=0.93, gain=0.52)),

    kit("ELECTRO", (5, 65, 87), [
        voice("CYM", s.cymbal_acoustic, grab=True, plate=1, tune=1.18, decay=0.58, gain=0.39),
        hit("BELL", "bell", tune=1.24, decay=0.53, gain=0.68),
        layer("ZAP", "stick", s.zap, 0.51, pitch=0.24, gain=0.49),
        hit("CLAP", "clap", tune=1.3, decay=0.58),
    ], [layer(f"FX{i+1}", "muted", s.blip, 0.72, pitch=pitch, rate=pitch*2,
              gain=gain, pan=0.32 + i*0.12)
        for i, (pitch, gain) in enumerate(((0.74, 0.51), (0.56, 0.53), (0.37, 0.57), (0.28, 0.6)))],
        layer("KICK", "cajon", s.punch, 0.51, tune=1.13, sweep=4.2, decay=0.62, drive=0.71, gain=0.73),
        layer("SNARE", "snare", s.snare_808, 0.86, tune=1.23, tone=0.35, snappy=0.92, decay=0.67, gain=1.1),
        *hats(1.18, 0.66, 0.85, 0.46)),

    kit("HOUSE", (35, 18, 95), metals(1.02, 0.88, plate=1) + [
        hit("SHAKE", "shaker", pan=0.36, gain=0.74),
        hit("TAMB", "tamb", pan=0.67, gain=0.47),
    ], [
        hit("HI", "quinto", pan=0.35, decay=0.73, gain=0.53),
        hit("LOW", "conga", pan=0.62, decay=0.87, gain=0.64),
        hit("RIM", "rim", tune=0.94),
        hit("CLAP", "clap", decay=1.14),
    ], layer("KICK", "bass", s.punch, 0.5, tune=0.96, sweep=1.92, decay=1.07, attack=0.35, gain=0.66),
        layer("STACK", "clap", s.backbeat, 1.23, spread=1.16, snappy=1.13, drive=0.22, gain=0.69),
        *hats(1.04, 1.19)),

    kit("TOYBOX", (89, 11, 76),
        fills("C5 A4 G4 E4", "high high high marimba",
              (2/3, 0.56123, 0.5, 0.62996), (0.39, 0.36, 0.35, 0.38), decay=0.89),
        fills("D4 C4 A3 G3", "marimba marimba marimba marimba",
              (0.56123, 0.5, 0.42045, 0.37458), (0.38, 0.37, 0.35, 0.34), decay=0.69),
        layer("KICK", "cajon", s.punch, 0.75, tune=1.234, sweep=3.5, decay=0.54, drive=0.08, gain=0.81),
        hit("POP", "muted", tune=1.14, decay=0.74, gain=1.14),
        hit("TICK", "clave", group=HATS, tune=1.26, gain=1.06),
        hit("DING", "high", group=HATS, gain=0.38)),
]
DEFAULT_KIT = 0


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
