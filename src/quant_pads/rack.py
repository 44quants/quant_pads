# Copyright (C) 2026 Krzysztof Suchcicki
# SPDX-License-Identifier: AGPL-3.0-or-later

"""Every connected controller, each with an App on a thread of its own.

A controller is known by its serial number. It keeps its App while it is
unplugged, so it comes back in the mode it was in, on whatever port.
"""

import sys
import threading

from . import maschine

SCAN_SECS = 2.0


class Rack:
    def __init__(self, make):
        self.make = make                # opened device -> App
        self.units = {}                 # serial -> (App, its thread)
        self._refused = {}              # serial -> the error already logged

    def scan(self) -> None:
        for serial, path in maschine.find_units().items():
            if serial in self.units:
                continue
            try:
                dev = maschine.MaschineMK2(path, serial)
            except OSError as e:
                # A fresh node belongs to root until udev gets to it.
                if self._refused.get(serial) != str(e):
                    self._refused[serial] = str(e)
                    print(f"can't open {path} yet: {e}", file=sys.stderr, flush=True)
                continue
            self._refused.pop(serial, None)
            self.add(dev)

    def add(self, dev) -> None:
        app = self.make(dev)
        thread = threading.Thread(target=app.run, name=f"unit-{dev.serial}", daemon=True)
        self.units[dev.serial] = app, thread
        print(f"Maschine MK2 {dev.serial} on {dev.path}", flush=True)
        thread.start()

    def run(self, stop: threading.Event, search: bool = True) -> None:
        while not stop.wait(SCAN_SECS):
            for serial, (_, thread) in self.units.items():
                if not thread.is_alive():
                    # systemd starts everything again
                    raise RuntimeError(f"controller {serial} stopped working")
            if search:
                self.scan()

    def shutdown(self) -> None:
        """All of them wave at once. One after the other would take longer
        than systemd waits."""
        def leave(app, thread):
            app.stop.set()
            thread.join(1.0)            # its last frame, before the farewell
            app.shutdown()

        leaving = [threading.Thread(target=leave, args=unit, daemon=True)
                   for unit in self.units.values()]
        for t in leaving:
            t.start()
        for t in leaving:
            t.join(4.0)
