# Copyright (C) 2025 Krzysztof Suchcicki
# SPDX-License-Identifier: GPL-3.0-or-later

"""quant_pads — Maschine MK2 as a Hyprland/Omarchy workspace controller.

Group buttons A-H select a monitor (spatial order, top-left to bottom-right).
The 16 pads then show that monitor's workspaces, slots 1-10:

    [ 1][ 2][ 3][ 4]
    [ 5][ 6][ 7][ 8]
    [ 9][10][ .][ .]
    [ .][ .][ .][ .]

Pad colors (solid, highest priority wins):
    red    — a working AI agent lives there (devin/opencode/... busy)
    blue   — an idle agent lives there
    yellow — a browser window
    purple — any other window
    green  — a terminal
    gray   — empty

A group button's LED takes its monitor's highest-priority workspace
color.  The dedicated PLAY button toggles media play/pause in both
modes (green LED while a player exists); pad 16
(bottom-right) is hold-to-dictate with a double-tap Enter, REC is
click-to-dictate — both blink while voxtype listens.
The jog wheel cycles every open window (monitors
A->H, then ws slot, then position) and clicks to close; knob 1 is
volume, 6/7 move the focused window across monitors/workspaces, 8 is
brightness — at 0% the unit locks until turned back to 100%.  The 8
buttons above the screens run user bindings from
~/.config/quant_pads/buttons.toml (run/serve+port/open specs); the
nav-cluster Enter button toggles fullscreen on the focused window, and
a triple-press of Erase sweeps GPU memory (unload all ollama models,
then deepseek stop).
Left LCD shows system stats; right LCD shows an animated robot on
agent workspaces, else the workspace's app titles.

CONTROL switches to Hypr Audio mode (audio.py — media center: EQ
knobs, spectrum pads, cassette screen, transport on arrows + jog).
"""

from __future__ import annotations

import argparse
import glob
import math
import os
import random
import re
import signal
import socket
import sqlite3
import subprocess
import sys
import threading
import time
import tomllib

from . import audio, eq, games, hypr, lcd, maschine, mpris, stats, usage

try:
    from . import jam
except ImportError as e:                       # numpy missing, most likely
    jam = None
    print(f"jam mode unavailable ({e}) — control/audio unaffected",
          file=sys.stderr, flush=True)

DEFAULTS = {
    "poll_interval": 0.5,       # hyprland + cpu poll, seconds
    "tick": 0.1,                # main loop tick (led/anim refresh)
    "agent_busy_cpu": 8.0,      # cpu% above which an agent counts as active
    "agent_io_bps": 800.0,      # smoothed rchar+wchar B/s = active
    "agent_io_clip": 1000.0,    # single-poll io clipped to this before EMA
    "agent_pty_bps": 400.0,     # terminal pty traffic = an animating TUI
    "agent_pty_input_bps": 1.0, # pty *writes* = user typing, not a TUI
    "agent_log_secs": 10.0,     # log activity this recent = active
    "agent_log_dirs": {         # comm -> glob(s); {pid} expands to tree pids
        "opencode": [
            "~/.local/share/opencode/log/opencode.log",
            "~/.local/share/opencode/opencode.db*",
        ],
        "claude": "~/.claude/projects/*/*.jsonl",
        "aider": "~/.aider.chat.history.md",
        "codex": "~/.codex/log/codex-tui.log",
    },
    "agent_comms": [
        "devin", "opencode", "claude", "aider", "codex", "gemini",
        "ollama", "cursor-agent", "amp", "goose",
    ],
    "agent_classes": ["devin", "opencode"],
    "browser_classes": [
        "chrome", "google-chrome", "chromium", "firefox", "brave",
        "vivaldi", "opera", "microsoft-edge", "zen", "qutebrowser",
        "helium", "epiphany",
    ],
    "browser_agent_cpu": 0.0,     # shared-browser cpu% reading as a live
                                  # web agent — 0 disables it: browser
                                  # load can't be attributed to a tab,
                                  # and no cpu level separates "agent
                                  # thinking" from "some tab rendering",
                                  # so the default is presence-only
                                  # (zero false positives); media
                                  # playback (MPRIS Playing) is always
                                  # excluded even when enabled
    "browser_agent_hosts": {      # <browser>-<host> app windows -> agent
        "gemini.google": "gemini",
        "claude.ai": "claude",
        "chatgpt.com": "chatgpt",
        "chat.openai.com": "chatgpt",
        "app.devin.ai": "devin",
        "devin.ai": "devin",
        "perplexity.ai": "perplexity",
        "copilot.microsoft.com": "copilot",
        "x.ai": "grok",
    },
    "terminal_classes": [
        "foot", "alacritty", "kitty", "ghostty", "wezterm", "xterm",
        "st", "urxvt", "rio", "contour", "konsole", "gnome-terminal",
        "kgx", "tilix", "terminator", "cosmic-term", "yakuake",
    ],
}

CONFIG_PATH = os.path.expanduser("~/.config/quant_pads/config.toml")
BUTTONS_PATH = os.path.expanduser("~/.config/quant_pads/buttons.toml")
MODES_PATH = os.path.expanduser("~/.config/quant_pads/modes.toml")
MODE_ORDER = ("control", "audio", "jam", "games")  # CONTROL cycle
STATE_PATH = os.path.join(
    os.environ.get("XDG_STATE_HOME", os.path.expanduser("~/.local/state")),
    "quant_pads", "brightness")
DEVIN_DIR = os.path.expanduser("~/.local/share/devin/cli")
OPENCODE_DB = os.path.expanduser("~/.local/share/opencode/opencode.db")

# info-mode captions: index = knob 1..8 ("" = unassigned)
KNOB_INFO = [
    "VOL", "YT-5s", "", "", "", "WIN>MON", "WIN>WS", "DIM/LK",
]

RELIEF_SECS = 3.5         # "phew" gesture after a ws drops to idle
DB_HOLD_SECS = 3.0        # db agents: hold active this long past the
                          # last sign of life — the pty heartbeat
                          # bridges the long silent thinks, the hold
                          # just absorbs a stutter in either signal
ROBOT_ANIMS = {           # idle gestures -> (min_secs, max_secs)
    "smile": (1.2, 2.0),
    "wink": (0.6, 0.9),
    "glance": (1.4, 1.8),
    "doze": (2.5, 3.5),
}
# idle robot looks at the control being touched: button -> side
# (-1 left, 0 center, +1 right). Default = right (groups, transport,
# nav/enter cluster all sit right of the screens).
LOOK_BUTTONS = {
    **{n: -1 for n in ("volume", "swing", "tempo", "master_left",
                       "master_right", "shift", "scene", "pattern",
                       "pad_mode", "grid",
                       "display1", "display2", "display3", "display4")},
    **{n: 0 for n in ("control", "step", "browse", "sampling",
                      "browse_left", "browse_right", "all", "auto_write",
                      "display5", "display6", "display7", "display8")},
}
# priority order: index = rank, first = highest
PRIORITY = ["agent_busy", "agent_idle", "browser", "other", "term", "empty"]
COLORS = {
    "agent_busy": (127, 0, 0),
    "agent_idle": (0, 30, 127),
    "browser":    (110, 75, 0),
    "term":       (0, 85, 0),
    "other":      (65, 0, 90),
    "empty":      (10, 10, 12),
}

DICTATION_PAD = 15        # bottom-right pad: push-to-talk / Enter
DICTATION_HOLD = 0.35     # hold this long before recording starts
DICTATION_LIVE = (180, 0, 0)
DICTATION_FLASH = (0, 140, 0)  # brief green on double-tap Enter

# dedicated PLAY button (bottom-right of the unit): play/pause in both
# modes; LED is lit green whenever an MPRIS player exists
PLAY_LED_IDLE = 30           # player present
PLAY_LED_LIVE = 90           # actually playing
ERASE_FLASH = (160, 50, 0)   # orange — erase's own led is white-only,
                             # so the confirmation blinks the pads

# chunky 5x7 pixel font for the mode-splash logo (big, graffiti-ish)
def mini_robot(c: lcd.Canvas, cx: int, cy: int,
               seed: float, t: float) -> None:
    """Tiny animated robot head (~22x24px), same family as the big one."""
    c.fill_rect(cx - 9, cy, 18, 16)
    for dx, dy in ((0, 0), (17, 0), (0, 15), (17, 15)):
        c.set(cx - 9 + dx, cy + dy, False)
    c.fill_rect(cx - 1, cy - 6, 2, 6)                    # antenna stalk
    c.fill_rect(cx - 2, cy - 8, 4, 3,                    # ball pulses
                not (int(t * 2 + seed) % 2 == 0))
    c.fill_rect(cx - 11, cy + 4, 2, 7)                   # ears
    c.fill_rect(cx + 9, cy + 4, 2, 7)
    blink = (t + seed * 1.3) % 3.0 < 0.15
    px = int(round(1.5 + 1.5 * math.sin(t * 0.9 + seed * 2.1)))
    for ex in (cx - 6, cx + 3):
        if blink:
            c.fill_rect(ex, cy + 7, 4, 1, False)
        else:
            c.fill_rect(ex, cy + 4, 4, 6, False)
            c.fill_rect(ex + px, cy + 5, 2, 3)
    c.fill_rect(cx - 4, cy + 12, 8, 1, False)            # mouth


# comm -> display name on the right screen
AGENT_NAMES = {
    "devin": "Devin", "opencode": "OpenCode", "claude": "Claude",
    "aider": "Aider", "codex": "Codex", "gemini": "Gemini",
    "cursor-agent": "Cursor", "amp": "Amp", "goose": "Goose",
    "ollama": "Ollama", "chatgpt": "ChatGPT",
    "perplexity": "Perplexity", "copilot": "Copilot", "grok": "Grok",
}

# chromium-based browsers class '--app=URL' windows as <browser>-<host>
_WEBAPP_PREFIXES = ("chrome-", "chromium-", "brave-", "vivaldi-",
                    "microsoft-edge-", "helium-")


def _is_browser_klass(klass: str, browser_classes) -> bool:
    """Real browser windows and '--app' web windows (chrome-<host>)."""
    return klass in browser_classes or klass.startswith(_WEBAPP_PREFIXES)


def _webapp_agent(klass: str, hosts) -> str | None:
    """Agent behind a browser --app window: the class encodes the site's
    host, so a chat titled 'Codex Pricing and Access' can't fake Codex —
    the window IS gemini.google."""
    for pre in _WEBAPP_PREFIXES:
        if klass.startswith(pre):
            host = klass[len(pre):]
            return next((a for h, a in hosts.items() if h in host), None)
    return None


def _title_agent(title: str, names, browser_classes) -> str | None:
    """Agent name from a browser tab title. Site brands live in the
    outer ' - ' segments ('… - Google Gemini', 'Claude - topic'); a
    mid-title mention is chat content, not the app. A plain window
    appends its own brand (' - Google Chrome') — strip it so the
    site's suffix becomes last. The last segment wins; the first
    must BE the bare brand."""
    segs = [s.strip().lower()
            for s in re.split(r"\s+[-–—]\s+", title) if s.strip()]
    brands = {_norm(b) for b in browser_classes}
    if segs and any(b in _norm(segs[-1]) for b in brands):
        segs.pop()
    if len(segs) != 1:
        if not segs:
            return None
        hit = next((a for a in names
                    if re.search(rf"\b{re.escape(a)}\b", segs[-1])), None)
        if hit:
            return hit
        return segs[0] if segs[0] in names else None
    # one lone segment left after the browser brand is stripped — that's
    # a bare page title, not a suffix, so it must BE the brand
    # ("ChatGPT" yes, "Codex Pricing Explained" no)
    return segs[0] if segs[0] in names else None


