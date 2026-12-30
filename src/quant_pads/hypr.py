# Copyright (C) 2026 Krzysztof Suchcicki
# SPDX-License-Identifier: AGPL-3.0-or-later

"""Hyprland queries and dispatches.

This Omarchy Hyprland build inlines dispatches as Lua: the classic
`hyprctl dispatch ...` subcommand does not exist. Use `hyprctl repl '<lua>'`
(the repl injects the `hl` global and the Omarchy `o` table).

Omarchy gives every monitor a block of 10 workspace ids (block 0 -> 1-10,
block 1 -> 11-20, ...). The connector->block map lives in
$XDG_STATE_HOME/omarchy/monitors/workspaces.
"""

from __future__ import annotations

import json
import os
import socket
import subprocess
from dataclasses import dataclass, field

from . import jobs, mpris


def _socket_path(name: str) -> str:
    return os.path.join(
        os.environ.get("XDG_RUNTIME_DIR", f"/run/user/{os.getuid()}"), "hypr",
        os.environ.get("HYPRLAND_INSTANCE_SIGNATURE", "-"), name)


def _request(message: str) -> str | None:
    """Ask the compositor directly, the way hyprctl does on the wire.

    A full desktop poll takes 0.1 ms here against 11 ms for four hyprctl
    processes. None means the request never reached Hyprland, so running
    hyprctl instead is safe. A reply lost after sending returns "":
    repeating a dispatch could close two windows.
    """
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
        sock.settimeout(2)
        try:
            sock.connect(_socket_path(".socket.sock"))
        except OSError:
            return None
        reply = bytearray()
        try:
            sock.sendall(message.encode())
            while chunk := sock.recv(65536):
                reply += chunk
        except OSError:
            return ""
        return reply.decode("utf-8", "replace")


def _hyprctl(*args: str) -> str:
    reply = _request(f"/repl {args[1]}" if args[0] == "repl" else f"j/{args[0]}")
    if reply is not None:
        return reply
    try:
        out = subprocess.run(
            ["hyprctl", *args], capture_output=True, text=True, timeout=5
        )
        return out.stdout
    except (OSError, subprocess.TimeoutExpired):
        return ""


def _repl(lua: str) -> str:
    return _hyprctl("repl", lua)


def _query(*names: str) -> list[str]:
    """One consistent snapshot of several JSON queries."""
    reply = _request("[[BATCH]]" + ";".join(f"j/{n}" for n in names))
    if reply:
        parts = [part for part in reply.split("\n\n\n") if part.strip()]
        if len(parts) == len(names):
            return parts
    return [_hyprctl(n, "-j") for n in names]


# Titles are left out. Agent spinners rewrite them several times a second
# and the regular poll picks them up soon enough.
_EVENTS = {b"workspace", b"focusedmon", b"activewindow", b"openwindow",
           b"closewindow", b"movewindow", b"monitoradded", b"monitorremoved",
           b"moveworkspace"}


def watch(stop, changed) -> None:
    """Call changed() as soon as the desktop layout or focus moves."""
    while not stop.is_set():
        try:
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
                sock.connect(_socket_path(".socket2.sock"))
                sock.settimeout(1)
                pending = b""
                while not stop.is_set():
                    try:
                        chunk = sock.recv(4096)
                    except TimeoutError:
                        continue
                    if not chunk:
                        break
                    *lines, pending = (pending + chunk).split(b"\n")
                    if any(line.split(b">>", 1)[0] in _EVENTS for line in lines):
                        changed()
        except OSError:
            pass
        stop.wait(2)


@dataclass
class Monitor:
    name: str
    block: int            # Omarchy workspace block (0-based)
    active_ws: int        # workspace id currently shown
    focused: bool
    x: int = 0
    y: int = 0
    w: int = 0            # size in the same scaled pixels as the windows
    h: int = 0
    group: str = "?"        # group letter A..H in spatial order (set by poll)


@dataclass
class Client:
    address: str
    pid: int
    workspace_id: int
    klass: str
    title: str
    x: int = 0
    y: int = 0
    w: int = 0
    h: int = 0
    floating: bool = False
    spot: tuple[int, int] | None = None     # x, y without fullscreen, if known
    recent: int = 99            # 0 had the focus last, 1 before that, ...


