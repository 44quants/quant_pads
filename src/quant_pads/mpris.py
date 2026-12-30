# Copyright (C) 2026 Krzysztof Suchcicki
# SPDX-License-Identifier: AGPL-3.0-or-later

"""MPRIS media control over gdbus (no dependencies).

Picks the player that is actually the audio source — a live
(uncorked) sink-input beats a Playing claim, since a muted tab can
sit at Playing while feeding nothing — and the target sticks to the
last active or commanded player while everything is paused. Streams
owned by no MPRIS player count as sources too ('stream:<app>'):
status comes from the corked flag, the title from media.name, the
length is ffprobe'd off the media file in the process's argv, and
position is estimated client-side, re-synced on our own key seeks.
Exposes metadata/status/queries plus the transport calls used by
the Hypr Audio mode (play-pause, next/previous, seek).
"""

from __future__ import annotations

import json
import os
import re
import socket
import subprocess
import threading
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


# GVariant text switches to double quotes as soon as a string contains an
# apostrophe. Matching only '...' showed "Don't Stop" as an empty title.
_LITERAL = r"""(?:'(?:[^'\\]|\\.)*'|"(?:[^"\\]|\\.)*")"""
_ESCAPES = {"a": "\a", "b": "\b", "f": "\f", "n": "\n", "r": "\r",
            "t": "\t", "v": "\v"}


def _unquote(literal: str) -> str:
    def expand(m):
        if code := m[1] or m[2]:
            return chr(int(code, 16)) if int(code, 16) <= 0x10FFFF else "?"
        return _ESCAPES.get(m[3], m[3])
    return re.sub(r"\\(?:u([0-9a-fA-F]{4})|U([0-9a-fA-F]{8})|(.))",
                  expand, literal[1:-1], flags=re.S)


def players() -> list[str]:
    """MPRIS bus names, sorted. A timeout raises, so that a busy bus
    doesn't look like every player closing."""
    try:
        out = subprocess.run(
            ["gdbus", "call", "--session", "--dest", "org.freedesktop.DBus",
             "--object-path", "/org/freedesktop/DBus",
             "--method", "org.freedesktop.DBus.ListNames"],
            capture_output=True, text=True, timeout=3, env=_env()).stdout
    except FileNotFoundError:
        return []               # bare streams still work without gdbus
    return sorted(
        n for n in re.findall(r"'([^']+)'", out)
        if n.startswith("org.mpris.MediaPlayer2."))


def _norm(s: str) -> str:
    return "".join(c for c in s.lower() if c.isalnum())


_pick_lock = threading.RLock()    # the poller and transport share the target
_last_player: str | None = None   # last active or commanded player
_prev_active: set[str] = set()    # candidates seen by the last pick
_stream_at = float("-inf")
_stream_cache: tuple = ()
_stream_clock: dict = {}          # 'stream:app' -> [pos s, since|None, media]
_stream_len: dict = {}            # 'stream:app' -> (media, duration s)


def _sink_inputs() -> tuple:
    """(({normalized app tokens}, corked, app, media_name, pid), ...)
    per sink-input, ~1s cached — pick_player() is consulted several
    times a tick. Virtual nodes (our own qp_eq relay) are skipped.
    pid joins via the client list; /proc/<pid>/cmdline then gives the
    media file."""
    global _stream_at, _stream_cache
    now = time.monotonic()
    if now - _stream_at < 1.0:
        return _stream_cache
    try:
        out = subprocess.run(
            ["pactl", "-f", "json", "list", "clients"],
            capture_output=True, text=True, timeout=3).stdout
        pids = {}
        for c in json.loads(out):
            try:
                pids[str(c["index"])] = int(
                    (c.get("properties") or {})
                    .get("application.process.id", 0))
            except (KeyError, TypeError, ValueError):
                pass
        out = subprocess.run(
            ["pactl", "-f", "json", "list", "sink-inputs"],
            capture_output=True, text=True, timeout=3).stdout
        inputs = []
        for i in json.loads(out):
            p = i.get("properties") or {}
            # The drum engine is always uncorked, even between strikes.
            # Exclude only our tagged stream, preserving other pw-cat users.
            if p.get("node.virtual") == "true" or p.get("node.name") == "quant-pads.drums":
                continue
            toks = {_norm(p[k]) for k in
                    ("application.id", "application.name", "node.name")
                    if p.get(k)}
            inputs.append((
                toks, bool(i.get("corked")),
                p.get("application.id") or p.get("application.name")
                or p.get("node.name") or "",
                p.get("media.name") or "",
                pids.get(str(i.get("client")))))
        _stream_cache = tuple(inputs)
    except (OSError, json.JSONDecodeError, subprocess.TimeoutExpired):
        _stream_cache = ()
    _stream_at = now
    return _stream_cache


