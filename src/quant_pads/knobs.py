# Copyright (C) 2026 Krzysztof Suchcicki
# SPDX-License-Identifier: AGPL-3.0-or-later

"""One feel for the eight knobs in every mode.

The knobs have no clicks and report 1024 ticks per turn, so a step has to be
made up. It always depends on how far a knob turns, never on time or speed:
timed repeats ran on until the hand stopped and overshot.

A value (volume, EQ, a Jam sound) covers its range in about one turn.
Brightness takes 0.4 of a turn, because unlocking needs the whole sweep. A choice (slot, monitor, a game's setting) takes about a tenth of a
turn. The jog wheel has real clicks and doesn't come through here.
"""

PERCENT = 10      # ticks per 1% of volume
DIM = 8           # ticks per 2% of brightness
CHOICE = 96       # ticks per choice
REST = 0.18       # a knob this long at rest forgets a partial step


class Knobs:
    def __init__(self):
        self._turns = {}

    def clear(self) -> None:
        self._turns.clear()

    def value(self, idx, delta, travel, now, target=None) -> int:
        """Steps of `travel` ticks each. A partial turn never carries over
        to another target."""
        return self._steps(idx, delta, travel, travel, now, target)

    def choice(self, idx, delta, now) -> int:
        """The first step comes at two thirds of the way, so it feels prompt.
        Going back takes a third, so a shaky finger can't flip between two."""
        return self._steps(idx, delta, CHOICE, CHOICE * 2 // 3, now, None)

    def _steps(self, idx, delta, travel, first, now, target):
        last, previous, ticks = self._turns.get(idx, (0.0, None, 0))
        if now - last >= REST or previous != target:
            ticks = 0
        ticks += delta
        steps = 0
        if abs(ticks) >= first:
            steps = (abs(ticks) - first) // travel + 1
            if ticks < 0:
                steps = -steps
        self._turns[idx] = now, target, ticks - steps * travel
        return steps
