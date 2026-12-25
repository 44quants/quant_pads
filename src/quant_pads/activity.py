# SPDX-License-Identifier: GPL-3.0-or-later
"""Signals for individual agent processes, independent of workspace layout."""

from dataclasses import dataclass
import os
import re
import stat

# Only match the outer event header. Never treat a tool result, quoted log
# line, or the end of one assistant item as the end of the user's turn.
_EVENT = re.compile(
    rb'^\s*\{\s*(?:"timestamp"\s*:\s*"[^"]+"\s*,\s*)?'
    rb'(?:"ordinal"\s*:\s*\d+\s*,\s*)?'
    rb'"type"\s*:\s*"event_msg"\s*,\s*"payload"\s*:\s*\{\s*'
    rb'"type"\s*:\s*"(task_started|task_complete|turn_aborted|turn_cancelled)"'
)
TAIL_BYTES = 2 * 1024 * 1024
STALE_SECS = 1800


def _rollouts(pid):
    """Only session files currently open in this Codex process."""
    try:
        fds = os.listdir(f"/proc/{pid}/fd")
    except OSError:
        return
    for fd in fds:
        try:
            path = os.readlink(f"/proc/{pid}/fd/{fd}")
        except OSError:
            continue
        if "/sessions/" in path and os.path.basename(path).startswith("rollout-") \
                and path.endswith(".jsonl"):
            yield path


@dataclass
class _Cursor:
    offset: int = 0
    busy: bool | None = None
    size: int = 0


class CodexTurns:
    """Track only file offsets and turn state. None means use heuristics."""

    def __init__(self):
        self._cursors = {}

    def poll(self, pids, now):
        current = {}
        states = {}
        for pid in pids:
            for path in _rollouts(pid):
                try:
                    info = os.stat(path, follow_symlinks=False)
                    if not stat.S_ISREG(info.st_mode):
                        continue
                    key = (info.st_dev, info.st_ino)
                    cursor = self._cursors.get(key, _Cursor())
                    if info.st_size != cursor.size:
                        self._update(path, info.st_size, cursor)
                        cursor.size = info.st_size
                    current[key] = cursor
                    if cursor.busy is not None:
                        live = cursor.busy and now - info.st_mtime < STALE_SECS
                        states[pid] = states.get(pid, False) or live
                except OSError:
                    continue
        self._cursors = current
        return states

    @staticmethod
    def _update(path, size, cursor):
        if size < cursor.size:
            cursor.offset = 0
            cursor.busy = None
        # A large tool response alone must not end a known turn.
        start = max(cursor.offset, size - TAIL_BYTES)
        clipped = start > cursor.offset
        with open(path, "rb") as stream:
            stream.seek(start)
            buf = stream.read(size - start)
        # Leave a partial write for the next poll. Walk backwards only
        # until the latest lifecycle marker, skipping large item bodies.
        end = buf.rfind(b"\n")
        if end < 0:
            return
        cursor.offset = start + end + 1
        while end > 0:
            pos = buf.rfind(b"\n", 0, end) + 1
            if pos == 0 and clipped:
                break
            match = _EVENT.match(buf[pos:min(pos+256, end)])
            if match:
                cursor.busy = match[1] == b"task_started"
                break
            end = pos - 1


@dataclass
class History:
    """Evidence from one process only. Never transfer it to a new window."""

    io: float = 0.0
    streak: int = 0
    until: float = 0.0

    def observe(self, now, signal, polls=2, hold=1.25):
        self.streak = self.streak + 1 if signal else 0
        if self.streak >= polls:
            self.until = now + hold
            return True
        return now < self.until


# Of 65 recorded Claude pauses, 37 ended within 5 s and only two more within
# 20 s. The short ones are gaps in the evidence, not finished turns.
RESUME_SECS = 5.0


@dataclass
class Span:
    """One stretch of work. `end` stays None while it is running."""

    start: float
    end: float | None = None

    def elapsed(self, now):
        return max(0.0, (now if self.end is None else self.end) - self.start)


def track(span, busy, now):
    """The span after one more poll of the same agent."""
    if not busy:
        if span and span.end is None:
            return Span(span.start, now)
        return span
    if span and (span.end is None or now - span.end <= RESUME_SECS):
        return Span(span.start)
    return Span(now)


def longest(spans):
    """What a shared workspace shows: running work first, then the last done."""
    running = [s for s in spans if s.end is None]
    if running:
        return min(running, key=lambda s: s.start)
    return max(spans, key=lambda s: s.end, default=None)


def stopwatch(seconds):
    """Up to seven characters: 04:12, 1:04:12, 12h04m, 3d07h."""
    s = max(0, int(seconds))
    if s < 3600:
        return f"{s//60:02d}:{s%60:02d}"
    if s < 36000:
        return f"{s//3600}:{s//60%60:02d}:{s%60:02d}"
    if s < 86400:
        return f"{s//3600}h{s//60%60:02d}m"
    return f"{s//86400}d{s//3600%24:02d}h"