def _mpris_browser(name: str, browser_classes) -> bool:
    """MPRIS bus name belongs to a browser player (media cpu explained)."""
    n = name.lower()
    return any(t in n for t in
               {"chrom"} | {c.split("-")[-1] for c in browser_classes})


def _norm(s: str) -> str:
    return "".join(ch for ch in s.lower() if ch.isalnum())


def load_config() -> dict:
    cfg = dict(DEFAULTS)
    try:
        with open(CONFIG_PATH, "rb") as fh:
            cfg.update(tomllib.load(fh))
    except OSError:
        pass
    for k in ("agent_comms", "agent_classes", "browser_classes",
              "terminal_classes"):
        cfg[k] = set(cfg[k])
    return cfg


def dim(rgb, f):
    return tuple(int(v * f) for v in rgb)


def boost(rgb):
    return tuple(min(127, int(v * 1.7) + 12) for v in rgb)


class App:
    def __init__(self, dev: maschine.MaschineMK2, cfg: dict,
                 use_screens: bool = True):
        self.dev = dev
        self.cfg = cfg
        self.use_screens = use_screens
        self.stop = threading.Event()
        self.meter = usage.CpuMeter()
        self.sys = stats.SystemStats()
        self.sys_sample = stats.Sample()
        self.font = lcd.load_font()
        self.font_s = lcd.load_font(max_height=9)
        self.state = hypr.State()
        self.ws_cpu: dict[int, float] = {}
        self.ws_io: dict[int, float] = {}
        self.ws_pty: dict[int, float] = {}
        self.ws_pty_w: dict[int, float] = {}
        self.ws_agents: dict[int, set[str]] = {}
        self.ws_state: dict[int, str] = {}
        self._last_logged_state: dict[int, str] = {}
        self._io_ema: dict[int, float] = {}
        self._act_streak: dict[int, int] = {}
        self._web_streak: dict[int, int] = {}  # sustained browser-busy polls
        self._browser_cpu = 0.0                # all shared-browser load
        self._browser_media = False            # a browser MPRIS is Playing
        self._db_hold: dict[int, float] = {}   # ws -> last busy tick (db agents)
        self._last_io_log = 0.0
        self._pupil_x = 3
        self._pupil_until = 0.0
        self._anim = ""
        self._anim_at = 0.0
        self._anim_until = 0.0
        self._anim_next = 0.0
        self._relief_until: dict[int, float] = {}
        self._look_dir = 0          # -1/0/+1 where the hands are
        self._look_until = 0.0
        self._screen_hash = [None, None]
        self._disp_at = [0.0, 0.0]      # last display upload per screen (fps cap)
        self.sleeping = False
        self._jog_down = False        # jog wheel currently pressed
        self._jog_dirty = False       # wheel turned around/while pressed
        self._jog_dir = 0             # queued jog direction (drained on tick)
        self._jog_ctx = None          # frozen window order during a jog walk
        self._jog_win = None          # last window the jog focused
        self._jog_step_at = 0.0       # time of the last jog focus jump
        self._last_jog_at = 0.0       # last jog delta timestamp
        self._jog_mute_until = 0.0    # ignore deltas until (post-release)
        self._vol_acc = 0.0           # pending volume % (flushed on tick)
        self._bwrite_at = 0.0         # last brightness state-file write
        self._b_pending = False       # brightness change not yet persisted
        self._last_pad_tap: dict[int, float] = {}   # pad idx -> last tap time
        self._pad_held: dict[int, float] = {}       # pad idx -> press start
        self._follow_at = 0.0         # pending post-close focus jump
        self._follow_key = None       # sort key of the closed window
        self._follow_ctx = None       # ordering that key was computed under
        self._screens_off = False     # brightness knob at zero
        self._mode = "control"                   # current mode name
        self._audio = audio.AudioMode(dev, self.font_s, self.font)
        self._jam = (jam.JamMode(dev, self.font_s, self.font)
                     if jam else None)
        self._games = games.GamesMode(dev, self.font_s, self.font)
        self._modes = self._enabled_modes()
        self._mode_changed = threading.Event()
        threading.Thread(target=self._mode_worker,
                         daemon=True).start()
        self._splash_until = 0.0                 # mode-switch splash
        self._enc_accum: dict[int, float] = {}   # encoder ticks carried over
        self._yt_acc = 0                          # knob2 steps toward a 5s seek
        self._enc_engaged: set[int] = set()      # encoders mid-turn
        self._enc_last_tick: dict[int, float] = {}  # last tick time per enc
        self._enc_last: dict[int, float] = {}    # last step time per encoder
        self._dictation = False                  # dictation recording live
        self._dictation_at = 0.0                 # when recording started
        self._dict_stopped_at = 0.0              # last dictation stop
        self._dict_check_at = 0.0                # last voxtype status poll
        self._dict_flash_until = 0.0             # green Enter flash until
        self._dict_enter_pending = False         # Enter waiter in flight
        self._play_flash_at = 0.0                # PLAY button press flash
        self._erase_last = 0.0                   # last erase press
        self._erase_count = 0                    # triple-click counter
        self._erase_flash_at = 0.0               # VRAM-sweep confirm flash
        self._has_player = False                 # an MPRIS player exists
        self._player_playing = False             # ...and reports Playing
        self._media_at = 0.0                     # last MPRIS poll (~2s)
        self._button_specs: dict = {}
        self._buttons_mtime = 0.0
        self._btn_flash: dict[str, float] = {}   # display btn -> flash until
        self._btn_starting: set[str] = set()     # display btns awaiting port
        self._port_state: dict[int, bool] = {}   # port -> up, ~1s refresh
        self._ports_at = 0.0

        try:
            dev.brightness = max(
                0.0, min(1.0, float(open(STATE_PATH).read().strip())))
        except (OSError, ValueError):
            pass
        self._screens_off = dev.brightness <= 0.0
        dev.set_display_backlight(not self._screens_off)

        dev.on_pad = self._on_pad
        dev.on_pad_pressure = self._on_pad_pressure
        dev.on_button = self._on_button
        dev.on_encoder = self._on_encoder

    # -- helpers --------------------------------------------------------------

    def focused_monitor(self) -> hypr.Monitor | None:
        for m in self.state.monitors:
            if m.focused:
                return m
        return self.state.monitors[0] if self.state.monitors else None

    def ws_class(self, ws_id: int) -> str:
        """Highest-priority class of a workspace."""
        agents = self.ws_agents.get(ws_id, set())
        if agents:
            return ("agent_busy" if self.ws_state.get(ws_id) == "active"
                    else "agent_idle")
        klasses = self.state.ws_klasses.get(ws_id, set())
        if klasses & self.cfg["browser_classes"]:
            return "browser"
        if self.state.ws_windows.get(ws_id, 0) > 0:
            if klasses - self.cfg["terminal_classes"]:
                return "other"
            return "term"
        return "empty"

    # -- maschine events (reader thread) ---------------------------------------

    def _look(self, side: int) -> None:
        """Hands on a control — the idle robot looks down at it."""
        self._look_dir = side
        self._look_until = time.time() + 1.6

    def _on_pad_pressure(self, idx: int, pressure: float) -> None:
        """Continuous pressure stream — only jam mode listens; cost is
        one method call per report in other modes."""
        if self._mode == "jam" and not self._screens_off:
            self._jam.on_pressure(idx, pressure)

    def _on_pad(self, idx: int, down: bool, pressure: float) -> None:
        if self._screens_off:
            return                      # locked: only the dimmer works
        if self._mode == "audio":
            self._audio.on_pad(idx, down, pressure)
            return
        if self._mode == "jam":
            self._jam.on_pad(idx, down, pressure)
            return
        if self._mode == "games":
            self._games.on_pad(idx, down, pressure)
            return
        if down:
            # pad cols 1-2 sit under the screens; cols 3-4 to the right
            self._look(0 if idx % 4 <= 1 else 1)
        if idx == DICTATION_PAD:
            # hold >=DICTATION_HOLD -> dictate (pad blinks red while
            # recording); during a take ANY tap stops it, and a second
            # tap queues Enter to fire once the transcript is pasted —
            # voxtype types after we send stop, so an immediate Enter
            # would submit before the text lands. Idle double-tap is a
            # plain Enter (green flash). Never touches focus.
            now = time.time()
            if down:
                self._pad_held[idx] = now
                gap = now - self._last_pad_tap.get(idx, -1)
                self._last_pad_tap[idx] = now
                if 0.12 < gap < 0.4:
                    self._dict_flash_until = now + 0.4
                    if self._dictation or \
                            now - self._dict_stopped_at < 0.6:
                        self._enter_when_transcribed()
                    else:
                        try:
                            print("dictation pad: enter",
                                  file=sys.stderr, flush=True)
                            hypr.send_enter()
                        except Exception as e:
                            print(f"enter failed: {e}",
                                  file=sys.stderr, flush=True)
            else:
                self._pad_held.pop(idx, None)
                if self._dictation:
                    self._dictation = False
                    try:
                        print("dictation stop", file=sys.stderr,
                              flush=True)
                        hypr.dictation("stop")
                        self._dict_stopped_at = now
                    except Exception as e:
                        print(f"dictation failed: {e}",
                              file=sys.stderr, flush=True)
            return
        if not down:
            self._pad_held.pop(idx, None)
            return
        if idx > 9:
            return
        mon = self.focused_monitor()
        if mon is None:
            return
        slot = idx + 1
        now = time.time()
        self._pad_held[idx] = now
        # a real second tap is >120ms out; closer together is pad bounce
        gap = now - self._last_pad_tap.get(idx, -1)
        double = 0.12 < gap < 0.4
        self._last_pad_tap[idx] = now
        try:
            print(f"pad {maschine.PAD_LABELS[idx]}: focus ws {slot} "
                  f"on {mon.name}", file=sys.stderr, flush=True)
            hypr.focus_workspace(slot, mon.name)
            if double:
                print(f"pad {maschine.PAD_LABELS[idx]}: spawn terminal",
                      file=sys.stderr, flush=True)
                hypr.spawn_terminal()
        except Exception as e:
            print(f"pad action failed: {e}", file=sys.stderr, flush=True)

    def _pad_long_press(self) -> None:
        """Pad held >=600ms -> open browser on that pad's workspace."""
        if self._screens_off or self._mode != "control":
            return                      # locked / non-control pads don't hold
        now = time.time()
        mon = self.focused_monitor()
        if mon is None:
            self._pad_held.clear()
            return
        for idx, t0 in list(self._pad_held.items()):
            if idx == DICTATION_PAD:
                if not self._dictation and now - t0 >= DICTATION_HOLD:
                    self._dictation = True
                    self._dictation_at = now
                    try:
                        print("dictation start", file=sys.stderr,
                              flush=True)
                        hypr.dictation("start")
                    except Exception as e:
                        print(f"dictation failed: {e}",
                              file=sys.stderr, flush=True)
                continue
            if idx <= 9 and now - t0 >= 0.6:
                del self._pad_held[idx]
                try:
                    print(f"pad {maschine.PAD_LABELS[idx]}: spawn browser",
                          file=sys.stderr, flush=True)
                    hypr.focus_workspace(idx + 1, mon.name)
                    hypr.spawn_browser()
                except Exception as e:
                    print(f"pad hold failed: {e}", file=sys.stderr, flush=True)

    def _enter_when_transcribed(self) -> None:
        """Queue the Enter that follows 'stop dictating and submit':
        voxtype transcribes and types AFTER we send stop, so poll its
        status until the pipeline settles (~20s cap), give the paste a
        beat, then fire. One waiter at a time."""
        if self._dict_enter_pending:
            return
        self._dict_enter_pending = True

        def work() -> None:
            try:
                deadline = time.time() + 20.0
                while time.time() < deadline:
                    try:
                        out = subprocess.run(
                            ["voxtype", "status"], capture_output=True,
                            text=True, timeout=2).stdout
                    except (OSError, subprocess.TimeoutExpired):
                        out = ""
                    if out and "recording" not in out \
                            and "transcribing" not in out:
                        break        # idle — the paste has landed
                    time.sleep(0.25)
                else:
                    print("dictation: transcript never landed, "
                          "Enter skipped", file=sys.stderr, flush=True)
                    return
                time.sleep(0.3)      # let the last characters land
                print("dictation pad: enter (post-transcript)",
                      file=sys.stderr, flush=True)
                hypr.send_enter()
            except Exception as e:
                print(f"enter failed: {e}", file=sys.stderr, flush=True)
            finally:
                self._dict_enter_pending = False

        threading.Thread(target=work, daemon=True).start()

    def _watch_dictation(self, now: float) -> None:
        """voxtype self-stops (max_duration_secs) or can die mid-take —
        while we believe we're recording, poll its status so the pad
        and REC LEDs follow the real recorder, not our last command.
        A short grace covers warm-up, before status flips to
        'recording'."""
        if (not self._dictation or now - self._dictation_at < 3.0
                or now - self._dict_check_at < 0.8):
            return
        self._dict_check_at = now
        try:
            out = subprocess.run(
                ["voxtype", "status"], capture_output=True, text=True,
                timeout=2).stdout
        except (OSError, subprocess.TimeoutExpired):
            out = ""
        if "recording" not in out:
            self._dictation = False
            print("dictation: recorder stopped on its own",
                  file=sys.stderr, flush=True)

    def _enabled_modes(self) -> list[str]:
        """CONTROL-button cycle, filtered by modes.toml — plug & play:
        a mode set false is as if it doesn't exist. Missing file/keys
        mean enabled; jam drops out by itself when numpy is missing.
        At least one mode always survives."""
        conf: dict = {}
        try:
            with open(MODES_PATH, "rb") as fh:
                conf = tomllib.load(fh).get("modes", {})
        except FileNotFoundError:
            pass
        except (OSError, tomllib.TOMLDecodeError) as e:
            print(f"modes.toml: {e}", file=sys.stderr, flush=True)
        out = []
        for name in MODE_ORDER:
            if name == "jam" and self._jam is None:
                continue
            if conf.get(name, True):
                out.append(name)
        return out or ["control"]

    def _mode_objs(self, name: str):
        """(mode object or None) — control has no lifecycle object."""
        return {"audio": self._audio, "jam": self._jam,
                "games": self._games}.get(name)

    def _mode_worker(self) -> None:
        """Serialize lifecycle calls, skipping destinations already passed."""
        active = "control"
        while True:
            self._mode_changed.wait()
            self._mode_changed.clear()
            if active == self._mode:
                continue
            old = self._mode_objs(active)
            if old is not None:
                try:
                    old.exit()
                except Exception as e:
                    print(f"mode exit {active}: {e}", file=sys.stderr, flush=True)
            # More presses may have arrived during teardown. The HID
            # reader counts every step, this thread only needs the result.
            self._mode_changed.clear()
            active = self._mode
            obj = self._mode_objs(active)
            try:
                if active == "audio":
                    obj.enter(wanted=lambda: self._mode == "audio")
                    # An interrupted route may have returned just as a
                    # second press selected Audio again. Reconcile from
                    # a clean state even for that round trip.
                    if self._mode_changed.is_set():
                        obj.exit()
                        active = "control"
                elif obj is not None:
                    obj.enter()
            except Exception as e:
                print(f"mode enter {active}: {e}", file=sys.stderr, flush=True)

    def _switch_mode(self, direction: int = 1) -> None:
        """CONTROL button: cycle the enabled modes. SHIFT+CONTROL
        cycles backward — with three modes the long way round is
        two presses, and backing out of a wrong mode should be one."""
        old = self._mode
        try:
            i = self._modes.index(old)
        except ValueError:
            # unknown position (mode disabled while active): forward
            # restarts at the first mode, backward at the last —
            # symmetric ends of the same cycle
            i = -1 if direction > 0 else 0
        self._mode = self._modes[(i + direction) % len(self._modes)]
        self._splash_until = time.time() + 1.5
        self._screen_hash = [None, None]
        # drop in-flight gestures so a half-finished hold/jog can't
        # misfire after the switch (dictation is control-mode only)
        self._pad_held.clear()
        self._jog_dir = 0
        self._jog_down = self._jog_dirty = False
        if self._dictation:
            self._dictation = False
            self.dev.set_button_led("rec", 0)
            try:
                hypr.dictation("stop")
            except Exception:
                pass
        print(f"mode -> {self._mode}", file=sys.stderr, flush=True)
        # Never block the HID reader on audio processes or screen teardown.
        self._mode_changed.set()

    def _on_button(self, name: str, down: bool) -> None:
        if self._screens_off:
            return                      # locked: only the dimmer works
        if name == "control":
            if down:
                # SHIFT+CONTROL reverses the cycle. The chord reads
                # shift-first like any modifier, and shift_held()
                # lags at most one report behind that press.
                self._switch_mode(-1 if self.dev.shift_held() else 1)
            return
        if self._mode == "jam":
            # jam owns every other button in its mode — including PLAY,
            # which is sequencer transport there, not MPRIS
            self._jam.on_button(name, down)
            return
        if self._mode == "games":
            # games owns every other button too — PLAY is start/reset
            # there, groups are the game picker, ENTER is confirm
            self._games.on_button(name, down)
            return
        if name == "play":
            # dedicated transport button — play/pause in both modes
            if down:
                self._play_flash_at = time.time() + 0.4
                self._audio._play_flash_at = self._play_flash_at
                try:
                    # MPRIS PlayPause — or a space key into a bare
                    # streamer's window (mpv has no bus name)
                    hypr.send_media_play()
                    print("play: play/pause",
                          file=sys.stderr, flush=True)
                except Exception as e:
                    print(f"play failed: {e}",
                          file=sys.stderr, flush=True)
            return
        if self._mode == "audio":
            self._audio.on_button(name, down)
            return
        if down:
            self._look(LOOK_BUTTONS.get(name, 1))
        if name == "main":
            # jog click: close on release, but only if the wheel stayed
            # still — pressing it usually twists a notch, and a turn that
            # already refocused would make us close the wrong window.
            if down:
                self._jog_down = True
                self._jog_dirty = time.time() - self._last_jog_at < 0.35
            else:
                dirty = self._jog_dirty
                self._jog_down = False
                self._jog_mute_until = time.time() + 0.15
                if not dirty:
                    try:
                        if self.state.monitors and \
                                not self.state.clients:
                            # nothing left to close — with no UI apps
                            # anywhere the click powers the machine off
                            # (monitors empty would mean the poll itself
                            # failed, not that nothing is running)
                            print("jog click: no windows — power off",
                                  file=sys.stderr, flush=True)
                            hypr.shutdown()
                            return
                        # anchor BEFORE close: by the time close_active
                        # returns, activewindow may already be cleared
                        self._follow_key, self._follow_ctx = \
                            self._active_win_key()
                        self._follow_at = time.time() + 0.4
                        print("jog click: close window",
                              file=sys.stderr, flush=True)
                        hypr.close_active()
                    except Exception as e:
                        print(f"close failed: {e}", file=sys.stderr, flush=True)
            return
        if name == "rec":
            # click-to-talk: a press starts dictating, the next stops
            # it; the rec LED blinks while recording. No tap combos.
            if not down:
                return
            try:
                if self._dictation:
                    print("dictation stop (rec)", file=sys.stderr,
                          flush=True)
                    hypr.dictation("stop")
                    self._dictation = False
                    self._dict_stopped_at = time.time()
                else:
                    print("dictation start (rec)", file=sys.stderr,
                          flush=True)
                    hypr.dictation("start")
                    self._dictation = True
                    self._dictation_at = time.time()
            except Exception as e:
                print(f"dictation failed: {e}",
                      file=sys.stderr, flush=True)
            return
        if name == "erase":
            # three presses in a row: free all GPU memory — stop every
            # loaded ollama model, then the deepseek server; the button
            # flashes once so the sweep visibly kicked in
            if not down:
                return
            now = time.time()
            if now - self._erase_last > 0.9:
                self._erase_count = 0
            self._erase_last = now
            self._erase_count += 1
            if self._erase_count < 3:
                return
            self._erase_count = 0
            self._erase_flash_at = now + 0.6
            print("erase x3: freeing VRAM", file=sys.stderr, flush=True)
            threading.Thread(target=self._free_vram,
                             daemon=True).start()
            return
        if not down:
            return
        if name == "enter":
            # nav-cluster Enter: fullscreen toggle on the focused window
            try:
                print("enter: toggle fullscreen",
                      file=sys.stderr, flush=True)
                hypr.toggle_fullscreen()
            except Exception as e:
                print(f"fullscreen failed: {e}", file=sys.stderr, flush=True)
            return
        if name.startswith("display"):
            self._display_button(name)
            return
        if not name.startswith("group_"):
            print(f"button {name}", file=sys.stderr, flush=True)
            return
        gi = ord(name[-1].lower()) - ord("a")
        mons = self.state.monitors
        if 0 <= gi < len(mons):
            try:
                print(f"group {name[-1].upper()}: focus {mons[gi].name}",
                      file=sys.stderr, flush=True)
                hypr.focus_monitor(mons[gi].name)
            except Exception as e:
                print(f"group action failed: {e}", file=sys.stderr, flush=True)

    def _enc_step(self, idx: int, delta: int, engage: int = 32,
                  cadence: float = 0.25, idle: float = 0.15) -> int:
        """Time-normalized stepping: -1/0/+1 per `cadence` while turning.

        The MK2 knobs are detent-free high-resolution encoders, so tick
        count is proportional to how fast you spin, not how far you want
        to go.  A step needs `engage` ticks of travel and fires no
        faster than once per `cadence` — a slow turn is tick-limited, a
        wild spin is cadence-limited.  Motion since the last step
        decides direction, so reversing mid-turn works; `idle` without
        ticks disengages.
        """
        now = time.time()
        if now - self._enc_last_tick.get(idx, 0.0) > idle:
            self._enc_accum[idx] = 0.0
            self._enc_engaged.discard(idx)
        self._enc_last_tick[idx] = now
        acc = self._enc_accum.get(idx, 0.0) + delta

        if idx not in self._enc_engaged:
            self._enc_accum[idx] = acc
            if abs(acc) < engage:
                return 0
            self._enc_engaged.add(idx)
            self._enc_accum[idx] = 0.0
            self._enc_last[idx] = now
            return 1 if acc > 0 else -1

        self._enc_accum[idx] = acc
        if (abs(acc) < engage
                or now - self._enc_last.get(idx, 0.0) < cadence):
            return 0
        self._enc_accum[idx] = 0.0
        self._enc_last[idx] = now
        return 1 if acc > 0 else -1

    def _free_vram(self) -> None:
        """Graceful VRAM sweep, off the main loop: ollama stop every
        loaded model, then deepseek stop — each step fails soft."""
        try:
            out = subprocess.run(
                ["ollama", "ps"], capture_output=True, text=True,
                timeout=15).stdout
            models = [ln.split()[0] for ln in out.splitlines()[1:]
                      if ln.strip()]
            print(f"erase: unloading {len(models)} ollama model(s)",
                  file=sys.stderr, flush=True)
            for m in models:
                subprocess.run(["ollama", "stop", m], timeout=60,
                               capture_output=True)
            subprocess.run(["deepseek", "stop"], timeout=180,
                           capture_output=True)
        except Exception as e:
            print(f"erase: vram sweep failed: {e}",
                  file=sys.stderr, flush=True)

    # -- display buttons (user-configurable, ~/.config/quant_pads/buttons.toml)

    def _buttons(self) -> dict:
        """Display-button specs, re-read whenever the file changes."""
        try:
            mt = os.path.getmtime(BUTTONS_PATH)
        except OSError:
            if not hasattr(self, "_buttons_hint_done"):
                self._buttons_hint_done = True
                print(f"no {BUTTONS_PATH} — display buttons unbound; "
                      "see examples/buttons.toml",
                      file=sys.stderr, flush=True)
            if self._button_specs:
                self._button_specs = {}
            return self._button_specs
        if mt != self._buttons_mtime:
            try:
                with open(BUTTONS_PATH, "rb") as fh:
                    self._button_specs = tomllib.load(fh)
            except (OSError, tomllib.TOMLDecodeError) as e:
                print(f"buttons.toml: {e}", file=sys.stderr, flush=True)
            self._buttons_mtime = mt   # retry only on the next save
        return self._button_specs

    def _button_caption(self, name: str) -> str:
        """Short info-mode caption for a display button, derived from its
        buttons.toml spec (explicit `label` wins; else qfit-style names,
        omarchy-launch-* suffix, or the command basename)."""
        spec = self._buttons().get(name)
        if not isinstance(spec, dict):
            return ""
        if spec.get("label"):
            return str(spec["label"]).upper()[:7]
        src = " ".join(str(spec.get(k, "")) for k in ("run", "serve", "open"))
        bases = [os.path.basename(t)
                 for t in src.replace('"', " ").split()]
        q = next((b for b in bases
                  if len(b) >= 4 and b[0] == "q" and b[1:].isalpha()), None)
        if q:
            return q.upper()[:7]
        l = next((b for b in bases if b.startswith("omarchy-launch-")), None)
        if l:
            return l[15:].upper()[:7]
        return bases[0].upper()[:7] if bases else ""

    @staticmethod
    def _port_up(port: int) -> bool:
        try:
            with socket.create_connection(("127.0.0.1", port), 0.25):
                return True
        except OSError:
            return False

    def _display_button(self, name: str) -> None:
        spec = self._buttons().get(name)
        if not isinstance(spec, dict):
            print(f"button {name}: unbound", file=sys.stderr, flush=True)
            return
        self._btn_flash[name] = time.time() + 0.4
        run, open_cmd = spec.get("run"), spec.get("open")
        port, serve = spec.get("port"), spec.get("serve")
        wait = float(spec.get("wait_s", 20))
        try:
            up = port is not None and self._port_up(port)
            if run:
                print(f"button {name}: run {run}",
                      file=sys.stderr, flush=True)
                hypr.exec_cmd(run)
            elif open_cmd and (port is None or up):
                print(f"button {name}: open", file=sys.stderr, flush=True)
                hypr.exec_cmd(open_cmd)
            elif serve and not up:
                print(f"button {name}: serve {serve}",
                      file=sys.stderr, flush=True)
                hypr.exec_cmd(serve)
                if (open_cmd and port is not None
                        and name not in self._btn_starting):
                    self._btn_starting.add(name)
                    threading.Thread(
                        target=self._serve_then_open,
                        args=(name, port, open_cmd, wait),
                        daemon=True).start()
            elif open_cmd:
                hypr.exec_cmd(open_cmd)
        except Exception as e:
            print(f"button {name} failed: {e}", file=sys.stderr, flush=True)

    def _serve_then_open(self, name, port, open_cmd, wait) -> None:
        try:
            deadline = time.time() + wait
            while time.time() < deadline and not self._port_up(port):
                time.sleep(0.4)
            if self._port_up(port):
                print(f"button {name}: open (after serve)",
                      file=sys.stderr, flush=True)
                hypr.exec_cmd(open_cmd)
        except Exception as e:
            print(f"button {name} serve failed: {e}",
                  file=sys.stderr, flush=True)
        finally:
            self._btn_starting.discard(name)

    def _on_encoder(self, idx: int, delta: int) -> None:
        if self._screens_off and idx != 8:
            return                      # locked: only the dimmer works
        # the idle robot looks at the control under your hand: jog is
        # at the far right, knobs 1-4 left, 5-6 under the screens,
        # 7-8 right
        if idx == 0 or idx >= 7:
            self._look(1)
        elif idx >= 5:
            self._look(0)
        else:
            self._look(-1)
        if idx == 8:
            # rightmost knob: global LED brightness, ~0.5% per tick; at
            # zero the LCDs blank too — global, works in every mode
            b = max(0.0, min(1.0, self.dev.brightness + delta * 0.005))
            if b != self.dev.brightness:
                self.dev.brightness = b
                print(f"brightness {b:.0%}", file=sys.stderr, flush=True)
                # lcd hysteresis: off at 0%, back on only at 100%
                if b <= 0.0 and not self._screens_off:
                    self._screens_off = True
                    self.dev.set_display_backlight(False)
                    # drop any in-flight press state so unlocking into a
                    # half-finished click/hold can't misfire
                    self._jog_down = self._jog_dirty = False
                    self._pad_held.clear()
                    if self._dictation:
                        self._dictation = False
                        try:
                            hypr.dictation("stop")
                        except Exception:
                            pass
                elif b >= 1.0 and self._screens_off:
                    self._screens_off = False
                    self.dev.set_display_backlight(True)
                    self._screen_hash = [None, None]  # repaint tick
                self._b_pending = True
            if self._mode == "audio":
                # knob 8 also pops the EQ overlay — its DIM/LK column
                # shows the brightness bar while it does
                self._audio._eq_at = time.time()
                self._audio._last_eq_band = 7
            return
        if self._mode == "audio":
            self._audio.on_encoder(idx, delta)
            return
        if self._mode == "jam":
            self._jam.on_encoder(idx, delta)
            return
        if self._mode == "games":
            if idx == 0:
                # the jog is a detented wheel — raw steps are honest
                self._games.on_encoder(idx, delta)
            else:
                # the knobs are detent-free high-resolution encoders:
                # raw deltas make target tuning jump like crazy (user
                # report). Time-normalized stepping — same treatment
                # the control-mode knobs get. NOTE: _enc_step state is
                # per-index and shared across modes; control mode uses
                # 2/6/7, games currently only 1 — no collision today.
                step = self._enc_step(idx, delta, engage=32, cadence=0.3)
                if step:
                    self._games.on_encoder(idx, step)
            return
        if idx == 1:
            # leftmost knob: system volume, ~0.15% per tick. Deltas pile
            # up here and the main loop flushes one wpctl per tick —
            # spawning per HID report (~750/s) is a process storm.
            self._vol_acc += delta * 0.15
            return
        if idx == 2:
            # 2nd from left: seek a playing YouTube video. YT's arrow
            # keys only do 5s jumps, so 3 steps fire one arrow — the
            # knob rate is ~1.7s/detent. Only when a YouTube window is
            # focused, otherwise the keys would land in whatever is.
            step = self._enc_step(idx, delta, engage=8, cadence=0.12)
            if step:
                self._yt_acc = (step if self._yt_acc * step < 0
                                else self._yt_acc + step)
                if abs(self._yt_acc) >= 3:
                    fwd = self._yt_acc > 0
                    self._yt_acc = 0
                    try:
                        st = self.state
                        win = next(
                            (c for c in st.clients
                             if c.address == st.active_win), None)
                        if win is not None and "youtube" in win.title.lower():
                            hypr.send_key("Right" if fwd else "Left")
                        else:
                            print("seek: focused window is not YouTube",
                                  file=sys.stderr, flush=True)
                    except Exception as e:
                        print(f"seek failed: {e}", file=sys.stderr,
                              flush=True)
            return
        if idx == 7:
            # 2nd from right: move active window through the ws slots of
            # its monitor's block, wrapping last -> first
            step = self._enc_step(idx, delta)
            if step:
                try:
                    self._move_window_ws(step)
                except Exception as e:
                    print(f"move ws failed: {e}", file=sys.stderr, flush=True)
            return
        if idx == 6:
            # 3rd from right: move active window to the active ws of the
            # next/prev monitor in spatial order, wrapping around
            step = self._enc_step(idx, delta, engage=64)
            if step:
                try:
                    self._move_window_mon(step)
                except Exception as e:
                    print(f"move mon failed: {e}", file=sys.stderr, flush=True)
            return
        if idx == 0:
            now = time.time()
            if self._jog_down:
                self._jog_dirty = True      # twist during press -> not a click
                return
            if now < self._jog_mute_until:
                return                      # release jitter
            self._last_jog_at = now
            # queue the step; the main loop drains it at tick rate.
            # hypr.poll() per report would spawn 4 hyprctl calls per
            # tick — a flood while the wheel spins. Accumulate the real
            # rotation (delta), not one step per report — a report can
            # carry several counts when the wheel moves fast.
            self._jog_dir += delta

    def _move_window_ws(self, direction: int) -> None:
        st = hypr.poll()
        win = next((c for c in st.clients if c.address == st.active_win),
                   None)
        if win is None:
            return
        slot = (win.workspace_id - 1) % 10 + 1
        new_slot = (slot - 1 + direction) % 10 + 1
        print(f"move win -> slot {new_slot}", file=sys.stderr, flush=True)
        hypr.move_window_slot(new_slot)

    def _move_window_mon(self, direction: int) -> None:
        st = hypr.poll()
        if len(st.monitors) < 2:
            return
        win = next((c for c in st.clients if c.address == st.active_win),
                   None)
        cur = next(
            (m for m in st.monitors
             if win is not None and m.active_ws == win.workspace_id),
            None) or next((m for m in st.monitors if m.focused), None)
        if cur is None:
            return
        target = st.monitors[
            (st.monitors.index(cur) + direction) % len(st.monitors)]
        print(f"move win -> mon {target.group} ({target.name})",
              file=sys.stderr, flush=True)
        hypr.move_window_monitor(target.name)

    def _win_ctx(self, st):
        """(monitor order, ws rank per monitor, host lookups) for the jog.

        Per monitor, workspaces sort plain ascending — a stable,
        monotonic order that does not depend on which ws is shown.
        Ranking by the shown ws (first or rotated) is self-mutating:
        every jogged-to workspace becomes the monitor's active one, so
        each ctx rebuild reshuffles the cycle mid-walk and hops appear
        to go backwards. `name_pos`/`ws_monitor` place "guest"
        workspaces (kept on a host monitor after their own was
        unplugged — their ids still belong to the absent block) under
        the monitor actually showing them, instead of a dead tail.
        """
        order = {m.block: i for i, m in enumerate(st.monitors)}
        name_pos = {m.name: i for i, m in enumerate(st.monitors)}
        rank = {}
        for m in st.monitors:
            ws = sorted({c.workspace_id for c in st.clients
                         if (c.workspace_id - 1) // 10 == m.block})
            rank[m.block] = {w: i for i, w in enumerate(ws)}
        return order, rank, name_pos, st.ws_monitor

    def _win_key(self, c, ctx):
        order, rank, name_pos, ws_mon = ctx
        b = (c.workspace_id - 1) // 10
        if b in order:
            return (order[b], rank.get(b, {}).get(c.workspace_id, 99),
                    c.x, c.y, c.address)
        # unowned block (guest ws or a scratchpad): sort under the
        # monitor actually hosting the workspace, after its own
        return (name_pos.get(ws_mon.get(c.workspace_id, ""), 99),
                99, c.x, c.y, c.address)

    def _ordered_wins(self, st, ctx=None):
        ctx = ctx or self._win_ctx(st)
        return sorted(st.clients, key=lambda c: self._win_key(c, ctx))

    def _active_win_key(self):
        """(sort key, ctx) of the focused window, for post-close jump.

        The ctx is kept alongside the key: comparing keys from two
        different ctx snapshots is meaningless — ranks shift whenever
        the workspace set changes between the two polls.
        """
        st = hypr.poll()
        ctx = self._win_ctx(st)
        cl = next((c for c in st.clients if c.address == st.active_win), None)
        return (self._win_key(cl, ctx) if cl else None), ctx

    def _jog_cycle(self, step: int) -> None:
        """Walk windows in monitor-then-ws order; `step` may be >1 —
        accumulated wheel counts jump that many windows in one focus."""
        # fresh poll: self.state.active_win lags focus changes up to 0.5s,
        # so a first turn after a pad/group/mouse focus anchored stale.
        st = hypr.poll()
        now = time.time()
        # Freeze the ordering while the walk is "in progress". The anchor
        # is the window the last step placed — focus still sits there,
        # it was stolen back within ~0.8s, or it moved to *another window
        # on the same ws* — the signature of follow_mouse refocusing the
        # window under the cursor when a ws flips (that steal has no
        # time limit; a slow turn would otherwise re-anchor on the
        # cursor's window every detent and ping-pong). A stale anchor
        # would reshuffle ranks per step and ping-pong between
        # workspaces. The ctx still expires after ~30s: a walk left idle
        # that long re-enters on a fresh ordering.
        valid = {c.address for c in st.clients}
        ws_of = {c.address: c.workspace_id for c in st.clients}
        jog_ws = ws_of.get(self._jog_win)
        anchored = (
            self._jog_ctx is not None
            and self._jog_win in valid
            and now - self._jog_step_at < 30.0
            and (st.active_win == self._jog_win
                 or now - self._jog_step_at < 0.8
                 or (jog_ws is not None
                     and ws_of.get(st.active_win) == jog_ws)))
        if not anchored:
            self._jog_ctx = self._win_ctx(st)
            anchor = st.active_win
        else:
            anchor = self._jog_win
        wins = self._ordered_wins(st, self._jog_ctx)
        if not wins or not step:
            return
        cur = next(
            (i for i, c in enumerate(wins) if c.address == anchor), None
        )
        if cur is None:
            # anchor isn't a cycleable window (no focus, transient):
            # fall back to the last jogged window for continuity, else
            # the list edge in the direction of travel
            cur = next((i for i, c in enumerate(wins)
                        if c.address == self._jog_win), None)
        nxt = (wins[(cur + step) % len(wins)] if cur is not None
               else wins[0] if step > 0 else wins[-1])
        print(f"jog: focus {nxt.klass or nxt.title} on ws {nxt.workspace_id}",
              file=sys.stderr, flush=True)
        hypr.focus_window(nxt.address)
        self._jog_win = nxt.address
        self._jog_step_at = now

    def _jog_after_close(self) -> None:
        """Focus the window right after the just-closed one in jog order."""
        st = hypr.poll()   # fresh: self.state lags the just-closed window
        # compare keys under the SAME ordering they were taken in — the
        # close may have flipped a monitor's visible ws, rebuilding ranks
        ctx = self._jog_ctx = self._follow_ctx or self._win_ctx(st)
        self._follow_ctx = None
        wins = self._ordered_wins(st, ctx)
        if not wins:
            return
        key, self._follow_key = self._follow_key, None
        nxt = (next((c for c in wins if self._win_key(c, ctx) > key), wins[0])
               if key is not None else wins[0])
        print(f"jog: focus {nxt.klass or nxt.title} on ws {nxt.workspace_id}",
              file=sys.stderr, flush=True)
        hypr.focus_window(nxt.address)
        self._jog_win = nxt.address
        self._jog_step_at = time.time()

    # -- state poll ------------------------------------------------------------

    def poll(self) -> None:
        self.state = hypr.poll()
        all_pids = {p for pids in self.state.ws_pids.values() for p in pids}
        term_pids = {c.pid for c in self.state.clients
                     if c.klass in self.cfg["terminal_classes"]}
        cpu = self.meter.tick(all_pids, io_comms=self.cfg["agent_comms"],
                              term_pids=term_pids)
        now = time.time()
        # a browser's windows all belong to one shared process — its cpu
        # is undifferentiated (every chrome ws would read every chrome
        # tab's load), so it feeds a global pool instead of per-ws sums
        n_cli = {}
        for cl in self.state.clients:
            n_cli[cl.pid] = n_cli.get(cl.pid, 0) + 1
        browser_pids = {
            c.pid for c in self.state.clients
            if n_cli.get(c.pid, 0) > 1
            or _is_browser_klass(c.klass, self.cfg["browser_classes"])}
        self._browser_cpu = sum(cpu.get(p, 0.0) for p in browser_pids)
        self.ws_cpu = {}
        self.ws_io = {}
        self.ws_pty = {}
        self.ws_pty_w = {}
        self.ws_agents = {}
        self.ws_state = {}
        agent_names = self.cfg["agent_comms"] | \
            set(self.cfg["browser_agent_hosts"].values())
        for ws_id, pids in self.state.ws_pids.items():
            self.ws_cpu[ws_id] = sum(
                cpu.get(p, 0.0) for p in pids - browser_pids)
            self.ws_io[ws_id] = sum(self.meter.io_rate.get(p, 0.0)
                                    for p in pids)
            self.ws_pty[ws_id] = sum(self.meter.pty_rate.get(p, 0.0)
                                     for p in pids)
            self.ws_pty_w[ws_id] = sum(self.meter.pty_w_rate.get(p, 0.0)
                                       for p in pids)
            agents = set()
            for p in pids:
                agents |= (
                    self.meter.tree_comms.get(p, set()) & self.cfg["agent_comms"]
                )
            web_agents = set()
            for c in self.state.clients:
                if c.workspace_id != ws_id:
                    continue
                if c.klass in self.cfg["agent_classes"]:
                    agents.add(c.klass)
                    continue
                hit = _webapp_agent(c.klass,
                                    self.cfg["browser_agent_hosts"])
                if hit is None and _is_browser_klass(
                        c.klass, self.cfg["browser_classes"]):
                    hit = _title_agent(c.title, agent_names,
                                       self.cfg["browser_classes"])
                if hit:
                    agents.add(hit)
                    web_agents.add(hit)
            if agents:
                self.ws_agents[ws_id] = agents
                tree_pids = set()
                for p in pids:
                    tree_pids |= self.meter.tree_pids.get(p, set())
                io = min(self.ws_io[ws_id], self.cfg["agent_io_clip"])
                ema = self._io_ema[ws_id] = \
                    0.5 * self._io_ema.get(ws_id, 0.0) + 0.5 * io
                # db-scoped agents (devin/opencode) get precise in-flight
                # signals — their idle process chatter trips the generic
                # cpu/io thresholds and pins the ws "active" forever.
                db_agents = agents & {"devin", "opencode"}
                dlevel = (self._devin_live(tree_pids)
                          if "devin" in agents else 0)
                # a terminal repainting an animating TUI is active by
                # definition — covers the model's silent thinking that
                # no db row exposes (its newest node stops being
                # 'user' the moment the previous step committed).
                # repaint echo while the user types looks identical —
                # but keystrokes WRITE to the pty (wchar), a spinner
                # only reads; any write traffic means hands on keys
                pty_live = (
                    self.ws_pty[ws_id] > self.cfg["agent_pty_bps"]
                    and self.ws_pty_w[ws_id]
                        <= self.cfg["agent_pty_input_bps"])
                # web agents (a gemini/claude tab or --app window): the
                # only "working" signal is the shared browser cpu pool —
                # gated on no browser MPRIS Playing so media playback
                # doesn't read as agent work, and streaked past the
                # ~2s media-status refresh so a video's start spike
                # can't blip the pad. NOTE: an occluded tab throttles
                # to idle cpu — real thinking only shows while the
                # window renders.
                self._web_streak[ws_id] = \
                    self._web_streak.get(ws_id, 0) + 1 \
                    if (web_agents
                        and 0 < self.cfg["browser_agent_cpu"]
                            < self._browser_cpu
                        and not self._browser_media) else 0
                web_live = bool(web_agents) \
                    and self._web_streak[ws_id] >= 4
                want = (
                    dlevel > 0
                    or pty_live
                    or web_live
                    or ("opencode" in agents and (
                        self._opencode_live(tree_pids)
                        or self._agent_fresh("opencode", tree_pids, now)))
                    or (not db_agents and (
                        self.ws_cpu[ws_id] > self.cfg["agent_busy_cpu"]
                        or ema > self.cfg["agent_io_bps"]
                        or any(self._agent_fresh(a, tree_pids, now)
                               for a in agents)))
                )
                if want and db_agents:
                    self._db_hold[ws_id] = now
                # debounce: active only after 2 consecutive active polls;
                # db agents get a short hold past the last sign of life
                n = self._act_streak[ws_id] = \
                    self._act_streak.get(ws_id, 0) + 1 if want else 0
                if n >= 2 or (db_agents and
                              now - self._db_hold.get(ws_id, 0)
                              < DB_HOLD_SECS):
                    self.ws_state[ws_id] = "active"
                st = self.ws_state.get(ws_id, "idle")
                if st == "idle" and \
                        self._last_logged_state.get(ws_id) == "active":
                    # work just ended — the robot takes a breather
                    self._relief_until[ws_id] = now + RELIEF_SECS
                if st != self._last_logged_state.get(ws_id):
                    self._last_logged_state[ws_id] = st
                    print(f"ws {ws_id} {','.join(sorted(agents))}: {st} "
                          f"(cpu={self.ws_cpu[ws_id]:.0f}% "
                          f"io={io:.0f}B/s)", file=sys.stderr, flush=True)
        if now - self._last_io_log > 20 and self.ws_agents:
            self._last_io_log = now
            for ws_id, agents in self.ws_agents.items():
                print(f"sample ws {ws_id}: io={self.ws_io[ws_id]:.0f}B/s "
                      f"ema={self._io_ema.get(ws_id, 0):.0f} "
                      f"pty={self.ws_pty[ws_id]:.0f}/"
                      f"{self.ws_pty_w[ws_id]:.0f}B/s "
                      f"cpu={self.ws_cpu[ws_id]:.0f}% "
                      f"bcpu={self._browser_cpu:.0f}%"
                      f"{' media' if self._browser_media else ''}",
                      file=sys.stderr, flush=True)
        self.sys_sample = self.sys.sample()

    def _agent_fresh(self, comm: str, pids: set[int], now: float) -> bool:
        """Was this agent's log/state file touched recently?"""
        pats = self.cfg["agent_log_dirs"].get(comm)
        if not pats:
            return False
        if isinstance(pats, str):
            pats = [pats]
        hits = []
        for pat in pats:
            pat = os.path.expanduser(pat)
            hits.extend([pat.replace("{pid}", str(p)) for p in pids]
                        if "{pid}" in pat else [pat])
        for p in hits:
            for f in glob.glob(p):
                try:
                    if now - os.path.getmtime(f) < self.cfg["agent_log_secs"]:
                        return True
                except OSError:
                    continue
        return False

    def _opencode_live(self, pids: set[int]) -> bool:
        """An opencode session run from this tree's cwd is generating or
        running a tool (opencode.db: newest assistant message without
        time.completed, or a session_part in flight).

        Scopes sessions to the workspace via the cwds of this tree's
        opencode processes — the directories they were launched in."""
        cwds = set()
        for p in pids:
            try:
                with open(f"/proc/{p}/comm") as fh:
                    if fh.read().strip() == "opencode":
                        cwds.add(os.readlink(f"/proc/{p}/cwd"))
            except OSError:
                pass
        if not cwds:
            return False
        try:
            db = sqlite3.connect(
                f"file:{OPENCODE_DB}?mode=ro", uri=True)
            try:
                ph = ",".join("?" * len(cwds))
                sids = [r[0] for r in db.execute(
                    f"SELECT id FROM session_v2 WHERE directory IN ({ph})",
                    tuple(cwds))]
                if not sids:
                    return False
                ph = ",".join("?" * len(sids))
                if db.execute(
                        f"SELECT 1 FROM session_part WHERE session_id IN ({ph})"
                        " AND json_extract(data,'$.state.status')"
                        " IN ('streaming','running','pending') LIMIT 1",
                        tuple(sids)).fetchone():
                    return True
                # run still going while the newest assistant message is
                # unfinished or ended requesting tool calls (the model's
                # next turn hasn't landed yet); done on finish='stop'.
                # 30min bound keeps stale killed sessions from sticking.
                recent_ms = (time.time() - 1800) * 1000
                for sid in sids:
                    row = db.execute(
                        "SELECT time_created,"
                        "       json_extract(data,'$.time.completed'),"
                        "       json_extract(data,'$.finish')"
                        " FROM session_message WHERE session_id=?"
                        " AND type='assistant'"
                        " ORDER BY time_created DESC LIMIT 1", (sid,)
                    ).fetchone()
                    if (row and row[0] > recent_ms
                            and (row[1] is None
                                 or (row[2] or "") == "tool-calls")):
                        return True
                return False
            finally:
                db.close()
        except sqlite3.Error:
            return False

    def _devin_live(self, pids: set[int]) -> int:
        """0 = idle, 1 = recent streamed activity, 2 = structurally
        mid-turn. Signals, all from sessions.db:

        - a prompt is unanswered: the newest message_nodes row is
          role 'user' — the model owes a response, however long it
          thinks before streaming anything (capped at 15min so a
          dead session can't pin the pad forever)
        - a tool is in flight: a recent 'tool:' live row whose
          tool_call_state row is missing or not yet final
        - level 1 only: a streamed item began recently
          (thought:/text:/tool: live rows) or last_activity_at is fresh.

        2 arms the idle-hold; 1 doesn't, so the pad releases ~12s after
        the final message instead of lingering on stale timestamps.
        """
        sessions = []
        for f in glob.glob(DEVIN_DIR + "/session_locks/*.lock"):
            try:
                with open(f) as fh:
                    if int(fh.read().strip()) in pids:
                        sessions.append(os.path.basename(f)[:-5])
            except (OSError, ValueError):
                continue
        if not sessions:
            return 0
        level = 0
        try:
            db = sqlite3.connect(
                f"file:{DEVIN_DIR}/sessions.db?mode=ro", uri=True)
            try:
                for s in sessions:
                    # newest committed node being 'user' = a prompt is
                    # owed a response (assistant nodes commit per step)
                    row = db.execute(
                            "SELECT json_extract(chat_message,'$.role'),"
                            "       created_at"
                            " FROM message_nodes WHERE session_id=?"
                            " ORDER BY created_at DESC, row_id DESC"
                            " LIMIT 1", (s,)).fetchone()
                    if (row and row[0] == 'user'
                            and row[1] > time.time() - 900):
                        return 2
                    if db.execute(
                            "SELECT 1 FROM live_row_times l"
                            " WHERE l.session_id=?"
                            " AND l.row_key LIKE 'tool:%'"
                            " AND julianday(l.started_at)"
                            "     > julianday('now','-900 seconds')"
                            " AND NOT EXISTS ("
                            "  SELECT 1 FROM tool_call_state t"
                            "  WHERE t.session_id=l.session_id"
                            "   AND t.tool_call_id=substr(l.row_key,6)"
                            "   AND json_extract(t.tool_call_update_json,"
                            "                    '$.status')"
                            "       IN ('completed','failed','cancelled'))"
                            " LIMIT 1", (s,)).fetchone():
                        return 2
                ph = ",".join("?" * len(sessions))
                if db.execute(
                        f"SELECT 1 FROM live_row_times"
                        f" WHERE session_id IN ({ph})"
                        " AND julianday(started_at)"
                        "     > julianday('now','-12 seconds')"
                        " LIMIT 1", tuple(sessions)).fetchone():
                    level = 1
                elif db.execute(
                        f"SELECT 1 FROM sessions WHERE id IN ({ph})"
                        " AND CAST(last_activity_at AS INTEGER)"
                        "     > unixepoch('now','-12 seconds')"
                        " LIMIT 1", tuple(sessions)).fetchone():
                    level = 1
            finally:
                db.close()
        except sqlite3.Error:
            pass
        return level

    # -- pads & groups ---------------------------------------------------------

    def update_pads(self) -> None:
        if self._mode == "audio":
            self._audio.update_pads()
            return
        if self._mode == "jam":
            self._jam.update_pads()
            return
        if self._mode == "games":
            self._games.update_pads()
            return
        if time.time() < self._erase_flash_at:
            # one orange all-pads blink confirms the VRAM sweep — the
            # erase button's own led is single-color white hardware
            for i in range(16):
                self.dev.set_pad_rgb(i, *ERASE_FLASH)
            return
        mon = self.focused_monitor()
        for idx in range(16):
            if idx == DICTATION_PAD:
                # dark at rest; recording-dot blink while voxtype
                # listens, a brief green flash on the Enter tap
                if self._dictation:
                    rgb = (DICTATION_LIVE
                           if int(time.time() * 2) % 2 else (0, 0, 0))
                elif time.time() < self._dict_flash_until:
                    rgb = DICTATION_FLASH
                else:
                    rgb = (0, 0, 0)
                self.dev.set_pad_rgb(idx, *rgb)
                continue
            if mon is None or idx > 9:
                self.dev.set_pad_rgb(idx, 0, 0, 0)
                continue
            ws_id = mon.block * 10 + idx + 1
            cls = self.ws_class(ws_id)
            rgb = COLORS[cls]
            rgb = boost(rgb) if mon.active_ws == ws_id else dim(rgb, 0.35)
            self.dev.set_pad_rgb(idx, *rgb)

    def update_groups(self) -> None:
        if self._mode == "audio":
            self._audio.update_groups()
            return
        if self._mode == "jam":
            self._jam.update_groups()
            return
        if self._mode == "games":
            self._games.update_groups()
            return
        for gi, mon in enumerate(self.state.monitors[:8]):
            best = "empty"
            for slot in range(1, 11):
                ws_id = mon.block * 10 + slot
                cls = self.ws_class(ws_id)
                if PRIORITY.index(cls) < PRIORITY.index(best):
                    best = cls
            rgb = COLORS[best]
            rgb = boost(rgb) if mon.focused else dim(rgb, 0.25)
            self.dev.set_group_rgb(gi, *rgb)
        for gi in range(len(self.state.monitors), 8):
            self.dev.set_group_rgb(gi, 0, 0, 0)

    def update_buttons(self) -> None:
        """Display-button LEDs: flash on press, dim while a bound
        server's port is up, blink while a serve is starting."""
        # CONTROL is the mode key — keep it lit white in both modes
        self.dev.set_button_led("control", 30)
        if self._mode == "audio":
            self._audio.update_buttons()
            return
        if self._mode == "jam":
            self._jam.update_buttons()
            return
        if self._mode == "games":
            self._games.update_buttons()
            return
        now = time.time()
        if now - self._ports_at > 0.75:        # port probes, ~1Hz
            self._ports_at = now
            self._port_state = {
                p: self._port_up(p)
                for p in {s["port"] for s in self._button_specs.values()
                          if isinstance(s, dict) and "port" in s}}
        for i in range(1, 9):
            name = f"display{i}"
            spec = self._button_specs.get(name) or {}
            if now < self._btn_flash.get(name, 0.0):
                self.dev.set_button_led(name, 60)
            elif name in self._btn_starting:
                self.dev.set_button_led(
                    name, 45 if int(now * 2) % 2 else 0)
            elif spec.get("port") is not None:
                self.dev.set_button_led(
                    name, 18 if self._port_state.get(spec["port"]) else 0)
            else:
                self.dev.set_button_led(name, 0)
        # PLAY: breathing pulse while playing, solid dim when a
        # player exists but is paused/stopped
        if now < self._play_flash_at:
            led = 127
        elif self._player_playing:
            led = int(PLAY_LED_LIVE *
                      (0.4 + 0.6 * (0.5 + 0.5 * math.sin(now * 3.0))))
        elif self._has_player:
            led = PLAY_LED_IDLE
        else:
            led = 0
        self.dev.set_button_led("play", led)
        # REC: record blink while dictation is live; dark at rest —
        # voxtype can self-stop (max_duration_secs), _watch_dictation
        # keeps the flag honest
        self.dev.set_button_led(
            "rec", 127 if self._dictation and int(now * 2) % 2 else 0)
        # erase LED is orange — one flash confirms the VRAM sweep
        self.dev.set_button_led(
            "erase", 127 if now < self._erase_flash_at else 0)

    # -- left screen: system stats ---------------------------------------------

    def draw_stats(self, c: lcd.Canvas) -> None:
        s = self.sys_sample
        rows: list[tuple[str, float]] = [
            (g.name, g.util / 100) for g in s.gpus
        ]
        vram_used = sum(g.vram_used for g in s.gpus)
        vram_total = sum(g.vram_total for g in s.gpus)
        if vram_total:
            rows.append(("VRM", vram_used / vram_total))
        if not s.gpus:
            rows.append(("GPU", 0.0))
        rows += [
            ("RAM", s.ram_used / s.ram_total if s.ram_total else 0),
            ("CPU", s.cpu / 100),
        ]

        n = len(rows)
        rh = max(9, lcd.HEIGHT // n)
        for i, (label, frac) in enumerate(rows):
            y = i * rh + (rh - self.font_s.height) // 2
            c.text(2, y, label, self.font_s)
            c.frame_rect(36, y, lcd.WIDTH - 4 - 36, self.font_s.height)
            c.hbar(37, y + 1, lcd.WIDTH - 4 - 38, self.font_s.height - 2,
                   frac)

    # -- right screen: robot / workspace info -----------------------------------

    def draw_robot(self, c: lcd.Canvas, mode: str, t: float,
                   relief_t: float = 0.0) -> None:
        """1bpp robot head on the left ~90px.

        mode: active | idle | relief (a brief "phew" right after work).
        """
        x0, y0 = 6, 4
        cx = x0 + 37
        active = mode == "active"
        relief = mode == "relief"

        def fill(x, y, w, hh, on=True):
            for yy in range(y, y + hh):
                for xx in range(x, x + w):
                    c.set(xx, yy, on)

        # antenna: stalk + ball (ball pulses while active)
        fill(cx - 1, y0 + 2, 2, 8)
        fill(cx - 2, y0, 4, 4, not active or int(t * 2) % 2 == 0)

        # ears
        fill(x0 + 2, y0 + 20, 6, 16)
        fill(x0 + 66, y0 + 20, 6, 16)
        # head: filled rounded rect
        fill(x0 + 8, y0 + 8, 58, 44)
        for dx, dy in ((0, 0), (57, 0), (0, 43), (57, 43)):
            fill(x0 + 8 + dx, y0 + 8 + dy, 2, 2, False)
        # neck + shoulders
        fill(x0 + 30, y0 + 52, 14, 4)
        fill(x0 + 18, y0 + 56, 38, 4)

        # active: scrolling brainwave across the forehead
        if active:
            for xx in range(x0 + 16, x0 + 58):
                yy = y0 + 15 + int(2.5 * math.sin(xx * 0.55 + t * 7))
                c.set(xx, yy, False)
                c.set(xx, yy + 1, False)

        # idle only: pick a little gesture now and then (never the same
        # twice in a row); relief and active skip the rotation, and
        # looking at a touched control postpones the next pick
        looking = not active and not relief and t < self._look_until
        if not active and not relief and not looking \
                and t >= self._anim_next:
            self._anim = random.choice(
                [a for a in ROBOT_ANIMS if a != self._anim])
            self._anim_at = t
            self._anim_until = t + random.uniform(*ROBOT_ANIMS[self._anim])
            self._anim_next = self._anim_until + random.uniform(18, 55)
        anim = (self._anim
                if not active and not relief and not looking
                and t < self._anim_until else "")

        # eyes: black holes + white pupils. active = pupils up at the
        # brainwave; both modes wander to random spots and blink.
        blink = (t % 3.0) < 0.16
        if t >= self._pupil_until:
            self._pupil_x = random.choice([x for x in (0, 3, 6)
                                           if x != self._pupil_x])
            self._pupil_until = t + random.uniform(0.8, 3.5)
        px = self._pupil_x
        py = y0 + 24
        if anim == "glance":
            # one smooth sweep across both eyes and back
            ph = (t - self._anim_at) / max(0.01,
                                           self._anim_until - self._anim_at)
            px = int(round(3 + 3 * math.sin(2 * math.pi * ph)))
        if looking:
            # pupils down at the control, pushed toward its side
            px = (0, 3, 6)[self._look_dir + 1]
            py = y0 + 27
        for i, ex in enumerate((x0 + 20, x0 + 44)):
            if relief:
                # happy closed arcs ^^
                for xx in range(ex + 1, ex + 11):
                    dy = int(3 * (1 - ((xx - ex - 5.5) / 5.5) ** 2))
                    c.set(xx, y0 + 26 - dy, False)
                    c.set(xx, y0 + 27 - dy, False)
                continue
            if blink or (anim == "wink" and i == 1):
                fill(ex, y0 + 26, 12, 2, False)
                continue
            if anim == "doze":
                fill(ex, y0 + 23, 12, 5, False)    # heavy lids, no pupil
                continue
            fill(ex, y0 + 21, 12, 12, False)
            if active:
                fill(ex + px, y0 + 21, 6, 3)       # up, wandering
            else:
                fill(ex + 1 + px, py, 5, 5)

        # mouth: flat line; smiling during smile/relief
        smiling = relief or anim == "smile"
        if relief:
            # a bead of sweat sliding down the temple — the "phew"
            dy = y0 + 8 + int(min(1.0, relief_t / 2.0) * 18)
            for row, w in ((0, 2), (1, 4), (2, 4), (3, 2)):
                fill(x0 + 59 - w // 2, dy + row, w, 1, False)
            fill(x0 + 63, y0 + 12, 2, 2, False)     # a second tiny drop
        if smiling:
            cxm = x0 + 37
            for xx in range(x0 + 22, x0 + 52):
                dy = int(3 * ((xx - cxm) / 15.0) ** 2)
                c.set(xx, y0 + 42 - dy, False)
                c.set(xx, y0 + 43 - dy, False)
        else:
            fill(x0 + 22, y0 + 42, 30, 2, False)

    def _agent_name(self, comm: str) -> str:
        return AGENT_NAMES.get(comm, comm.replace("-", " ").title())

    @staticmethod
    def _app_label(cl: hypr.Client) -> str:
        """'Google Keep - Google Chrome' -> 'Google Keep'; else the title."""
        title = cl.title.strip()
        if not title:
            return cl.klass or "?"
        head, sep, tail = title.rpartition(" - ")
        if sep and head and _norm(tail) == _norm(cl.klass):
            return head
        return title

    def draw_right(self, c: lcd.Canvas, t: float) -> None:
        mon = self.focused_monitor()
        if mon is None:
            return
        ws = mon.active_ws
        agents = sorted(self.ws_agents.get(ws, set()))
        f = self.font_s
        if agents:
            mode = self.ws_state.get(ws, "idle")
            remain = self._relief_until.get(ws, 0.0) - t
            if mode == "idle" and remain > 0:
                mode = "relief"
            self.draw_robot(c, mode, t, relief_t=RELIEF_SECS - max(0, remain))
            x = 98
            maxw = (lcd.WIDTH - 8 - x) // (f.width + 1)
            names = [self._agent_name(a) for a in agents]
            rh = max(f.height + 2, 64 // len(names))
            for i, n in enumerate(names):
                c.text(x, i * rh + (rh - f.height) // 2, n[:maxw], f)
        else:
            maxw = (lcd.WIDTH - 8 - 2) // (f.width + 1)
            labels, seen = [], set()
            for cl in sorted(
                (cl for cl in self.state.clients if cl.workspace_id == ws),
                key=lambda cl: (cl.x, cl.y, cl.address),
            ):
                lab = self._app_label(cl)
                if lab not in seen:
                    seen.add(lab)
                    labels.append(lab)
            if not labels:
                return
            n = min(len(labels), 7)
            if len(labels) > n:
                labels[n - 1] = f"+{len(labels) - n + 1} more"
            rh = max(f.height + 1, 64 // n)
            for i, lab in enumerate(labels[:n]):
                c.text(2, i * rh + (rh - f.height) // 2, lab[:maxw], f)

    # -- screens ----------------------------------------------------------------

    def draw_info(self, c: lcd.Canvas, half: int) -> None:
        """Help screen: boxed captions for the 4 display buttons on top,
        shortcut lines in the middle, knob captions along the bottom —
        each column aligned with its physical control (NI-style)."""
        f = self.font_s
        colw = lcd.WIDTH // 4                     # 64px per control column
        for i in range(4):
            cap = self._button_caption(f"display{half * 4 + i + 1}")
            if not cap:
                continue
            x0 = i * colw
            tw = len(cap) * (f.width + 1)
            c.fill_rect(x0 + 2, 0, colw - 4, f.height + 2)
            c.text(x0 + (colw - tw) // 2, 1, cap, f, on=False)
        y1 = f.height + 3
        c.fill_rect(0, y1, lcd.WIDTH, 1)
        if half == 0:
            self._info_pads(c, y1 + 1)
        else:
            self._info_ctrls(c, y1 + 1)
        y2 = lcd.HEIGHT - f.height - 4
        c.fill_rect(0, y2, lcd.WIDTH, 1)
        for i in range(4):
            cap = KNOB_INFO[half * 4 + i]
            if not cap:
                continue
            x0 = i * colw
            tw = len(cap) * (f.width + 1)
            c.text(x0 + (colw - tw) // 2, y2 + 2, cap, f)

    def _info_pads(self, c: lcd.Canvas, y0: int) -> None:
        """Pad pictogram + gesture columns for the left info screen."""
        f = self.font_s
        gx, gy, s = 6, y0 + 8, 5
        for r in range(4):
            for col in range(4):
                x, y = gx + col * (s + 1), gy + r * (s + 1)
                n = 4 * r + col + 1               # MK2: bottom row 13-16
                if n == 16:
                    c.fill_rect(x, y, s, s)
                else:
                    c.frame_rect(x, y, s, s)
        for y, a, b in (
            (y0 + 3, "TAP:WS", "PLAY:AUDIO"),
            (y0 + 15, "HOLD:WEB", "16:DICT"),
            (y0 + 27, "2x:TERM", "16X2:ENTER"),
        ):
            c.text(38, y, a, f)
            c.text(140, y, b, f)

    def _info_ctrls(self, c: lcd.Canvas, y0: int) -> None:
        """Icon rows for the non-pad controls (right info screen)."""
        f = self.font_s
        for i, (icon, a, b) in enumerate((
            ("grp", "A-H:MONITOR", None),
            ("jog", "WHEEL:CYCLE", "CLICK:CLOSE"),
            ("info", "SHIFT:PEEK", None),
            ("lock", "DIM 0%:LOCK", "100%:UNLOCK"),
        )):
            y = y0 + 1 + i * 10
            self._icon(c, 4, y, icon)
            c.text(16, y, a, f)
            if b:
                c.text(132, y, b, f)

    def _icon(self, c: lcd.Canvas, x: int, y: int, kind: str) -> None:
        if kind == "jog":
            for i in range(8):
                for j in range(8):
                    d2 = (i - 3.5) ** 2 + (j - 3.5) ** 2
                    if 5 <= d2 <= 12:
                        c.set(x + i, y + j)
            c.set(x + 6, y)
            c.set(x + 7, y + 1)
        elif kind == "grp":
            for dx, dy in ((0, 0), (5, 0), (0, 5), (5, 5)):
                c.fill_rect(x + dx, y + dy, 3, 3)
        elif kind == "lock":
            c.frame_rect(x + 2, y, 4, 4)
            c.fill_rect(x + 1, y + 3, 6, 5)
        elif kind == "info":
            c.frame_rect(x, y, 8, 8)
            c.text(x + 3, y + 1, "i", self.font_s)

    def _draw_splash(self, left: lcd.Canvas, right: lcd.Canvas,
                     t: float) -> None:
        """Mode-switch splash: chunky logo left, mode vignette right.
        Jam is not HYPR branding — it sprays its own graffiti wall."""
        if self._mode == "jam" and self._jam is not None:
            self._jam.draw_splash_left(left)
        elif self._mode == "games":
            self._games.draw_splash_left(left)
        else:
            word = {"audio": "AUDIO", "jam": "JAM"}.get(self._mode,
                                                        "CONTROL")
            pitch = 6 * 6 + 2
            lcd.logo_text(left, "HYPR",
                          (lcd.WIDTH - (4 * pitch - 2)) // 2, 4)
            lcd.logo_text(left, word,
                          (lcd.WIDTH - (len(word) * pitch - 2)) // 2, 36)
        if self._mode == "audio":
            self._audio.draw_splash_anim(right, t)
        elif self._mode == "games":
            self._games.draw_splash_anim(right, t)
        elif self._mode == "jam" and self._jam is not None:
            self._jam.draw_splash_anim(right, t)
        else:
            # the control vignette: 4x4 pads sweeping on the left half,
            # four little robots keeping watch on the right
            gx, gy, s = 16, 4, 11
            sweep = int(t * 6) % 4
            for r in range(4):
                for col in range(4):
                    x, y = gx + col * (s + 3), gy + r * (s + 3)
                    (right.fill_rect if col == sweep
                     else right.frame_rect)(x, y, s, s)
            # signal bus: stub out of the pad grid -> riser -> trunk
            # over the antennas -> a fork dropping toward each robot
            # (ends 2px above the antenna ball)
            cxs = [106 + i * 44 for i in range(4)]
            tx, ty, drop = 74, 8, 13
            right.fill_rect(68, 32, tx - 68, 1)     # feed stub
            right.fill_rect(tx, ty, 1, 33 - ty)     # riser
            right.fill_rect(tx, ty, cxs[-1] - tx + 1, 1)  # trunk
            for cx in cxs:
                right.fill_rect(cx, ty, 1, drop)    # fork down
            # packets drifting pads -> robots: a sparse conveyor of
            # 4px gaps (antenna-ball size) spaced 64px apart, round-
            # robin to the four forks; each vanishes at the fork tip
            rise = 33 - ty
            span_max = rise + (cxs[-1] - tx) + drop
            for i in range(5):
                tgt = cxs[i % 4]
                span = rise + (tgt - tx) + drop
                d = (t * 52 + i * 64) % (span_max + 64)
                if d >= span:
                    continue                    # already delivered
                if d < rise:
                    right.fill_rect(tx, int(32 - d), 1, 4, False)
                elif d < rise + tgt - tx:
                    right.fill_rect(tx + int(d - rise), ty, 4, 1,
                                    False)
                else:
                    right.fill_rect(
                        tgt, ty + int(d - rise - (tgt - tx)), 1, 4,
                        False)
            for i in range(4):
                mini_robot(right, 106 + i * 44, 34, i * 0.7 + 0.3, t)

    def update_screens(self, force: bool = False) -> None:
        if not self.use_screens or self._screens_off:
            return
        t = time.time()
        left = lcd.Canvas()
        right = lcd.Canvas()
        if t < self._splash_until:
            # splash beats peek: SHIFT+CONTROL switches modes backward,
            # and the mode name is exactly the feedback that gesture
            # needs — hiding it behind the peek screen until shift
            # comes up would leave the switch unconfirmed
            self._draw_splash(left, right, t)
        elif self.dev.shift_held():
            if self._mode == "audio":
                self._audio.draw_info(left, 0)
                self._audio.draw_info(right, 1)
            elif self._mode == "jam" and self._jam is not None:
                self._jam.draw_info(left, 0)
                self._jam.draw_info(right, 1)
            elif self._mode == "games":
                self._games.draw_info(left, 0)
                self._games.draw_info(right, 1)
            else:
                self.draw_info(left, 0)
                self.draw_info(right, 1)
        elif self._mode == "audio":
            self._audio.draw_left(left, t)
            self._audio.draw_right(right, t)
        elif self._mode == "jam" and self._jam is not None:
            self._jam.draw_left(left, t)
            self._jam.draw_right(right, t)
        elif self._mode == "games":
            self._games.draw_left(left, t)
            self._games.draw_right(right, t)
        else:
            self.draw_stats(left)
            self.draw_right(right, t)
        for disp, canv in ((0, left), (1, right)):
            h = hash(bytes(canv.buf))
            if h != self._screen_hash[disp]:
                # rate-limit uploads: audio mode ticks at ~30Hz and a
                # screen write is 8 HID chunks — uncapped, animations
                # flood the MK2's input side and stall the firmware
                if t - self._disp_at[disp] < 0.033:
                    continue            # drop frame, keep stale hash
                self._disp_at[disp] = t
                try:
                    self.dev.send_display(disp, canv.buf)
                except OSError as e:
                    print(f"display {disp} write failed: {e}", file=sys.stderr)
                    self.use_screens = False
                    break
                self._screen_hash[disp] = h

    # -- run --------------------------------------------------------------------

    def splash(self) -> None:
        palette = [COLORS[k] for k in PRIORITY]
        for i in range(16):
            self.dev.set_pad_rgb(i, *palette[i % len(palette)])
            self.dev.flush_leds()
            time.sleep(0.03)

    def _sleep_watch(self) -> None:
        """Black out on suspend, repaint on resume (logind PrepareForSleep)."""
        cmd = ["busctl", "wait", "org.freedesktop.login1",
               "/org/freedesktop/login1",
               "org.freedesktop.login1.Manager", "PrepareForSleep"]
        while not self.stop.is_set():
            try:
                p = subprocess.Popen(cmd, stdout=subprocess.PIPE,
                                     stderr=subprocess.DEVNULL, text=True)
            except OSError:
                return
            while p.poll() is None and not self.stop.is_set():
                time.sleep(0.2)
            if self.stop.is_set():
                p.kill()
                return
            sig = p.stdout.read() if p.stdout else ""
            if "true" in sig:
                self.sleeping = True
                self.dev.blackout()
                self.dev.set_display_backlight(False)
            elif "false" in sig:
                if not self._screens_off:
                    self.dev.set_display_backlight(True)
                self.dev.mark_leds_dirty()
                self._screen_hash = [None, None]
                self.sleeping = False
            else:
                time.sleep(1.0)

    def run(self) -> None:
        reader = threading.Thread(
            target=maschine.reader_loop, args=(self.dev, self.stop), daemon=True
        )
        reader.start()
        threading.Thread(target=self._sleep_watch, daemon=True).start()
        self.splash()
        # boot greeting: the same HYPR CONTROL splash a mode switch
        # plays — the pads say 'ready' the way they do everywhere else
        self._splash_until = time.time() + 1.5
        last_poll = 0.0

        while not self.stop.is_set():
            if self.dev.dead:
                print("device lost — waiting for reconnect", flush=True)
                while not self.stop.is_set() and not self.dev.reopen():
                    time.sleep(2.0)
                if self.stop.is_set():
                    break
                print(f"reconnected on {self.dev.path}", flush=True)
                self._screen_hash = [None, None]
                # a re-plugged unit is the same user-facing moment as
                # a boot: blank screens, pads back — greet like it
                self._splash_until = time.time() + 1.5

            now = time.time()
            if self._follow_at and now >= self._follow_at:
                self._follow_at = 0.0
                try:
                    self._jog_after_close()
                except Exception as e:
                    print(f"follow focus failed: {e}",
                          file=sys.stderr, flush=True)

            if now - last_poll >= self.cfg["poll_interval"]:
                last_poll = now
                try:
                    self.poll()
                except Exception as e:
                    print(f"poll failed: {e}", file=sys.stderr, flush=True)

            if self.sleeping:
                time.sleep(self.cfg["tick"])
                continue
            if now - self._media_at > 2.0:
                self._media_at = now
                try:
                    p = mpris.pick_player()
                    self._has_player = p is not None
                    self._player_playing = (
                        self._has_player and mpris.audible(p))
                    if self.cfg["browser_agent_cpu"] > 0:
                        self._browser_media = any(
                            mpris.status(n) == "Playing"
                            for n in mpris.players()
                            if _mpris_browser(
                                n, self.cfg["browser_classes"]))
                except Exception:
                    pass
            if self._mode == "audio":
                self._audio.tick(now)
            elif self._mode == "jam":
                self._jam.tick(now)
            elif self._mode == "games":
                self._games.tick(now)
            self._pad_long_press()
            self._watch_dictation(now)
            # queued encoder work — the reader thread only accumulates;
            # subprocess spawning happens here, once per tick at most
            if self._jog_dir:
                d, self._jog_dir = self._jog_dir, 0
                try:
                    self._jog_cycle(d)
                except Exception as e:
                    print(f"jog failed: {e}", file=sys.stderr, flush=True)
            if self._vol_acc:
                acc, self._vol_acc = self._vol_acc, 0.0
                try:
                    # omarchy script, not raw wpctl: it resolves through
                    # the EQ sink to the real device AND shows the OSD,
                    # like the keyboard's volume keys
                    hypr.output_volume(int(round(acc)))
                except Exception as e:
                    print(f"volume failed: {e}",
                          file=sys.stderr, flush=True)
            if self._b_pending and now - self._bwrite_at > 1.0:
                self._save_brightness()
            self.update_pads()
            self.update_groups()
            self._buttons()          # pick up buttons.toml edits
            self.update_buttons()
            self.update_screens()
            self.dev.flush_leds()
            # audio & jam run ~40Hz — fast beat probing for the
            # spectrum, live hit flashes for the pads; display uploads
            # stay capped below (MK2 input-side stalls under a 50Hz
            # two-screen report flood)
            time.sleep(0.025 if self._mode in ("audio", "jam", "games") else
                       self.cfg["tick"])

    def _save_brightness(self) -> None:
        self._b_pending = False
        self._bwrite_at = time.time()
        try:
            os.makedirs(os.path.dirname(STATE_PATH), exist_ok=True)
            with open(STATE_PATH, "w") as fh:
                fh.write(f"{self.dev.brightness:.3f}")
        except OSError:
            pass

    def shutdown(self) -> None:
        self.stop.set()
        self._audio.exit()
        if self._dictation:
            try:
                hypr.dictation("stop")
            except Exception:
                pass
        if self._b_pending:
            self._save_brightness()
        self.dev.blackout()
        self.dev.set_display_backlight(False)
        self.dev.close()


def main() -> None:
    ap = argparse.ArgumentParser(prog="quant-pads", description=__doc__)
    ap.add_argument("--no-screens", action="store_true",
                    help="don't touch the LCD displays")
    ap.add_argument("--selftest", action="store_true",
                    help="cycle all LEDs, print incoming events, then exit on Ctrl-C")
    ap.add_argument("--device", help="hidraw path (default: autodetect)")
    args = ap.parse_args()

    try:
        dev = maschine.MaschineMK2.open(args.device)
    except FileNotFoundError as e:
        print(e, file=sys.stderr)
        print("is the controller plugged in?",
              file=sys.stderr)
        sys.exit(1)
    except PermissionError:
        print(
            f"cannot open {args.device or maschine.find_hidraw()}: "
            "permission denied — install the udev rule "
            "(examples/99-maschine-mk2.rules, see README)",
            file=sys.stderr,
        )
        sys.exit(1)

    print(f"Maschine MK2 on {dev.path}", flush=True)

    if args.selftest:
        selftest(dev)
        return

    app = App(dev, load_config(), use_screens=not args.no_screens)

    def _sig(*_):
        # unwind through run()'s finally -> app.shutdown(). Raising (not
        # shutting down inline) avoids deadlocking if the signal lands
        # while the main thread holds the device write lock.
        raise SystemExit(0)

    signal.signal(signal.SIGINT, _sig)
    signal.signal(signal.SIGTERM, _sig)
    try:
        app.run()
    finally:
        app.shutdown()


def selftest(dev: maschine.MaschineMK2) -> None:
    print("selftest: cycling pad colors — press pads/buttons to see events")
    stop = threading.Event()
    dev.on_pad = lambda i, d, p: print(f"pad {maschine.PAD_LABELS[i]:2} "
                                       f"{'down' if d else 'up  '} p={p:.2f}")
    dev.on_button = lambda n, d: print(f"button {n} {'down' if d else 'up'}")
    dev.on_encoder = lambda i, d: print(f"encoder {i} delta {d}")
    t = threading.Thread(target=maschine.reader_loop, args=(dev, stop), daemon=True)
    t.start()
    for i in range(16):
        dev.set_pad_rgb(i, 0, 0, 90)
    for g in range(8):
        dev.set_group_rgb(g, 40, 0, 40)
    for name in maschine.BUTTON_LED_INDEX:
        dev.set_button_led(name, 30)
    for name in maschine.MISC_LED_INDEX:
        dev.set_button_led(name, 30)
    dev.flush_leds()
    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        pass
    finally:
        stop.set()
        dev.blackout()
        dev.close()


if __name__ == "__main__":
    main()
