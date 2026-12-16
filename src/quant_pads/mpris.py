# Copyright (C) 2025 Krzysztof Suchcicki
# SPDX-License-Identifier: GPL-3.0-or-later

"""MPRIS media control over gdbus (no dependencies).

Picks the player that is Playing, else the first registered one, and
exposes metadata/status/queries plus the transport calls used by the
Hypr Audio mode (play-pause, next/previous, seek).
"""

from __future__ import annotations

import os
import re
import subprocess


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


def pick_player() -> str | None:
    """The player that is Playing, else the first one."""
    names = players()
    if not names:
        return None
    return next((n for n in names if "Playing" in status(n)), names[0])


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
    p = pick_player()
    if not p:
        return False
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