@dataclass
class State:
    monitors: list[Monitor] = field(default_factory=list)
    ws_windows: dict[int, int] = field(default_factory=dict)   # ws id -> windows
    ws_monitor: dict[int, str] = field(default_factory=dict)   # ws id -> host
    ws_pids: dict[int, set[int]] = field(default_factory=dict)  # ws id -> pids
    ws_klasses: dict[int, set[str]] = field(default_factory=dict)
    clients: list[Client] = field(default_factory=list)
    active_win: str = ""        # address of the focused window


def _state_file() -> str:
    base = os.environ.get(
        "XDG_STATE_HOME", os.path.expanduser("~/.local/state")
    )
    return os.path.join(base, "omarchy", "monitors", "workspaces")


def _blocks() -> dict[str, int]:
    """connector name -> workspace block, from the Omarchy state file."""
    blocks: dict[str, int] = {}
    try:
        with open(_state_file()) as fh:
            for line in fh:
                parts = line.rstrip("\n").split("\t")
                if len(parts) == 3 and parts[1]:
                    blocks[parts[1]] = int(parts[0])
    except OSError:
        pass
    return blocks


def _entries(text: str) -> list[dict]:
    """The objects in a JSON list. One odd entry must not hide the others."""
    rows = json.loads(text or "[]")
    return [row for row in rows if isinstance(row, dict)] if isinstance(rows, list) else []


# address -> x, y before the window went fullscreen
_spots: dict[str, tuple[int, int]] = {}


def poll() -> State:
    """Raises ValueError without an answer, so callers keep the last state."""
    st = State()
    blocks = _blocks()
    monitor_json, ws_json, client_json, active_json = _query(
        "monitors", "workspaces", "clients", "activewindow")

    monitors = [m for m in _entries(monitor_json) if m.get("name")
                and isinstance(m.get("activeWorkspace"), dict)
                and "id" in m["activeWorkspace"]]
    if not monitors:
        raise ValueError("no usable monitor in Hyprland's reply")
    # group letters follow the physical layout, top-left to bottom-right
    monitors.sort(key=lambda m: (m.get("y", 0), m.get("x", 0)))
    for pos, m in enumerate(monitors):
        size = [round(m.get(k, 0) / (m.get("scale") or 1)) for k in ("width", "height")]
        if m.get("transform", 0) % 2:       # turned by 90 degrees
            size.reverse()
        st.monitors.append(
            Monitor(
                name=m["name"],
                block=blocks.get(m["name"], pos),
                active_ws=m["activeWorkspace"]["id"],
                focused=m.get("focused", False),
                x=m.get("x", 0),
                y=m.get("y", 0),
                w=size[0],
                h=size[1],
                group=chr(ord("A") + pos),
            )
        )

    try:
        for ws in _entries(ws_json):
            if ws.get("id", 0) > 0:
                st.ws_windows[ws["id"]] = ws.get("windows", 0)
                st.ws_monitor[ws["id"]] = ws.get("monitor", "")
    except ValueError:
        pass

    global _spots
    spots = {}
    try:
        for c in _entries(client_json):
            ws_id = (c.get("workspace") or {}).get("id", 0)
            cli = Client(
                address=c.get("address", ""),
                pid=c.get("pid", 0),
                workspace_id=ws_id,
                klass=(c.get("class") or "").lower(),
                title=c.get("title") or "",
                x=(c.get("at") or [0, 0])[0],
                y=(c.get("at") or [0, 0])[1],
                w=(c.get("size") or [0, 0])[0],
                h=(c.get("size") or [0, 0])[1],
                floating=bool(c.get("floating")),
                recent=c.get("focusHistoryID", 99),
            )
            # A fullscreen window reports the corner of the monitor. Its place
            # among its neighbors is the one it had before.
            here = (cli.x, cli.y)
            cli.spot = _spots.get(cli.address, here) if c.get("fullscreen") else here
            spots[cli.address] = cli.spot
            st.clients.append(cli)
            # ws_id <= 0 is a special/scratchpad workspace: the jog can
            # reach those windows, but they carry no pad/agent state
            if ws_id <= 0:
                continue
            st.ws_pids.setdefault(ws_id, set()).add(cli.pid)
            st.ws_klasses.setdefault(ws_id, set()).add(cli.klass)
        _spots = spots or _spots    # a failed query looks empty
    except ValueError:
        pass

    try:
        active = json.loads(active_json or "{}")
        st.active_win = active.get("address") or "" if isinstance(active, dict) else ""
    except ValueError:
        pass

    return st