def _head(name: str) -> str:
    """'org.mpris.MediaPlayer2.chromium.instance2659' -> 'chromium'."""
    return name.removeprefix("org.mpris.MediaPlayer2.").split(".", 1)[0]


def _stream_claims(names, heads, inputs) -> dict:
    """Sink-inputs belonging to no MPRIS player, keyed by normalized
    app token -> {'corked': all-corked, 'title': media.name}. These
    are real audio sources the bus knows nothing about (mpv without
    an MPRIS plugin, 'Media Viewer', ...)."""
    claims = {}
    for toks, corked, app, media, _pid in inputs:
        if not app:
            continue
        if any(h in t for h in heads.values() for t in toks):
            continue                            # owned by a player
        key = _norm(app)
        if key not in claims or (claims[key]["corked"] and not corked):
            claims[key] = {"corked": corked, "title": media}
    return claims


def pick_player() -> str | None:
    """The audio source under control.

    Sources are MPRIS bus names plus bare streamers — a sink-input
    matching no player is still a real audio source ('stream:<app>').
    Candidates: a source with a live (uncorked) sink-input, or a
    player claiming Playing that isn't all-corked — a muted tab
    reports Playing while feeding nothing, its corked stream gives
    it away. The candidate that most recently appeared wins
    ("lastly launched"), else the last controlled one still live,
    else the first. With nothing live the target sticks to the last
    source while it's registered, else falls back to the first.
    """
    with _pick_lock:
        return _pick_player()


def _pick_player() -> str | None:
    global _last_player, _prev_active
    inputs = _sink_inputs()
    names = players()
    heads = {n: _norm(_head(n))[:5] for n in names}
    claims = _stream_claims(names, heads, inputs)
    names += [f"stream:{a}" for a in sorted(claims)]
    if not names:
        return None
    playing = []
    for n in names:
        if n.startswith("stream:"):
            if not claims[_norm(n[7:])]["corked"]:
                playing.append(n)
        elif "Playing" in status(n):
            playing.append(n)
    active = []
    for n in names:
        if n.startswith("stream:"):
            if not claims[_norm(n[7:])]["corked"]:
                active.append(n)
            continue
        corked = [c for toks, c, _a, _m, _p in inputs
                  if any(heads[n] in t for t in toks)]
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


def stream_title(name: str) -> str:
    """media.name of a 'stream:<app>' source (mpv's is '<title> - mpv');
    '' for real players."""
    if not name.startswith("stream:"):
        return ""
    names = players()
    heads = {n: _norm(_head(n))[:5] for n in names}
    c = _stream_claims(names, heads, _sink_inputs()).get(
        _norm(name[7:]))
    return c["title"] if c else ""


def status(name: str) -> str:
    if name.startswith("stream:"):
        names = players()
        heads = {n: _norm(_head(n))[:5] for n in names}
        c = _stream_claims(names, heads, _sink_inputs()).get(
            _norm(name[7:]))
        return "Playing" if c and not c["corked"] else "Paused"
    out = _get(name, "PlaybackStatus")
    m = re.search(r"'([^']+)'", out)
    return m.group(1) if m else ""


def audible(name: str) -> bool:
    """Truth about audible playback. MPRIS claims lie twice over:
    a muted or backgrounded tab reports Playing while its sink-input
    sits corked, and a closed tab leaves the claim behind with no
    stream at all — the browser's background process keeps the bus
    name (and its last PlaybackStatus) registered after the window
    is gone. Playing means the claim PLUS an uncorked stream:
    corked is the truth about playback."""
    if name.startswith("stream:"):
        return status(name) == "Playing"      # already cork-derived
    if "Playing" not in status(name):
        return False
    head = _norm(_head(name))[:5]
    mine = [c for toks, c, _a, _m, _p in _sink_inputs()
            if any(head in t for t in toks)]
    return bool(mine) and not all(mine)


