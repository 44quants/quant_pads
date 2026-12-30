# Copyright (C) 2026 Krzysztof Suchcicki
# SPDX-License-Identifier: AGPL-3.0-or-later

"""Blocking helpers, off the HID reader and the loop that paints the pads.

Each lane is one thread, so its jobs stay in order. A job that is already
waiting under the same key is replaced: when a knob outruns pw-cli, only
the newest gain is worth sending. Jobs that belong to one of several
controllers name it as their owner, or they would replace each other's.
"""

from collections.abc import Callable
import threading


class Lane:
    def __init__(self, name: str):
        self.name = name
        self._pending: dict[tuple, Callable[[], object]] = {}
        self._ready = threading.Condition()
        self._thread: threading.Thread | None = None

    def submit(self, key: str, job: Callable[[], object], owner=None) -> None:
        with self._ready:
            self._pending[key, id(owner)] = job
            if self._thread is None:
                self._thread = threading.Thread(
                    target=self._run, name=f"lane-{self.name}", daemon=True)
                self._thread.start()
            self._ready.notify()

    def _run(self) -> None:
        while True:
            with self._ready:
                while not self._pending:
                    self._ready.wait()
                waiting = next(iter(self._pending))
                job = self._pending.pop(waiting)
            try:
                job()
            except Exception as e:
                print(f"{waiting[0]} failed: {e}", flush=True)


_lanes: dict[str, Lane] = {}
_lock = threading.Lock()


def submit(lane: str, key: str, job: Callable[[], object], owner=None) -> None:
    with _lock:
        worker = _lanes.get(lane)
        if worker is None:
            worker = _lanes[lane] = Lane(lane)
    worker.submit(key, job, owner)
