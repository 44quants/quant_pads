# Copyright (C) 2026 Krzysztof Suchcicki
# SPDX-License-Identifier: AGPL-3.0-or-later

"""What all connected controllers have in common.

Every controller runs its own App with its own mode, screens and knobs. The
desktop, the agents, the recorder and the player exist only once, so each App
keeps them here. Whichever App polls first does it for all of them.
"""

import threading


class Desk:
    def __init__(self):
        self.values = {}
        self.making = threading.RLock()     # two loops can ask for a new value
        self.polling = threading.Lock()     # one poll at a time, the rest skip


class Shared:
    """An attribute of App that lives on its desk."""

    def __init__(self, make):
        self.make = make

    def __set_name__(self, owner, name):
        self.name = name

    def __get__(self, app, owner=None):
        if app is None:
            return self
        desk = app.desk
        try:
            return desk.values[self.name]
        except KeyError:
            with desk.making:
                if self.name not in desk.values:
                    desk.values[self.name] = self.make()
                return desk.values[self.name]

    def __set__(self, app, value):
        app.desk.values[self.name] = value