def playing() -> bool:
    p = pick_player()
    return p is not None and audible(p)


def metadata(p: str | None = None) -> dict:
    """{title, artist, album, player} of the picked source ('' fields)."""
    p = p or pick_player()
    if not p:
        return {}
    if p.startswith("stream:"):
        app = p[7:]
        media, pid = _stream_media(p)
        title = media or app
        if title.lower().endswith(" - " + app):
            title = title[:-(len(app) + 3)]
        return {"title": title, "artist": "", "album": "",
                "player": app, "trackid": "",
                "length": _stream_length(p, media, pid)}
    out = _get(p, "Metadata")

    def field(key: str) -> str:
        m = re.search(rf"'{key}':\s*<(?:({_LITERAL})|\[((?:{_LITERAL}|[,\s])*)\])>", out)
        if not m:
            return ""
        if m[1]:
            return _unquote(m[1])
        return ", ".join(v for v in map(_unquote, re.findall(_LITERAL, m[2])) if v)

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


def _stream_argv(pid: int | None) -> list:
    """argv of a streamer's process ([] when unreadable)."""
    if not pid:
        return []
    try:
        with open(f"/proc/{pid}/cmdline", "rb") as stream:
            return [a for a in stream.read().decode("utf-8", "replace").split("\0") if a]
    except OSError:
        return []


def _stream_path(pid: int | None) -> str | None:
    """Media path/URL of a streamer's process: the last argv of
    /proc/<pid>/cmdline ('mpv --opts -- /path/file.mp4')."""
    args = _stream_argv(pid)
    return args[-1] if len(args) > 1 \
        and not args[-1].startswith("-") else None


_MPV_SOCK = "/tmp/mpvsocket"


def _mpv_exchange(path: str, commands: list[list]) -> dict[int, dict]:
    """Collect complete, matching JSON replies. Events can arrive between them."""
    requests = b"".join(
        json.dumps({"command": cmd, "request_id": i}).encode() + b"\n"
        for i, cmd in enumerate(commands))
    replies = {}
    deadline = time.monotonic() + 0.5
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
            sock.settimeout(0.5)
            sock.connect(path)
            sock.sendall(requests)
            pending = b""
            while len(replies) < len(commands):
                remaining = deadline - time.monotonic()
                if remaining <= 0 or len(pending) > 65536:
                    break
                sock.settimeout(remaining)
                chunk = sock.recv(4096)
                if not chunk:
                    break
                *lines, pending = (pending + chunk).split(b"\n")
                for line in lines:
                    try:
                        reply = json.loads(line)
                    except ValueError:
                        continue
                    if not isinstance(reply, dict) or "error" not in reply:
                        continue
                    idx = reply.get("request_id")
                    if type(idx) is int and 0 <= idx < len(commands):
                        replies[idx] = reply
    except OSError:
        pass
    return replies


def _mpv_query(path: str, *props: str) -> dict:
    replies = _mpv_exchange(path, [["get_property", p] for p in props])
    return {props[i]: r.get("data") for i, r in replies.items()
            if r["error"] == "success"}


def _mpv_sock(pid: int | None) -> str | None:
    """IPC socket of the mpv instance pid: --input-ipc-server= from
    argv when the launcher set one, else the mpv.conf convention
    /tmp/mpvsocket — verified by the instance's own 'pid' property so
    a stale or foreign socket can't impersonate it."""
    if pid is None or pid <= 0:
        return None
    cands = [a.split("=", 1)[1] for a in _stream_argv(pid)
             if a.startswith("--input-ipc-server=")]
    for path in cands + [_MPV_SOCK]:
        if _mpv_query(path, "pid").get("pid") == pid:
            return path
    return None


def _stream_media(name: str) -> tuple[str, int | None]:
    """Use the first live input, falling back to the first paused one."""
    key = _norm(name[7:])
    match = min((row for row in _sink_inputs() if _norm(row[2]) == key),
                key=lambda row: row[1], default=None)
    return (match[3], match[4]) if match else ("", None)


def _stream_pid(name: str) -> int | None:
    return _stream_media(name)[1]