def focus_workspace(slot: int, monitor_name: str | None = None) -> None:
    """Focus workspace slot (1-10) on a monitor, like SUPER+<slot>."""
    arg = (f'{int(slot)}, {json.dumps(monitor_name)}'
           if monitor_name else str(int(slot)))
    _repl(f"o.workspaces.focus({arg})()")


def focus_monitor(monitor_name: str) -> None:
    _repl(f'hl.dispatch(hl.dsp.focus({{ monitor = '
          f'{json.dumps(monitor_name)} }}))')


def focus_window(address: str) -> None:
    """Focus a window by address; switches workspace and monitor as needed."""
    _repl(f'hl.dispatch(hl.dsp.focus({{ window = '
          f'{json.dumps("address:" + address)} }}))')


def close_active() -> None:
    """Close the focused window, like SUPER+W (killactive)."""
    _repl("hl.dispatch(hl.dsp.window.close())")


def close_window(address: str) -> None:
    """Close this window, wherever the focus is."""
    _repl("hl.dispatch(hl.dsp.window.close({ window = "
          f"{json.dumps('address:' + address)} }}))")


def confirm_no_clients() -> bool:
    """Only an explicit empty list confirms the desktop is still empty."""
    try:
        return json.loads(_hyprctl("clients", "-j")) == []
    except json.JSONDecodeError:
        return False


def shutdown() -> None:
    """Power the system off — 'omarchy system shutdown' detaches via
    systemd-run, shows the shutdown cover, closes apps, poweroffs."""
    subprocess.run(["omarchy", "system", "shutdown"],
                   capture_output=True, timeout=5)


def toggle_fullscreen() -> None:
    """Toggle fullscreen on the focused window, like SUPER+F."""
    _repl('hl.dispatch(hl.dsp.window.fullscreen({ mode = "fullscreen" }))')


def move_window_slot(slot: int) -> None:
    """Move the active window to ws slot (1-10) on the focused monitor."""
    _repl(f"o.workspaces.move_window({int(slot)})()")


def move_window_monitor(monitor_name: str) -> None:
    """Move the focused window to the workspace shown on a monitor."""
    _repl(
        'hl.dispatch(hl.dsp.window.move({ monitor = '
        f'{json.dumps(monitor_name)} }}))'
    )


def split_next(address: str, side: str) -> None:
    """The next window opens on this side (l, r, u, d) of the given one."""
    focus_window(address)
    _repl(f'hl.dispatch(hl.dsp.layout("preselect {side}"))')


def resize_window(address: str, w: int, h: int) -> None:
    """Exact size. A tiled window moves the split next to it."""
    _repl('hl.dispatch(hl.dsp.window.resize({ window = '
          f'{json.dumps("address:" + address)}, x = {int(w)}, y = {int(h)} }}))')


def float_window(address: str, x: int, y: int, w: int, h: int) -> None:
    """Float a window at a place on the whole desktop."""
    window = "window = " + json.dumps("address:" + address)
    _repl(f'hl.dispatch(hl.dsp.window.float({{ {window}, action = "enable" }}))')
    resize_window(address, w, h)
    _repl(f"hl.dispatch(hl.dsp.window.move({{ {window}, x = {int(x)}, y = {int(y)} }}))")


def exec_cmd(cmd: str) -> None:
    """Run a shell command in the compositor's context."""
    _repl(f"hl.exec_cmd({json.dumps(cmd)})")


def spawn_terminal() -> None:
    """Open the default terminal on the focused workspace (SUPER+Enter)."""
    _repl('hl.exec_cmd("omarchy-launch-terminal")')


def spawn_browser() -> None:
    """Open the default browser on the focused workspace (SUPER+SHIFT+Enter)."""
    _repl('hl.exec_cmd("omarchy-launch-browser")')


def dictation(action: str) -> None:
    """Push-to-talk dictation: omarchy-dictation start|stop."""
    _repl(f'hl.exec_cmd({json.dumps("omarchy-dictation " + action)})')


def send_enter() -> None:
    """Emulate an Enter keypress in the focused window."""
    _repl('hl.exec_cmd("wtype -k Return")')


