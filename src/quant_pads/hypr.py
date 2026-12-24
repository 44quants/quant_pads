# Copyright (C) 2025 Krzysztof Suchcicki
# SPDX-License-Identifier: GPL-3.0-or-later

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
import subprocess
from dataclasses import dataclass, field

from . import mpris


def _hyprctl(*args: str) -> str:
    try:
        out = subprocess.run(
            ["hyprctl", *args], capture_output=True, text=True, timeout=5
        )
        return out.stdout
    except (OSError, subprocess.TimeoutExpired):
        return ""


def _repl(lua: str) -> str:
    return _hyprctl("repl", lua)


@dataclass
class Monitor:
    name: str
    block: int            # Omarchy workspace block (0-based)
    active_ws: int        # workspace id currently shown
    focused: bool
    x: int = 0
    y: int = 0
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


def poll() -> State:
    st = State()
    blocks = _blocks()

    monitors = json.loads(_hyprctl("monitors", "-j") or "[]")
    # group letters follow the physical layout, top-left to bottom-right
    monitors.sort(key=lambda m: (m["y"], m["x"]))
    for pos, m in enumerate(monitors):
        st.monitors.append(
            Monitor(
                name=m["name"],
                block=blocks.get(m["name"], pos),
                active_ws=m["activeWorkspace"]["id"],
                focused=m.get("focused", False),
                x=m["x"],
                y=m["y"],
                group=chr(ord("A") + pos),
            )
        )

    try:
        for ws in json.loads(_hyprctl("workspaces", "-j") or "[]"):
            if ws["id"] > 0:
                st.ws_windows[ws["id"]] = ws.get("windows", 0)
                st.ws_monitor[ws["id"]] = ws.get("monitor", "")
    except (json.JSONDecodeError, KeyError):
        pass

    try:
        for c in json.loads(_hyprctl("clients", "-j") or "[]"):
            ws_id = c.get("workspace", {}).get("id", 0)
            cli = Client(
                address=c.get("address", ""),
                pid=c.get("pid", 0),
                workspace_id=ws_id,
                klass=(c.get("class") or "").lower(),
                title=c.get("title") or "",
                x=(c.get("at") or [0, 0])[0],
                y=(c.get("at") or [0, 0])[1],
            )
            st.clients.append(cli)
            # ws_id <= 0 is a special/scratchpad workspace: the jog can
            # reach those windows, but they carry no pad/agent state
            if ws_id <= 0:
                continue
            st.ws_pids.setdefault(ws_id, set()).add(cli.pid)
            st.ws_klasses.setdefault(ws_id, set()).add(cli.klass)
    except (json.JSONDecodeError, KeyError):
        pass

    try:
        st.active_win = (
            json.loads(_hyprctl("activewindow", "-j") or "{}").get("address", "")
        )
    except json.JSONDecodeError:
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
    out = _repl(
        "local r = hl.dispatch(hl.dsp.send_shortcut(" + spec + "));"
        " if r then io.write(r.ok and 'ok' or 'fail') end")
    return out.strip().endswith("ok")


def output_volume(delta_pct: int) -> None:
    """Volume +/- on the real output sink, with the Omarchy OSD — the
    same path the keyboard's volume keys take (resolves through DSP
    sinks like qp_eq, which ignore node volume themselves)."""
    if not delta_pct:
        return
    subprocess.run(
        ["omarchy-audio-output-volume", f"{delta_pct:+d}"],
        capture_output=True, timeout=3)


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
