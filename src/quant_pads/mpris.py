# Copyright (C) 2025 Krzysztof Suchcicki
# SPDX-License-Identifier: GPL-3.0-or-later

"""MPRIS media control over gdbus (no dependencies).

Picks the player that is actually the audio source — a live
(uncorked) sink-input beats a Playing claim, since a muted tab can
sit at Playing while feeding nothing — and the target sticks to the
last active or commanded player while everything is paused. Exposes
metadata/status/queries plus the transport calls used by the Hypr
Audio mode (play-pause, next/previous, seek).
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import time


def _env() -> dict:
    env = dict(os.environ)
    env.setdefault("DBUS_SESSION_BUS_ADDRESS",
                   f"unix:path=/run/user/{os.getuid()}/bus")
    return env


def _call(dest: str, method: str, *args: str,
          path: str = "/org/mpris/MediaPlayer2",
          iface: str = "org.mpris.MediaPlayer2.Player") -> str:
    try:
        out = subprocess.run(
            ["gdbus", "call", "--session", "--dest", dest,
             "--object-path", path, "--method", iface + "." + method,
             *args],
            capture_output=True, text=True, timeout=3, env=_env())
        return out.stdout
    except (OSError, subprocess.TimeoutExpired):
        return ""


def _get(dest: str, prop: str,
         iface: str = "org.mpris.MediaPlayer2.Player") -> str:
    return _call(dest, "Get", "org.mpris.MediaPlayer2.Player", prop,
                 iface="org.freedesktop.DBus.Properties")


def players() -> list[str]:
    """MPRIS bus names, sorted."""
    out = subprocess.run(
        ["gdbus", "call", "--session", "--dest", "org.freedesktop.DBus",
         "--object-path", "/org/freedesktop/DBus",
         "--method", "org.freedesktop.DBus.ListNames"],
        capture_output=True, text=True, timeout=3, env=_env()).stdout
    return sorted(
        n for n in re.findall(r"'([^']+)'", out)
        if n.startswith("org.mpris.MediaPlayer2."))


def _norm(s: str) -> str:
    return "".join(c for c in s.lower() if c.isalnum())


_last_player: str | None = None   # last active or commanded player
_prev_active: set[str] = set()    # candidates seen by the last pick
_stream_at = 0.0
_stream_cache: tuple = ()


def _sink_inputs() -> tuple:
    """(({normalized app tokens}, corked), ...) per sink-input, ~1s
    cached — pick_player() is consulted several times a tick."""
    global _stream_at, _stream_cache
    now = time.time()
    if now - _stream_at < 1.0:
        return _stream_cache
    try:
        out = subprocess.run(
            ["pactl", "-f", "json", "list", "sink-inputs"],
            capture_output=True, text=True, timeout=3).stdout
        inputs = []
        for i in json.loads(out):
            p = i.get("properties") or {}
            toks = {_norm(p[k]) for k in
                    ("application.id", "application.name", "node.name")
                    if p.get(k)}
            inputs.append((toks, bool(i.get("corked"))))
        _stream_cache = tuple(inputs)
    except (OSError, json.JSONDecodeError, subprocess.TimeoutExpired):
        _stream_cache = ()
    _stream_at = now
    return _stream_cache


def pick_player() -> str | None:
    """The audio source under control.

    Candidates: a player with a live (uncorked) sink-input, or one
    claiming Playing that isn't all-corked — a muted tab reports
    Playing while feeding nothing, and its corked stream gives it
    away. The candidate that most recently appeared wins ("lastly
    launched"), else the last controlled one still live, else the
    first. With nothing live the target sticks to the last player
    while it's registered, else falls back to the first.
    """
    global _last_player, _prev_active
    names = players()
    if not names:
        return None
    playing = [n for n in names if "Playing" in status(n)]
    inputs = _sink_inputs()
    active = []
    for n in names:
        head = _norm(n.removeprefix("org.mpris.MediaPlayer2.")
                     .split(".", 1)[0])[:5]
        corked = [c for toks, c in inputs
                  if any(head in t for t in toks)]
        if (corked and not all(corked)) or \
                (n in playing and not (corked and all(corked))):
            active.append(n)
    new = [n for n in active if n not in _prev_active]
    _prev_active = set(active)
    if new:
        pick = new[0]
    elif _last_player in active:
        pick = _last_player
    elif active:
        pick = active[0]
    elif _last_player in names:
        pick = _last_player
    else:
        pick = names[0]
    if pick in active:
        _last_player = pick
    return pick


def status(name: str) -> str:
    out = _get(name, "PlaybackStatus")
    m = re.search(r"'([^']+)'", out)
    return m.group(1) if m else ""


def playing() -> bool:
    p = pick_player()
    return p is not None and status(p) == "Playing"


def metadata() -> dict:
    """{title, artist, album, player} of the picked player ('' fields)."""
    p = pick_player()
    if not p:
        return {}
    out = _get(p, "Metadata")

    def field(key: str) -> str:
        m = re.search(
            r"'" + key + r"':\s*<(?:\[[^\]]*\]|'([^']*)')>", out)
        if not m:
            return ""
        val = m.group(1)
        if val is None:                    # list value (artist)
            inner = re.search(
                r"'" + key + r"':\s*<\[([^\]]*)\]>", out)
            if inner:
                vals = re.findall(r"'([^']*)'", inner.group(1))
                val = ", ".join(v for v in vals if v)
        return val or ""

    length = 0.0
    # gdbus prints int64 as '<int64 202980000>' — match digits after
    # the type name, not the '64' inside it
    m = re.search(r"'mpris:length':\s*<(?:u?int64\s+)?(-?\d+)\s*>", out)
    if m:
        length = max(0.0, int(m.group(1)) / 1e6)
    t = re.search(r"'mpris:trackid':\s*<objectpath\s+([^>\s]+)\s*>", out)
    return {
        "title": field("xesam:title"),
        "artist": field("xesam:artist"),
        "album": field("xesam:album"),
        "player": p.rsplit(".", 1)[-1],
        "length": length,
        "trackid": t.group(1) if t else "",
    }


def position() -> float | None:
    """Playback position in seconds (MPRIS Position, µs)."""
    p = pick_player()
    if not p:
        return None
    m = re.search(r"(-?\d+)\s*>", _get(p, "Position"))
    return int(m.group(1)) / 1e6 if m else None


def _player_call(method: str, *args: str) -> bool:
    global _last_player
    p = pick_player()
    if not p:
        return False
    _last_player = p            # commanding a player makes it the target
    _call(p, method, *args)
    return True


def play_pause() -> bool:
    return _player_call("PlayPause")


def next_track() -> bool:
    return _player_call("Next")


def prev_track() -> bool:
    return _player_call("Previous")


def seek(secs: float) -> bool:
    """Relative seek, seconds (MPRIS Seek takes a µs offset)."""
    return _player_call("Seek", str(int(secs * 1_000_000)))


def set_position(trackid: str, secs: float) -> bool:
    """Absolute seek, seconds (MPRIS SetPosition: trackid + µs).
    Some players ignore relative Seek but honor this."""
    if not trackid:
        return False
    return _player_call("SetPosition", trackid,
                        str(int(secs * 1_000_000)))