def send_key(key: str) -> None:
    """Emulate a key press in the focused window (wtype keysym name)."""
    _repl(f'hl.exec_cmd({json.dumps("wtype -k " + key)})')


def send_space() -> None:
    """Emulate a Space keypress in the focused window."""
    _repl('hl.exec_cmd("wtype -k space")')


def send_shortcut(key: str, window: str) -> bool:
    """Send a key straight to a window — no focus needed.

    `window` is a Hyprland selector: 'address:0x...', 'title:^regex$',
    'class:^regex$'. Returns True if a window matched and accepted it.
    """
    spec = ("{ key = " + json.dumps(key) + ", mods = 0, window = "
            + json.dumps(window) + " }")
    # The repl discards io.write and answers "ok" to any chunk without a
    # value, so only a returned string can report a missing window.
    out = _repl(
        "local r = hl.dispatch(hl.dsp.send_shortcut(" + spec + "));"
        " return r and r.ok and 'sent' or 'fail'")
    return out.strip() == "sent"


def output_volume(delta_pct: int) -> None:
    """Volume +/- on the real output sink, with the Omarchy OSD — the
    same path the keyboard's volume keys take (resolves through DSP
    sinks like qp_eq, which ignore node volume themselves)."""
    if not delta_pct:
        return
    subprocess.run(
        ["omarchy-audio-output-volume", f"{delta_pct:+d}"],
        capture_output=True, timeout=3)


_volume_steps: list[int] = []


def nudge_volume(steps: int) -> None:
    """Queue a volume change. The OSD helper runs a dozen processes, long
    enough to freeze the pads while a wheel is turning."""
    if steps:
        _volume_steps.append(steps)
        jobs.submit("volume", "volume", _apply_volume)


def _apply_volume() -> None:
    total = 0
    while _volume_steps:
        total += _volume_steps.pop(0)
    output_volume(total)


def output_mute() -> None:
    """Mute-toggle on the real output sink + OSD (keyboard path)."""
    subprocess.run(
        ["omarchy-audio-output-volume", "mute-toggle"],
        capture_output=True, timeout=3)


def window_for_app(token: str, title: str = "") -> str | None:
    """Address of a window belonging to a bare streamer (no MPRIS):
    window class contains the app token; if several, prefer the one
    whose title carries the stream's media name."""
    st = poll()
    tok = token.lower()
    cands = [c for c in st.clients if tok in c.klass]
    if title:
        exact = [c for c in cands if title in c.title]
        if exact:
            cands = exact
    return cands[0].address if cands else None


def send_media_play() -> None:
    """Toggle play/pause on the current audio source (YouTube, mpv).

    A media keypress can't reach an unfocused player, so this goes
    through D-Bus — or, for a bare streamer with no MPRIS, its own
    IPC if it has one (mpv cycle pause), else a space key sent
    straight to its window.
    """
    src = mpris.pick_player()
    if src and src.startswith("stream:"):
        if mpris.stream_command(src, ["cycle", "pause"]):
            return
        win = window_for_app(src[7:], mpris.stream_title(src))
        if win and send_shortcut("space", "address:" + win):
            return
    mpris.play_pause()


def seek_stream(secs: float) -> float:
    """Relative seek on a non-MPRIS streamer: its own IPC seek when a
    socket exists (exact seconds), else arrows to its window (mpv
    Left/Right = ±5s). Returns the applied delta, 0.0 if the target
    is MPRIS or the streamer can't be reached."""
    src = mpris.pick_player()
    if not (src and src.startswith("stream:")):
        return 0.0
    if mpris.stream_command(src, ["seek", secs, "relative+exact"]):
        return secs
    win = window_for_app(src[7:], mpris.stream_title(src))
    if not (win and send_shortcut(
            "Right" if secs > 0 else "Left", "address:" + win)):
        return 0.0
    return 5.0 if secs > 0 else -5.0


def track_stream(prev: bool) -> bool:
    """next/prev on a non-MPRIS streamer: its IPC playlist command
    when a socket exists, else mpv's </> keys on its window.
    False if the target is MPRIS."""
    src = mpris.pick_player()
    if not (src and src.startswith("stream:")):
        return False
    if mpris.stream_command(
            src, ["playlist-prev" if prev else "playlist-next"]):
        return True
    win = window_for_app(src[7:], mpris.stream_title(src))
    return bool(win) and send_shortcut(
        "less" if prev else "greater", "address:" + win)
