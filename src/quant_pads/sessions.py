# Copyright (C) 2026 Krzysztof Suchcicki
# SPDX-License-Identifier: AGPL-3.0-or-later

"""What each agent is working on: the name of its session.

Two Claudes look the same on the screen until you know that. Agents name
their sessions themselves after the first prompt. Until then, and for agents
that never do, the project folder has to tell them apart.
"""

from contextlib import closing
import glob
import json
import os
import re
import sqlite3
import textwrap

from . import activity, lcd

CODEX_INDEX = "~/.codex/session_index.jsonl"
PAGE_SECS = 2.5
MIN_SECS = 5.0
COLUMNS, ROWS = 17, 2


def _claude(pid):
    path = os.path.join(os.path.expanduser(activity.CLAUDE_SESSIONS), f"{pid}.json")
    with open(path, encoding="utf-8") as fh:
        info = json.load(fh)
    # A derived name is only the folder and two random characters.
    return None if info.get("nameSource") == "derived" else info.get("name")


_index = (None, {})     # file version, thread id -> name


def _codex(pid):
    global _index
    # Sub-agents have threads of their own, all started later.
    paths = sorted(activity._rollouts(pid), key=os.path.basename)
    if not paths:
        return None
    path = os.path.expanduser(CODEX_INDEX)
    info = os.stat(path)
    version = path, info.st_mtime_ns, info.st_size
    if _index[0] != version:
        names = {}
        with open(path, encoding="utf-8") as fh:
            for line in fh:
                try:
                    row = json.loads(line)
                    names[row["id"]] = row["thread_name"]
                except (ValueError, KeyError, TypeError):
                    continue
        _index = version, names
    return _index[1].get(os.path.basename(paths[0])[-42:-6])


def _read(path):
    return closing(sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=0.2))


def _opencode(pid, path):
    # The newest session here that this process can have touched.
    since = (activity.born(pid) or 0) * 1000
    with _read(path) as db:
        row = db.execute(
            "SELECT title FROM session_v2 WHERE directory=? AND parent_id IS NULL"
            " AND time_updated>? ORDER BY time_updated DESC LIMIT 1",
            (os.readlink(f"/proc/{pid}/cwd"), since)).fetchone()
    if row and not re.match(r"(New|Child) session - \d", row[0] or ""):
        return row[0]
    return None


def _devin(pid, folder):
    for lock in glob.glob(folder + "/session_locks/*.lock"):
        with open(lock) as fh:
            if fh.read().strip() != str(pid):
                continue
        with _read(folder + "/sessions.db") as db:
            row = db.execute("SELECT title FROM sessions WHERE id=?",
                             (os.path.basename(lock)[:-5],)).fetchone()
        return row and row[0]
    return None


def title(pid, name, opencode_db, devin_dir):
    """The session's name, else 'in <folder>', else an empty string."""
    text = None
    try:
        if name == "claude":
            text = _claude(pid)
        elif name == "codex":
            text = _codex(pid)
        elif name == "opencode":
            text = _opencode(pid, opencode_db)
        elif name == "devin":
            text = _devin(pid, devin_dir)
    except (OSError, ValueError, AttributeError, sqlite3.Error):
        pass
    if isinstance(text, str) and text.strip():
        return " ".join(text.split())
    try:
        folder = os.readlink(f"/proc/{pid}/cwd")
    except OSError:
        return ""
    if folder in ("/", os.path.expanduser("~")):
        return ""
    return "in " + os.path.basename(folder)


def pages(text):
    """The name in pages of two rows."""
    rows = textwrap.wrap(lcd.display_text(text), COLUMNS)
    return [rows[i:i + ROWS] for i in range(0, len(rows), ROWS)]


def intro(items, elapsed):
    """(agent, rows) to show this long after arriving, None when it's over."""
    for agent, text in items:
        cards = pages(text)
        if not cards:
            continue
        each = max(PAGE_SECS, MIN_SECS / len(cards))
        if elapsed < each * len(cards):
            return agent, cards[int(elapsed / each)]
        elapsed -= each * len(cards)
    return None
