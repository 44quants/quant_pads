# Copyright (C) 2026 Krzysztof Suchcicki
# SPDX-License-Identifier: AGPL-3.0-or-later

"""Signals for individual agent processes, independent of workspace layout."""

from dataclasses import dataclass
from datetime import datetime
import json
import os
import re
import stat
import time

# Only match the outer event header. Never treat a tool result, quoted log
# line, or the end of one assistant item as the end of the user's turn.
_EVENT = re.compile(
    rb'^\s*\{\s*(?:"timestamp"\s*:\s*"([^"]+)"\s*,\s*)?'
    rb'(?:"ordinal"\s*:\s*\d+\s*,\s*)?'
    rb'"type"\s*:\s*"event_msg"\s*,\s*"payload"\s*:\s*\{\s*'
    rb'"type"\s*:\s*"(task_started|task_complete|turn_aborted|turn_cancelled)"'
)
# Only new bytes are read. This caps the first look at a long session, where
# the start of the running turn can be megabytes back.
TAIL_BYTES = 32 * 1024 * 1024
STALE_SECS = 1800


def _start_ticks(pid):
    """Start time of a process in clock ticks, which tells reused PIDs apart."""
    with open(f"/proc/{pid}/stat") as fh:
        return fh.read().rpartition(")")[2].split()[19]


def born(pid):
    """Wall time at which a process started, None when it is gone."""
    try:
        ticks = int(_start_ticks(pid))
    except (OSError, ValueError, IndexError):
        return None
    age = time.clock_gettime(time.CLOCK_BOOTTIME) - ticks / os.sysconf("SC_CLK_TCK")
    return time.time() - age


def one_shot(pid):
    """`opencode run` answers one prompt and exits, so it works while it lives."""
    try:
        with open(f"/proc/{pid}/cmdline", "rb") as fh:
            args = fh.read().split(b"\0")
    except OSError:
        return False
    # Only as the first argument: `opencode --prompt run` is interactive.
    return os.path.basename(args[0]) == b"opencode" and args[1:2] == [b"run"]


def outlived(since, births):
    """Work that began before every process that could be doing it. It was
    left behind by one that got killed."""
    births = [b for b in births if b is not None]
    return bool(births) and since is not None and since < min(births) - 2


def merge(states):
    """(busy, since) of several sessions: the longest work, or the last end."""
    states = list(states)
    if not states:
        return None
    busy = any(b for b, _ in states)
    times = [since for b, since in states if b == busy and since is not None]
    return busy, (min if busy else max)(times, default=None)


def _rollouts(pid):
    """Only session files currently open in this Codex process. Raises
    OSError when that can't be seen."""
    for fd in os.listdir(f"/proc/{pid}/fd"):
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
    since: float | None = None
    size: int = 0


class CodexTurns:
    """Track only file offsets and turn state. poll() gives pid -> (busy,
    since) and leaves out what the heuristics have to judge."""

    def __init__(self):
        self._cursors = {}

    def poll(self, pids, now):
        current = {}
        states = {}
        for pid in pids:
            try:
                paths = list(_rollouts(pid))
            except OSError:
                continue
            # The file is created by the first prompt and stays open. Starting
            # up or typing that prompt isn't work.
            turns = [] if paths else [(False, None)]
            for path in paths:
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
                        live = (cursor.busy and now - info.st_mtime < STALE_SECS
                                and not outlived(cursor.since, [born(pid)]))
                        turns.append((live, cursor.since if live == cursor.busy else None))
                except OSError:
                    continue
            if turns:
                states[pid] = merge(turns)
        self._cursors = current
        return states

    @staticmethod
    def _update(path, size, cursor):
        if size < cursor.size:
            cursor.offset = 0
            cursor.busy = cursor.since = None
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
                cursor.busy = match[2] == b"task_started"
                try:
                    cursor.since = datetime.fromisoformat(match[1].decode()).timestamp()
                except (AttributeError, ValueError):
                    cursor.since = None
                break
            end = pos - 1


CLAUDE_SESSIONS = "~/.claude/sessions"


class ClaudeTurns:
    """The status Claude Code writes down for each of its processes.

    poll() gives pid -> (busy, since) in wall time. A PID without a usable
    file, or with a status other than busy and idle, is left out and falls
    back to the heuristics.
    """

    def __init__(self):
        self._last = {}     # pid -> last answer
        self._idle_at = {}  # pid -> when it was last seen going idle

    def poll(self, pids):
        states = {}
        for pid in pids:
            try:
                state = self._read(pid)
            except ValueError:
                state = self._last.get(pid)     # caught in the middle of a write
            except (OSError, TypeError, KeyError, IndexError, AttributeError):
                state = None
            if state:
                states[pid] = state
        self._last = states
        self._idle_at = {p: at for p, at in self._idle_at.items() if p in pids}
        return states

    def _read(self, pid):
        path = os.path.join(os.path.expanduser(CLAUDE_SESSIONS), f"{pid}.json")
        with open(path, encoding="utf-8") as fh:
            info = json.load(fh)
        if str(info["procStart"]) != _start_ticks(pid):
            return None
        updated = info["statusUpdatedAt"] / 1000
        if info["status"] == "idle":
            self._idle_at[pid] = updated
            return False, updated
        if info["status"] != "busy":
            return None
        # The status can change within a turn, and so can the prompt when one
        # is sent early. The older of the two is where the turn began.
        since = min(updated, info.get("promptedAt", updated + 1) / 1000)
        # A finished background task wakes Claude without a new prompt.
        return True, updated if since < self._idle_at.get(pid, 0) else since


@dataclass
class History:
    """Evidence from one process only. Never transfer it to a new window."""

    io: float = 0.0
    streak: int = 0
    until: float = 0.0
    silent_at: float | None = None
    waiting: bool = False

    def observe(self, now, signal, polls=2, hold=1.25):
        self.streak = self.streak + 1 if signal else 0
        if self.streak >= polls:
            self.until = now + hold
            return True
        return now < self.until


    def waits(self, now, silent, spinning):
        """A busy agent that stopped drawing has a question on the screen.
        Typing the answer isn't work yet, only the spinner is."""
        if not silent:
            self.silent_at = None
        elif self.silent_at is None:
            self.silent_at = now
        elif now - self.silent_at >= SILENT_SECS:
            self.waiting = True
        if spinning:
            self.waiting = False
        return self.waiting


# A working Claude redraws all the time: 1000 B/s and more, never quiet for
# longer than half a second in 45 s of three sessions. Codex stayed above
# 400 B/s through a whole recorded turn and sent nothing before and after.
SILENT_SECS = 10.0
SILENT_BPS = 10.0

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


def track(span, busy, now, since=None):
    """The span after one more poll of the same agent. `since` is when it
    says that this state began, for agents that write it down."""
    if not busy:
        if span and span.end is None:
            return Span(span.start, now if since is None else max(span.start, since))
        return span
    if since is not None:
        return Span(since)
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
