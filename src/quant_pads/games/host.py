# Copyright (C) 2026 Krzysztof Suchcicki
# SPDX-License-Identifier: AGPL-3.0-or-later

"""Game-owned cues for the robot, scoreboard and Jam engine."""

from dataclasses import dataclass


@dataclass(frozen=True)
class Cue:
    action: str             # next move, up to 17 characters
    hint: str
    headline: str           # above scores, up to 27 characters
    progress: float
    gesture: str = ""


def melody(*ratios, step=0.09, level=0.64):
    return [("game_chime", pitch, level, i * step)
            for i, pitch in enumerate(ratios)]


WELCOME = melody(1, 1.5, step=0.075, level=0.51)
FINISH = melody(1, 1.25, 1.5, 2, 1.875, 2.5, step=0.105)
