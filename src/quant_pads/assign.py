# Copyright (C) 2026 Krzysztof Suchcicki
# SPDX-License-Identifier: AGPL-3.0-or-later

"""Naming a display button after a hold: what was found on the left LCD, a
keyboard for the jog wheel on the right one. Knows nothing about windows."""

from . import clock, ui

HOLD_SECS = 2.0          # until the dialog opens
SHOW_SECS = 0.4          # shorter is a normal press, longer shows the countdown
IDLE_SECS = 60.0         # a forgotten dialog gives the wheel back
NAME_MAX = 6             # what fits above a button in the cheat sheet
KEYS = ("ABCDEFGHIJKLM", "NOPQRSTUVWXYZ", "0123456789-.+")
_ALL = "".join(KEYS)


def draw_hold(c, font, big, title, held):
    c.clear()
    ui.label(c, 0, 10, 256, title, big, "center")
    ui.meter(c, 28, 34, 200, 8, (held - SHOW_SECS) / (HOLD_SECS - SHOW_SECS))
    ui.label(c, 0, 50, 256, "Keep holding", font, "center")


class Assign:
    """One open dialog. `rows` are (app, detail) pairs. Without any the
    button is about to lose its apps."""

    def __init__(self, button, rows, skipped=(), name="", before=False):
        self.button, self.rows, self.skipped = button, list(rows), list(skipped)
        self.name, self.before = name[:NAME_MAX], before
        self.fresh = bool(name)     # a suggestion, the first letter replaces it
        self.at = 0
        self.touched = clock.now()
        self._note = ("", 0.0)

    @property
    def removing(self):
        return not self.rows

    def expired(self, now):
        return now - self.touched > IDLE_SECS

    def _say(self, text):
        self._note = text, clock.now() + 1.8

    def turn(self, steps):
        self.touched = clock.now()
        self.at = (self.at + steps) % len(_ALL)

    def button_down(self, name):
        """'save', 'cancel' or None while it goes on."""
        self.touched = clock.now()
        if name == "display7":
            return "cancel"
        if name in ("display8", "enter"):
            if self.removing or self.name.strip():
                return "save"
            self._say("Pick a name first")
        elif self.removing:
            self._say("Cancel or remove?")
        elif name == "main":
            self._type(_ALL[self.at])
        elif name == "display5":
            self._type(" ")
        elif name in ("display6", "erase"):
            self.name, self.fresh = self.name[:-1], False
        else:
            self._say("Save or cancel first")
        return None

    def _type(self, ch):
        if self.fresh:
            self.name, self.fresh = "", False
        if len(self.name) >= NAME_MAX:
            self._say(f"{NAME_MAX} letters at most")
        elif ch != " " or self.name:
            self.name += ch

    def lit(self, name):
        return name in (("display7", "display8") if self.removing else
                        ("display5", "display6", "display7", "display8"))

    def draw_left(self, c, font, t):
        n = len(self.rows)
        ui.header(c, font, f"BUTTON {self.button}",
                  "REMOVE" if self.removing else f"{n} APP" + "S"*(n != 1))
        text, until = self._note
        if self.removing:
            lines = ["No apps on this workspace.", "Take its saved apps away?",
                     "Its old command comes back." if self.before else "It will be empty then."]
            for i, line in enumerate(lines):
                ui.label(c, 3, 16 + 10*i, 250, line, font)
        else:
            left = [f"Can't save {name}" for name in self.skipped]
            room = 3
            rows = self.rows + [(line, "") for line in left]
            if len(rows) > room:
                # What gets lost matters more than the full list.
                keep = room - 1 - bool(left)
                rows = (self.rows[:keep] + [(f"+{n - keep} more", "")]*(n > keep)
                        + [(left[0] if len(left) == 1 else f"Can't save {len(left)} apps", "")]
                        * bool(left))
            for i, (name, detail) in enumerate(rows):
                self._row(c, font, 15 + 10*i, name, detail)
        c.fill_rect(3, 46, 250, 1)
        if t < until:
            ui.badge(c, 28, 50, 200, text, font)
        else:
            ui.label(c, 3, 52, 250, "Choose above the right LCD" if self.removing
                     else "Turn the wheel, push = pick", font, "center")

    @staticmethod
    def _row(c, font, y, name, detail):
        step = font.width + 1
        room = 27 - min(len(name), 14) - 1
        while len(detail) > room and "/" in detail.removeprefix("../"):
            # The last folders tell more than the first ones.
            detail = "../" + detail.removeprefix("../").partition("/")[2]
        detail = detail[:room]
        ui.label(c, 3, y, (14 if detail else 27)*step, name, font)
        if detail:
            ui.label(c, 253 - len(detail)*step, y, len(detail)*step, detail, font, "right")

    def draw_right(self, c, font, big, t):
        if self.removing:
            for i, text in ((2, "Cancel"), (3, "Remove")):
                ui.badge(c, i*64 + 2, 0, 60, text, font)
            ui.label(c, 0, 32, 256, "Remove the apps?", big, "center")
            return
        for i, text in enumerate(("Space", "Delete", "Cancel", "Save")):
            ui.badge(c, i*64 + 2, 0, 60, text, font)
        # Six slots. A suggestion is marked as a whole, like selected text.
        step = big.width + 6
        x = (256 - NAME_MAX*step) // 2
        if self.fresh:
            c.fill_rect(x - 1, 14, len(self.name)*step, 18)
        for i in range(NAME_MAX):
            if i < len(self.name):
                c.text(x + i*step + 2, 15, self.name[i], big, not self.fresh)
            elif i > len(self.name) or int(t*3) % 2:
                c.fill_rect(x + i*step + 1, 30, step - 4, 1)
            else:
                c.fill_rect(x + i*step + 1, 28, step - 4, 3)
        for row, keys in enumerate(KEYS):
            for col, ch in enumerate(keys):
                here = row*13 + col == self.at
                kx, ky = 5 + 19*col, 35 + 10*row
                if here:
                    c.fill_rect(kx, ky - 1, 18, 10)
                c.text(kx + 5, ky, ch, font, not here)
