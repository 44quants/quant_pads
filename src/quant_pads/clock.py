# Copyright (C) 2026 Krzysztof Suchcicki
# SPDX-License-Identifier: AGPL-3.0-or-later

"""Seconds since the epoch that never jump.

NTP can move the system clock by hours shortly after boot. Every gesture,
overlay and poll timer compares against this clock, so a step back cannot
freeze the pads until the old time comes round again. Use time.time() only
against timestamps written by other programs.
"""

import time

_OFFSET = time.time() - time.monotonic()


def now() -> float:
    return _OFFSET + time.monotonic()