def stream_state(name: str) -> dict:
    """Real playback state of a bare streamer speaking mpv's JSON IPC
    — {'pos': s, 'len': s, 'paused': bool} — {} when it has no IPC
    socket (mpv without --input-ipc-server)."""
    if _norm(name[7:]) != "mpv":
        return {}
    path = _mpv_sock(_stream_pid(name))
    if not path:
        return {}
    q = _mpv_query(path, "time-pos", "duration", "pause")
    out = {}
    if isinstance(q.get("time-pos"), (int, float)):
        out["pos"] = float(q["time-pos"])
    if isinstance(q.get("duration"), (int, float)):
        out["len"] = float(q["duration"])
    if isinstance(q.get("pause"), bool):
        out["paused"] = q["pause"]
    return out


def stream_command(name: str, cmd: list) -> bool:
    """An mpv JSON-IPC command on a bare streamer's socket — True on
    'success'; False with no socket or when mpv errors."""
    path = _mpv_sock(_stream_pid(name))
    if not path:
        return False
    return _mpv_exchange(path, [cmd]).get(0, {}).get("error") == "success"


def _ffprobe(path: str) -> float:
    """Container duration in seconds; 0 when ffprobe can't tell
    (live streams, unreachable URLs)."""
    try:
        out = subprocess.run(
            ["ffprobe", "-v", "error", "-show_entries",
             "format=duration", "-of", "csv=p=0", path],
            capture_output=True, text=True, timeout=5).stdout
        return max(0.0, float(out.strip()))
    except (OSError, ValueError, subprocess.TimeoutExpired):
        return 0.0


def _stream_length(name: str, media: str, pid: int | None) -> float:
    """Track length (s) of a bare streamer — mpv's own 'duration' via
    IPC when the socket exists, else ffprobe on its argv media file;
    cached per media name, unknowns retried every ~30s."""
    hit = _stream_len.get(name)
    if hit and hit[0] == media and (hit[1] or time.monotonic() - hit[2] < 30):
        return hit[1]
    dur = stream_state(name).get("len", 0.0)
    if not dur:
        path = _stream_path(pid)
        dur = _ffprobe(path) if path else 0.0
    _stream_len[name] = (media, dur, time.monotonic())
    return dur


def _stream_position(name: str, now: float | None = None) -> float:
    """Estimated playhead (s) of a bare streamer — a sink-input knows
    no position, so count elapsed time while it's uncorked; our own
    key seeks re-sync it via adjust_stream(). Starts at 0 when the
    stream first appears, resets when the media changes."""
    media, live = "", False
    names = players()
    heads = {n: _norm(_head(n))[:5] for n in names}
    c = _stream_claims(names, heads, _sink_inputs()).get(
        _norm(name[7:]))
    if c:
        media, live = c["title"], not c["corked"]
    now = time.monotonic() if now is None else now
    e = _stream_clock.get(name)
    if e is None or e[2] != media:
        e = [0.0, now if live else None, media]
    elif live:
        e[0] += now - e[1] if e[1] is not None else 0.0
        e[1] = now
    else:
        e[1] = None        # corked — the last uncorked observation
                           # is the last trusted point
    _stream_clock[name] = e
    return e[0]


def adjust_stream(secs: float) -> None:
    """Re-sync the estimated playhead after a key seek we sent to a
    bare streamer's window (hypr.seek_stream reports the delta)."""
    p = pick_player()
    e = _stream_clock.get(p) \
        if p and p.startswith("stream:") else None
    if e:
        e[0] = max(0.0, e[0] + secs)


def position(p: str | None = None) -> float | None:
    """Playback position in seconds (MPRIS Position, µs); for a bare
    stream source the streamer's own time-pos when it has an IPC
    socket, else the client-side estimate."""
    p = p or pick_player()
    if not p:
        return None
    if p.startswith("stream:"):
        st = stream_state(p)
        return st["pos"] if "pos" in st else _stream_position(p)
    m = re.search(r"(-?\d+)\s*>", _get(p, "Position"))
    return int(m.group(1)) / 1e6 if m else None


def _player_call(method: str, *args: str) -> bool:
    global _last_player
    p = pick_player()
    if not p or p.startswith("stream:"):
        return False            # bare streamers get keys, not gdbus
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
