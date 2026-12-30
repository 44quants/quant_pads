# Copyright (C) 2026 Krzysztof Suchcicki
# SPDX-License-Identifier: AGPL-3.0-or-later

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
color.  The dedicated PLAY button toggles media play/pause outside
Games (green LED while a player exists); pad 16
(bottom-right) is hold-to-dictate with a double-tap Enter, REC is
click-to-dictate — both blink while voxtype listens.
The jog wheel cycles every open window (monitors
A->H, then ws slot, then position) and clicks to close; knob 1 is
volume, 6/7 move the focused window across monitors/workspaces, 8 is
brightness of LEDs and screens. At 0% the unit locks until turned back to 100%.  The 8
buttons above the screens run user bindings from
~/.config/quant_pads/buttons.toml (run/serve+port/open specs); the
nav-cluster Enter button toggles fullscreen on the focused window, and
a triple-press of Erase sweeps GPU memory (unload all ollama models,
then deepseek stop).
Left LCD shows system stats; right LCD shows an animated robot on
agent workspaces, the workspace's app titles, or a clock on an empty one.

CONTROL opens this mode from anywhere.  STEP cycles Audio (audio.py) ->
Jam (jam.py) -> Games (games/), SHIFT+STEP goes back.  See docs/guide.md.
"""

from __future__ import annotations

import argparse
from collections import deque
import functools
import gc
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
import traceback

from . import activity, apps, assign, audio, clock, console, dashboard, eq, games, hypr, jobs, knobs, lcd, maschine, mpris, power, rack, robot, sessions, splash, stats, ui, usage
from .desk import Desk, Shared

try:
    from . import jam
except ImportError as e:                       # numpy missing, most likely
    jam = None
    print(f"jam mode unavailable ({e}) — control/audio unaffected",
          file=sys.stderr, flush=True)

DEFAULTS = {
    "poll_interval": 0.5,       # hyprland + cpu poll, seconds
    "tick": 0.05,               # control mode refresh (led/anim)
    "agent_busy_cpu": 8.0,      # cpu% above which an agent counts as active
    "agent_io_bps": 800.0,      # smoothed rchar+wchar B/s = active
    "agent_io_clip": 1000.0,    # single-poll io clipped to this before EMA
    "agent_pty_bps": 400.0,     # terminal pty traffic = an animating TUI
    "agent_pty_input_bps": 1.0, # pty *writes* = user typing, not a TUI
    "agent_log_secs": 10.0,     # log activity this recent = active
    "agent_log_dirs": {         # comm -> glob(s); {pid} expands to the agent pid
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
MODE_ORDER = ("control", "audio", "jam", "games")  # STEP walks all but the first
MODE_LED = 30             # CONTROL and STEP, the two mode keys
STATE_PATH = os.path.join(
    os.environ.get("XDG_STATE_HOME", os.path.expanduser("~/.local/state")),
    "quant_pads", "brightness")
DEVIN_DIR = os.path.expanduser("~/.local/share/devin/cli")
OPENCODE_DB = os.path.expanduser("~/.local/share/opencode/opencode.db")

# info-mode captions: index = knob 1..8 ("" = unassigned)
KNOB_INFO = [
    "VOL", "YT-5s", "", "", "", "WIN>MON", "WIN>WS", "DIM/LK",
]

# With SHIFT, per unit: what it sets, its name, the range and the default.
SCREEN_KNOBS = {
    7: ("contrast", "Contrast", maschine.CONTRASTS, maschine.CONTRAST),
    8: ("backlight", "Screen light", maschine.BACKLIGHTS, maschine.BACKLIGHT),
}

FRAME = 0.036             # audio, jam, games and splashes. Two full LCDs and
                          # the pads stay under 480 reports a second, the
                          # rate a 20 s soak ran without input gaps
MIN_FRAME = 0.005         # a burst of events cannot spin the loop faster
LCD_SETTLE_S = 0.6        # one safety repaint after motion stops
POWEROFF_SECS = 3.0       # the power-off question waits this long
RELIEF_SECS = 3.5         # celebration after a ws drops to idle
DB_HOLD_SECS = 3.0        # db agents: hold active this long past the
                          # last sign of life — the pty heartbeat
                          # bridges the long silent thinks, the hold
                          # just absorbs a stutter in either signal
ROBOT_ANIMS = {           # idle gestures -> (min_secs, max_secs)
    "shell": (2.6, 3.2),
    "binary": (2.8, 3.6),
    "scope": (2.6, 3.2),
    "wink": (0.6, 0.9),
    "shades": (2.4, 3.2),
    "doze": (2.5, 3.5),
}
# Pupil offsets in pixels, relative to the robot at x=46 on the RIGHT
# LCD. Pad column 2 is directly below it, between controls 5 and 6.
_DISPLAY_X = (-3, -3, -3, -2, -1, 1, 2, 3)
LOOK_BUTTONS = {
    **{f"display{i}": (x, -2) for i, x in enumerate(_DISPLAY_X, 1)},
    **{n: (-3, -1) for n in ("control", "step")},
    **{n: (-3, 0) for n in ("browse", "sampling", "browse_left", "browse_right")},
    **{n: (-3, 1) for n in ("all", "auto_write", "volume", "swing", "tempo",
                           "main", "master_left", "master_right", "enter", "note_repeat")},
    **{f"group_{letter}": (-3, 2) for letter in "ABCDEFGH"},
    **{n: (-3, 2) for n in ("restart", "transport_left", "transport_right",
                           "grid", "play", "rec", "erase", "shift")},
    **{n: (-2, 2) for n in ("scene", "pattern", "pad_mode", "navigate",
                           "duplicate", "select", "solo", "mute")},
}
LOOK_ENCODERS = (LOOK_BUTTONS["main"],) + tuple((x, 2) for x in _DISPLAY_X)
LOOK_PAD_COLUMNS = ((-2, 2), (0, 2), (2, 2), (3, 2))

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
CARRY_SECS = 5.0          # knob 6 keeps its window this long, see _move_window_mon
DICTATION_HOLD = 0.35     # hold this long before recording starts
DICTATION_LIVE = (180, 0, 0)
DICTATION_FLASH = (0, 140, 0)  # brief green on double-tap Enter

# dedicated PLAY button (bottom-right of the unit): play/pause outside
# Games; LED is lit green whenever an MPRIS player exists
PLAY_LED_IDLE = 30           # player present
PLAY_LED_LIVE = 90           # actually playing
ERASE_FLASH = (160, 50, 0)   # orange — erase's own led is white-only,
                             # so the confirmation blinks the pads

# comm -> display name on the right screen
AGENT_NAMES = {
    "devin": "Devin", "opencode": "OpenCode", "claude": "Claude",
    "aider": "Aider", "codex": "Codex", "gemini": "Gemini",
    "cursor-agent": "Cursor", "amp": "Amp", "goose": "Goose",
    "ollama": "Ollama", "chatgpt": "ChatGPT",
    "perplexity": "Perplexity", "copilot": "Copilot", "grok": "Grok",
}



def _is_browser_klass(klass: str, browser_classes) -> bool:
    """Real browser windows and '--app' web windows (chrome-<host>)."""
    return klass in browser_classes or klass.startswith(apps.WEB_PREFIXES)


def _webapp_agent(klass: str, hosts) -> str | None:
    """Agent behind a browser --app window: the class encodes the site's
    host, so a chat titled 'Codex Pricing and Access' can't fake Codex —
    the window IS gemini.google."""
    for pre in apps.WEB_PREFIXES:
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
    cfg = {}
    try:
        with open(CONFIG_PATH, "rb") as fh:
            cfg = tomllib.load(fh)
    except FileNotFoundError:
        pass
    except (OSError, ValueError) as e:
        print(f"config.toml: {e}", file=sys.stderr, flush=True)
    cfg = _checked(cfg)
    for k in ("agent_comms", "agent_classes", "browser_classes",
              "terminal_classes"):
        cfg[k] = set(cfg[k])
    return cfg


def _button_table(specs: dict) -> dict:
    """Keep usable buttons. One bad port must not take the pads down."""
    table = {}
    for name, spec in specs.items():
        problem = apps.problem(spec)
        if problem:
            print(f"buttons.toml: {name}: {problem}", file=sys.stderr, flush=True)
        else:
            table[name] = spec
    return table


def dim(rgb, f):
    return tuple(int(v * f) for v in rgb)


def boost(rgb):
    return tuple(min(127, int(v * 1.7) + 12) for v in rgb)


def _checked(cfg: dict) -> dict:
    """Drop config values of the wrong type instead of crashing on them later."""
    out = dict(DEFAULTS)
    for key, value in cfg.items():
        default = DEFAULTS.get(key)
        number = (isinstance(default, float) and type(value) in (int, float)
                  and math.isfinite(value))
        # Lists hold text, tables hold text or, for log files, lists of it.
        inside = (value if isinstance(value, list) else
                  [x for v in value.values() for x in
                   (v if key == "agent_log_dirs" and isinstance(v, list) else [v])]
                  if isinstance(value, dict) else [])
        fits = (number or type(value) is type(default) and not isinstance(value, float)
                and all(isinstance(x, str) for x in inside))
        if key not in DEFAULTS or not fits \
                or (key in ("poll_interval", "tick") and value <= 0):
            print(f"config.toml: ignoring {key} = {value!r}", file=sys.stderr, flush=True)
            continue
        out[key] = value
    return out


class App:
    # Class-level so that partially built instances in tests can use them.
    _wake = threading.Event()        # something visible changed, paint now
    _locked = False                  # from 0% brightness until 100%
    _matched_until = 0.0             # shows the screen level over the cheat sheet
    _desktop_moved = False           # Hyprland reported a focus or window change
    _away = False                    # in another mode since the last desktop poll
    _pin = ""                        # the monitor it stays on, else it follows the focus
    _carried = ("", 0.0)             # window that knob 6 took off the pinned monitor, until
    _refused_until = 0.0             # telling that a pin turned a group button down
    _led_mode = "control"
    _jam = None
    _intro = (None, 0.0, 0.0)        # what it introduces, start, last frame
    _notice = ("", 0.0)              # short message on the right LCD, end time
    _poweroff_at = 0.0               # when the power-off question came up
    _btn_held = None                 # (display button, press start)
    _assign = None                   # open naming dialog of a button
    _slept_at = (0.0, 0.0)           # awake and suspended seconds at sleep

    # The same for every connected controller, see desk.py.
    desk = functools.cached_property(lambda self: Desk())
    _sound = Shared(audio.Sound)
    meter = Shared(usage.CpuMeter)
    sys = Shared(stats.SystemStats)
    sys_sample = Shared(stats.Sample)
    state = Shared(hypr.State)
    ws_agents = Shared(dict)                 # ws id -> names
    ws_state = Shared(dict)                  # ws id -> "active"
    ws_work = Shared(dict)                   # ws id -> its longest span
    ws_spans = Shared(dict)                  # ws id -> agent name -> span
    _codex = Shared(activity.CodexTurns)
    _claude = Shared(activity.ClaudeTurns)
    _titles = Shared(dict)                   # agent pid -> session name
    _titles_at = Shared(float)
    _activity = Shared(dict)
    _identities = Shared(dict)
    _relief_until = Shared(dict)             # ws id -> end of the celebration
    _spans = Shared(dict)                    # agent -> stretch of work
    _poll_at = Shared(float)                 # last full desktop poll
    _has_player = Shared(bool)               # an MPRIS player exists
    _player_playing = Shared(bool)           # ...and reports Playing
    _browser_media = Shared(bool)
    _media_at = Shared(float)                # last MPRIS poll (~2s)
    _play_requests = Shared(deque)
    _jog_win = Shared(str)                   # window the jog focused or a knob moved
    _jog_step_at = Shared(float)             # when it did
    _btn_starting = Shared(set)              # display btns awaiting port
    _port_state = Shared(dict)               # port -> up, ~1s refresh
    _ports_at = Shared(float)
    _dictation = Shared(bool)                # dictation recording live
    _dictation_unit = Shared(lambda: None)   # the App that started it
    _dictation_at = Shared(float)            # when recording started
    _dict_stopped_at = Shared(float)         # last dictation stop
    _dict_check_at = Shared(float)           # last voxtype status poll
    _dict_enter_pending = Shared(bool)       # Enter waiter in flight

    def __init__(self, dev: maschine.MaschineMK2, cfg: dict,
                 use_screens: bool = True, desk: Desk | None = None):
        if desk is not None:
            self.desk = desk
        self.dev = dev
        self.cfg = cfg
        self.use_screens = use_screens
        self.stop = threading.Event()
        self._wake = threading.Event()
        self._last_errors: dict[str, str] = {}
        self.font = lcd.load_font()
        self.font_s = lcd.load_font(max_height=9)
        self._pupil_x = 3
        self._pupil_until = 0.0
        self._anim = ""
        self._anim_at = 0.0
        self._anim_until = 0.0
        self._anim_next = 0.0
        self._look_dir = (0, 0)
        self._look_until = 0.0
        self._screen_hash = [None, None]
        self._lcd_repaint_pending = [False, False]
        self._input_gaps = dev.input_gaps
        self._disp_at = [0.0, 0.0]      # last display upload per screen (fps cap)
        self.sleeping = False
        self._jog_down = False        # jog wheel currently pressed
        self._jog_dirty = False       # wheel turned around/while pressed
        self._jog_dir = 0             # queued jog direction (drained on tick)
        self._turned = deque()        # queued (knob, step) of knobs 2, 6 and 7
        self._last_jog_at = 0.0       # last jog delta timestamp
        self._jog_mute_until = 0.0    # ignore deltas until (post-release)
        self._vol_steps = 0           # pending volume % (flushed on tick)
        self._bwrite_at = 0.0         # last brightness state-file write
        self._b_pending = False       # brightness change not yet persisted
        self._last_pad_tap: dict[int, float] = {}   # pad idx -> last tap time
        self._pad_held: dict[int, float] = {}       # pad idx -> press start
        # Group button -> press start. Whoever pops it acts, so a release at
        # the two-second mark can't both pin and switch.
        self._group_held: dict[str, float] = {}
        self._follow_at = 0.0         # pending post-close focus jump
        self._follow = []             # windows after the closed one, in order
        self._screens_off = False     # brightness knob at zero
        self._mode = "control"                   # current mode name
        self._audio = audio.AudioMode(dev, self.font_s, self.font, self._sound)
        self._jam = (jam.JamMode(dev, self.font_s, self.font)
                     if jam else None)
        if self._jam is not None:
            self._jam.on_hit = self._wake.set
        self._audio.notify = self._say
        dev.urgent_pads = self._urgent_pads
        self._games = games.GamesMode(dev, self.font_s, self.font)
        self._modes = self._enabled_modes()
        self._splashes = splash.prepare(tuple(self._step_modes()))
        self._arrival = power.frames()
        self._farewell = power.frames(bye=True)
        self._boot_at = None
        self._boot_index = -1
        self._mode_changed = threading.Event()
        threading.Thread(target=self._mode_worker,
                         daemon=True).start()
        self._splash_until = 0.0                 # mode-switch splash
        self._knobs = knobs.Knobs()
        self._dict_flash_until = 0.0             # green Enter flash until
        self._play_flash_at = 0.0                # PLAY button press flash
        self._erase_last = 0.0                   # last erase press
        self._erase_count = 0                    # triple-click counter
        self._erase_flash_at = 0.0               # VRAM-sweep confirm flash
        self._button_specs: dict = {}
        self._buttons_mtime = 0.0
        self._btn_flash: dict[str, float] = {}   # display btn -> flash until

        self._pin = self._recall("monitor")
        for own in (True, False):
            try:
                level = max(0.0, min(1.0, float(self._recall("brightness", own))))
            except ValueError:
                continue
            # A new unit starts like the others, but never locked and dark.
            if own or level or not dev.serial:
                dev.brightness = level
            break
        self._screens_off = self._locked = dev.brightness <= 0.0
        for what, _, levels, _ in SCREEN_KNOBS.values():
            level = self._recall(what)
            if level.isdecimal() and int(level) in levels:
                setattr(dev, what, int(level))

        dev.on_pad = self._on_pad
        dev.on_pad_pressure = self._on_pad_pressure
        dev.on_button = self._on_button
        dev.on_encoder = self._on_encoder

    # -- helpers --------------------------------------------------------------

    def _say(self, text: str, secs: float = 1.8) -> None:
        """Tell the user why a press did nothing, or what it started."""
        self._notice = text, clock.now() + secs
        self._wake.set()

    def _say_locked(self) -> None:
        self._say("Locked: knob 8 to 100%")

    def _asking_poweroff(self, now: float) -> bool:
        return now - self._poweroff_at < POWEROFF_SECS

    def _draw_notice(self, c: lcd.Canvas, t: float) -> None:
        if self._mode == "control" and self._asking_poweroff(t):
            f = self.font_s
            c.clear()
            ui.label(c, 0, 8, 256, "POWER OFF?", self.font, "center")
            ui.badge(c, 28, 32, 200, "Press jog again", f)
            left = 1 - (t - self._poweroff_at) / POWEROFF_SECS
            ui.meter(c, 28, 52, 200, 5, left)
            return
        pinned = self._pinned() if self._mode == "control" and t < self._refused_until else None
        if pinned:
            c.clear()
            ui.label(c, 0, 10, 256, f"PINNED TO MONITOR {pinned.group}", self.font, "center")
            ui.badge(c, 28, 38, 200, f"Hold {pinned.group} 2s to unpin", self.font_s)
            return
        text, until = self._notice
        if t >= until:
            if self._mode != "control" or not self._dictation:
                return
            text = f"REC {activity.stopwatch(t - self._dictation_at)}"
        # Over the caption line, right of the robot and the terminal.
        c.fill_rect(98, 47, 158, 17, False)
        ui.badge(c, 99, 50, 154, text, self.font_s)

    def _state_file(self, what: str, own: bool = True) -> str:
        name = f"{what}-{self.dev.serial}" if own and self.dev.serial else what
        return os.path.join(os.path.dirname(STATE_PATH), name)

    def _recall(self, what: str, own: bool = True) -> str:
        """What this unit remembers. `own` off reads the time before there
        were several of them."""
        try:
            with open(self._state_file(what, own)) as fh:
                return fh.read().strip()
        except (OSError, ValueError):
            return ""

    def _remember(self, what: str, text: str) -> None:
        try:
            os.makedirs(os.path.dirname(STATE_PATH), exist_ok=True)
            with open(self._state_file(what), "w") as fh:
                fh.write(text)
        except OSError:
            pass

    def _toggle_pin(self, mon: hypr.Monitor) -> None:
        """Keep this controller on one monitor, whatever has the focus."""
        self._pin = "" if self._pin == mon.name else mon.name
        self._group_held.clear()        # another one held along is off now
        print(f"unit {self.dev.serial}: " + (f"stays on {mon.name}" if self._pin
              else "follows the focus"), file=sys.stderr, flush=True)
        self._say(f"Pinned to {mon.group}" if self._pin else "Unpinned", 3)
        jobs.submit("state", "pin", lambda: self._remember("monitor", self._pin), self)

    def _pinned(self, st: hypr.State | None = None) -> hypr.Monitor | None:
        """The monitor it is pinned to, unless that one is unplugged."""
        return next((m for m in (st or self.state).monitors if m.name == self._pin),
                    None) if self._pin else None

    def focused_monitor(self) -> hypr.Monitor | None:
        """The monitor this controller shows: its own one, else the focused."""
        pinned = self._pinned()
        if pinned:
            return pinned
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

    def _look(self, direction: tuple[int, int]) -> None:
        """Hands on a control — direct the idle robot."""
        self._look_dir = direction
        self._look_until = clock.now() + 1.6

    def _on_pad_pressure(self, idx: int, pressure: float) -> None:
        """Continuous pressure stream — only jam mode listens; cost is
        one method call per report in other modes."""
        if self._mode == "jam" and not self._locked:
            self._jam.on_pressure(idx, pressure)

    def _on_pad(self, idx: int, down: bool, pressure: float) -> None:
        self._wake.set()
        if down:
            self._boot_at = None
        if self._locked:
            if down:
                self._say_locked()
            return                      # only the dimmer works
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
            self._look(LOOK_PAD_COLUMNS[idx % 4])
        if idx == DICTATION_PAD:
            # hold >=DICTATION_HOLD -> dictate (pad blinks red while
            # recording); during a take ANY tap stops it, and a second
            # tap queues Enter to fire once the transcript is pasted —
            # voxtype types after we send stop, so an immediate Enter
            # would submit before the text lands. Idle double-tap is a
            # plain Enter (green flash). Never touches focus.
            now = clock.now()
            if down:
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
                elif not self._dictation:
                    self._pad_held[idx] = now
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
        now = clock.now()
        self._pad_held[idx] = now
        # a real second tap is >120ms out; closer together is pad bounce
        gap = now - self._last_pad_tap.get(idx, -1)
        double = 0.12 < gap < 0.4
        self._last_pad_tap[idx] = now
        try:
            print(f"pad {maschine.PAD_LABELS[idx]}: focus ws {slot} "
                  f"on {mon.name}", file=sys.stderr, flush=True)
            hypr.focus_workspace(slot, mon.name)
            self._jog_step_at = 0.0     # the wheel goes on from here
            if double:
                print(f"pad {maschine.PAD_LABELS[idx]}: spawn terminal",
                      file=sys.stderr, flush=True)
                hypr.spawn_terminal()
        except Exception as e:
            print(f"pad action failed: {e}", file=sys.stderr, flush=True)

    def _pad_long_press(self) -> None:
        """Pad held >=600ms -> open browser on that pad's workspace."""
        if self._locked or self._mode != "control":
            return                      # locked / non-control pads don't hold
        now = clock.now()
        mon = self.focused_monitor()
        if mon is None:
            self._pad_held.clear()
            return
        for idx, t0 in list(self._pad_held.items()):
            if idx == DICTATION_PAD:
                if now - t0 >= DICTATION_HOLD:
                    # Consume the hold once, even if voxtype later times out
                    # or REC stops this take before the finger lifts.
                    if self._pad_held.pop(idx, None) != t0 or self._dictation:
                        continue
                    self._dictation, self._dictation_unit = True, self
                    self._dictation_at = now
                    try:
                        print("dictation start", file=sys.stderr,
                              flush=True)
                        hypr.dictation("start")
                    except Exception as e:
                        self._dictation = False
                        print(f"dictation failed: {e}",
                              file=sys.stderr, flush=True)
                continue
            if idx <= 9 and now - t0 >= 0.6:
                if self._pad_held.pop(idx, None) != t0:
                    continue
                try:
                    print(f"pad {maschine.PAD_LABELS[idx]}: spawn browser",
                          file=sys.stderr, flush=True)
                    hypr.focus_workspace(idx + 1, mon.name)
                    hypr.spawn_browser()
                except Exception as e:
                    print(f"pad hold failed: {e}", file=sys.stderr, flush=True)

    def _my_take(self) -> bool:
        """There is one recorder. Leaving Control here must not stop a take
        that another controller started."""
        return self._dictation and self._dictation_unit in (None, self)

    @staticmethod
    def _recorder_status() -> str | None:
        """A missing or failed status query tells us nothing about the recorder."""
        try:
            result = subprocess.run(["voxtype", "status"], capture_output=True,
                                    text=True, timeout=2)
        except (OSError, subprocess.TimeoutExpired):
            return None
        return result.stdout.strip().lower() if result.returncode == 0 else None

    def _enter_when_transcribed(self) -> None:
        """Queue the Enter that follows 'stop dictating and submit':
        voxtype transcribes and types AFTER we send stop, so poll its
        status until the pipeline settles (~20s cap), give the paste a
        beat, then fire. One waiter at a time."""
        if self._dict_enter_pending:
            return
        self._dict_enter_pending = True

        take = self._dictation_at

        def work() -> None:
            try:
                deadline = time.monotonic() + 20.0
                while time.monotonic() < deadline:
                    if self._dictation_at != take or self._locked or self._mode != "control":
                        return
                    if not self._dictation and self._recorder_status() == "idle":
                        break
                    if self.stop.wait(0.25):
                        return
                else:
                    print("dictation: transcript never landed, "
                          "Enter skipped", file=sys.stderr, flush=True)
                    self._say("No transcript")
                    return
                if (self.stop.wait(0.3) or self._dictation_at != take
                        or self._dictation or self._locked or self._mode != "control"):
                    return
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
        take = self._dictation_at
        if (self._recorder_status() in ("idle", "transcribing")
                and self._dictation and self._dictation_at == take):
            self._dictation = False
            print("dictation: recorder stopped on its own",
                  file=sys.stderr, flush=True)

    def _enabled_modes(self) -> list[str]:
        """All modes, filtered by modes.toml — plug & play:
        a mode set false is as if it doesn't exist. Missing file/keys
        mean enabled; jam drops out by itself when numpy is missing.
        At least one mode always survives."""
        conf: dict = {}
        try:
            with open(MODES_PATH, "rb") as fh:
                conf = tomllib.load(fh).get("modes", {})
            if not isinstance(conf, dict):
                raise ValueError("[modes] must be a table")
        except FileNotFoundError:
            pass
        except (OSError, ValueError) as e:
            conf = {}
            print(f"modes.toml: {e}", file=sys.stderr, flush=True)
        out = []
        for name in MODE_ORDER:
            if name == "jam" and self._jam is None:
                continue
            if conf.get(name, True):
                out.append(name)
        return out or ["control"]

    def _step_modes(self) -> list[str]:
        return [m for m in self._modes if m != "control"]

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
        """STEP button: cycle every enabled mode but Control. SHIFT+STEP
        cycles backward — with three modes the long way round is
        two presses, and backing out of a wrong mode should be one."""
        modes = self._step_modes()
        if self._mode in modes:
            i = modes.index(self._mode)
        else:
            # Coming from Control: forward enters at the first mode,
            # backward at the last — symmetric ends of the same cycle
            i = -1 if direction > 0 else 0
        target = modes[(i + direction) % len(modes)] if modes else self._mode
        if target == self._mode:
            self._say("No other modes")
            return
        self._enter_mode(target)

    def _open_control(self) -> None:
        """CONTROL button: straight home from any mode."""
        if self._mode == "control":
            # While the splash runs, it already says where you are.
            if clock.now() >= self._splash_until:
                self._say("You're in Control")
        elif "control" not in self._modes:
            self._say("Control is off")
        else:
            self._enter_mode("control")

    def _enter_mode(self, mode: str) -> None:
        self._audio.end_party()         # nobody follows into the next mode
        self._mode = mode
        if self._mode == "jam" and self._jam is not None:
            # A finger lifted in another mode never reported here.
            self._jam.reset_input()
        self._splash_until = clock.now() + splash.DURATION
        self._screen_hash = [None, None]
        self._notice, self._poweroff_at = ("", 0.0), 0.0
        self._btn_held = self._assign = None
        # drop in-flight gestures so a half-finished hold/jog can't
        # misfire after the switch (dictation is control-mode only)
        self._pad_held.clear()
        self._group_held.clear()
        self._jog_dir = 0
        self._turned = deque()
        self._jog_down = self._jog_dirty = False
        if self._my_take():
            self._dictation = False
            self.dev.set_button_led("rec", 0)
            try:
                hypr.dictation("stop")
            except Exception:
                pass
        print(f"mode -> {self._mode}", file=sys.stderr, flush=True)
        # Never block the HID reader on audio processes or screen teardown.
        self._mode_changed.set()

    def _process_play(self):
        if self._play_requests:
            self._play_requests.popleft()
            try:
                hypr.send_media_play()
                # Allow the stream to cork before refreshing the LED.
                self._media_at = clock.now() - 1.0
            except Exception as e:
                print(f"play failed: {e}", file=sys.stderr, flush=True)

    def _drain_play(self):
        while self._play_requests:
            self._process_play()

    def _poll_player(self):
        p = mpris.pick_player()
        playing = p is not None and mpris.audible(p)
        self._has_player, self._player_playing = p is not None, playing
        if self.cfg["browser_agent_cpu"] > 0:
            self._browser_media = any(
                mpris.status(n) == "Playing" for n in mpris.players()
                if _mpris_browser(n, self.cfg["browser_classes"]))

    def _on_button(self, name: str, down: bool) -> None:
        self._wake.set()
        if down:
            self._boot_at = None
        if self._locked:
            if down:
                self._say_locked()
            return                      # only the dimmer works
        if down and self._mode == "control":
            self._look(LOOK_BUTTONS[name])
        if down and name != "main":
            self._poweroff_at = 0.0
        if name == "control":
            if down:
                self._open_control()
            return
        if name == "step":
            if down:
                self._switch_mode(-1 if self.dev.shift_held() else 1)
            return
        if self._mode == "games":
            # games owns every other button too — PLAY is start/reset
            # there, groups are the game picker, ENTER is confirm
            self._games.on_button(name, down)
            return
        if name == "play":
            if down:
                self._play_flash_at = clock.now() + 0.4
                self._audio._play_flash_at = self._play_flash_at
                # One toggle per down edge. Never wait for D-Bus or mpv
                # on the HID thread while pressure reports are arriving.
                self._play_requests.append(name)
                jobs.submit("transport", "play", self._drain_play)
            return
        if self._mode == "jam":
            self._jam.on_button(name, down)
            return
        if self._mode == "audio":
            self._audio.on_button(name, down)
            return
        if self._assign is not None and (
                name in ("main", "erase", "enter") or name.startswith("display")):
            if name == "main":      # a push twists the wheel, keep the letter
                self._jog_mute_until = clock.now() + (1.0 if down else 0.15)
            if down:
                self._assign_button(name)
            return
        if name.startswith("display"):
            # Launch on release, a hold assigns the button instead.
            held, now = self._btn_held, clock.now()
            self._btn_held = (name, now) if down else None
            if not down and held and held[0] == name \
                    and now - held[1] < assign.SHOW_SECS:
                self._display_button(name)
            return
        if name == "main":
            # jog click: close on release, but only if the wheel stayed
            # still — pressing it usually twists a notch, and a turn that
            # already refocused would make us close the wrong window.
            if down:
                self._jog_down = True
                self._jog_dirty = clock.now() - self._last_jog_at < 0.35
            else:
                if not self._jog_down:
                    return  # the press belonged to another mode or was cancelled
                dirty = self._jog_dirty
                self._jog_down = False
                self._jog_mute_until = clock.now() + 0.15
                if not dirty:
                    try:
                        if not self.state.clients:
                            # A stale or failed clients poll also looks empty.
                            if self.state.monitors and hypr.confirm_no_clients():
                                self._ask_poweroff(clock.now())
                            return
                        self._poweroff_at = 0.0
                        if self._pinned():
                            self._close_pinned()
                            return
                        # anchor BEFORE close: by the time close_active
                        # returns, activewindow may already be cleared
                        self._follow = self._after_active()
                        self._follow_at = clock.now() + 0.4
                        print("jog click: close window",
                              file=sys.stderr, flush=True)
                        hypr.close_active()
                    except Exception as e:
                        print(f"close failed: {e}", file=sys.stderr, flush=True)
            return
        if name.startswith("group_"):
            # Switch on release, a hold pins the monitor instead.
            if down:
                mon, pinned = self._group_monitor(name), self._pinned()
                if pinned and mon is not pinned:
                    self._refused_until = clock.now() + 3
                elif mon:
                    self._group_held[name] = clock.now()
            elif self._group_held.pop(name, None) is not None:
                self._focus_group(name)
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
                    self._dict_stopped_at = clock.now()
                else:
                    print("dictation start (rec)", file=sys.stderr,
                          flush=True)
                    hypr.dictation("start")
                    self._dictation, self._dictation_unit = True, self
                    self._dictation_at = clock.now()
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
            now = clock.now()
            if now - self._erase_last > 0.9:
                self._erase_count = 0
            self._erase_last = now
            self._erase_count += 1
            if self._erase_count < 3:
                self._say(f"Free VRAM {self._erase_count}/3", 0.9)
                return
            self._erase_count = 0
            self._erase_flash_at = now + 0.6
            print("erase x3: freeing VRAM", file=sys.stderr, flush=True)
            self._say("Freeing VRAM", 300)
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
        print(f"button {name}", file=sys.stderr, flush=True)

    def _group_monitor(self, name: str) -> hypr.Monitor | None:
        gi, mons = ord(name[-1].lower()) - ord("a"), self.state.monitors
        return mons[gi] if 0 <= gi < len(mons) else None

    def _focus_group(self, name: str) -> None:
        mon = self._group_monitor(name)
        if mon is None:
            return
        try:
            print(f"group {name[-1].upper()}: focus {mon.name}",
                  file=sys.stderr, flush=True)
            hypr.focus_monitor(mon.name)
            self._jog_step_at = 0.0
        except Exception as e:
            print(f"group action failed: {e}", file=sys.stderr, flush=True)

    def _ask_poweroff(self, now: float) -> None:
        """Closing the last window with one click too many must not switch
        the machine off. Ask, and ignore the tail of a double click."""
        if not self._asking_poweroff(now):
            self._poweroff_at = now
            self._wake.set()
        elif now - self._poweroff_at >= 0.4:
            self._poweroff_at = 0.0
            self._say("Shutting down", 10)
            print("jog click: no windows — power off",
                  file=sys.stderr, flush=True)
            hypr.shutdown()

    def _free_vram(self) -> None:
        """Graceful VRAM sweep, off the main loop: ollama stop every
        loaded model, then deepseek stop — each step fails soft."""
        failed = False

        def run(*cmd, timeout):
            nonlocal failed
            try:
                return subprocess.run(cmd, capture_output=True, text=True,
                                      timeout=timeout).stdout
            except FileNotFoundError:
                return ""               # not installed, nothing to free
            except (OSError, subprocess.SubprocessError) as e:
                failed = True
                print(f"erase: {e}", file=sys.stderr, flush=True)
                return ""

        out = run("ollama", "ps", timeout=15)
        models = [ln.split()[0] for ln in out.splitlines()[1:] if ln.strip()]
        print(f"erase: unloading {len(models)} ollama model(s)",
              file=sys.stderr, flush=True)
        for m in models:
            run("ollama", "stop", m, timeout=60)
        run("deepseek", "stop", timeout=180)
        self._say("VRAM sweep failed" if failed else "VRAM freed")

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
                    self._button_specs = _button_table(tomllib.load(fh))
            except (OSError, ValueError) as e:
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
            self._say("Hold 2s to assign")
            return
        self._btn_flash[name] = clock.now() + 0.4
        if "apps" in spec:
            if name in self._btn_starting:
                self._say("Still opening")
                return
            self._btn_starting.add(name)
            jobs.submit("apps", name, lambda: self._open_apps(name, spec["apps"]))
            return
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

    def _open_apps(self, name: str, specs: list) -> None:
        try:
            apps.Launcher(specs, self._port_up, self.stop).run()
        except Exception as e:
            print(f"button {name} failed: {e}", file=sys.stderr, flush=True)
            self._say("Can't open it all")
        finally:
            self._btn_starting.discard(name)

    def _watch_hold(self, now: float) -> None:
        """Held for two seconds, a display button takes over this workspace
        and a group button pins its monitor."""
        for name, t0 in list(self._group_held.items()):
            if now - t0 >= assign.HOLD_SECS and self._group_held.pop(name, None) is not None:
                mon = self._group_monitor(name)
                if mon:
                    self._toggle_pin(mon)
        if self._assign is not None and self._assign.expired(now):
            self._assign = None
            self._say("Nothing saved")
        held = self._btn_held
        if held and now - held[1] >= assign.HOLD_SECS:
            self._btn_held = None
            jobs.submit("apps", "capture", lambda: self._capture(held[0]), self)

    def _capture(self, name: str) -> None:
        specs = self._buttons()
        try:
            found, skipped = apps.Finder(specs, self.cfg).look(hypr.poll())
        except (OSError, ValueError) as e:
            print(f"capture failed: {e}", file=sys.stderr, flush=True)
            self._say("Can't read windows")
            return
        old = specs.get(name, {})
        if found:
            # A second go at the same button most likely keeps its name.
            label = old.get("label") if "apps" in old else None
            dialog = assign.Assign(name[-1], [(f.name, f.detail) for f in found], skipped,
                                   str(label or apps.suggest(found)).upper())
        elif skipped:
            self._say("Can't save these")
            return
        elif "apps" in old:
            dialog = assign.Assign(name[-1], [], before="before" in old)
        else:
            self._say("No apps to save")
            return
        dialog.specs = [f.spec for f in found]
        if self._mode == "control" and not self._locked:
            self._jog_dir = 0
            self._assign = dialog
            self._wake.set()

    def _assign_button(self, name: str) -> None:
        """A button while the dialog is open. Saving is a job, it writes a file."""
        dialog = self._assign
        answer = dialog.button_down(name)
        if answer is None:
            return
        self._assign = None
        self._jog_mute_until = clock.now() + 0.15
        if answer == "cancel":
            self._say("Nothing saved")
            return
        key, label = f"display{dialog.button}", dialog.name.strip()

        def save():
            try:
                apps.save(BUTTONS_PATH, lambda text: apps.remove(text, key)
                          if dialog.removing else
                          apps.assign(text, key, label, dialog.specs))
            except Exception as e:
                print(f"buttons.toml: {key}: {e}", file=sys.stderr, flush=True)
                self._say("Can't save, see log")
                return
            what = "cleared" if dialog.removing else "saved"
            print(f"buttons.toml: {key} {what}", file=sys.stderr, flush=True)
            self._say(f"Button {dialog.button} {what}")
        jobs.submit("apps", "save", save, self)

    def _serve_then_open(self, name, port, open_cmd, wait) -> None:
        try:
            deadline = clock.now() + wait
            while clock.now() < deadline and not self._port_up(port):
                self.stop.wait(0.4)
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
        self._boot_at = None
        self._poweroff_at = 0.0
        if self._locked and idx != 8:
            self._say_locked()
            return                      # only the dimmer works
        if idx in SCREEN_KNOBS and not self._locked and self.dev.shift_held():
            self._match_screens(idx, delta)
            return
        if self._mode == "control":
            self._look(LOOK_ENCODERS[idx])
        if idx == 8:
            # LEDs and LCDs together, in every mode. _frame() sends it.
            steps = self._knobs.value(8, delta, knobs.DIM, clock.now())
            b = max(0.0, min(1.0, round(self.dev.brightness + steps*0.02, 3)))
            if b != self.dev.brightness:
                self.dev.brightness = b
                print(f"brightness {b:.0%}", file=sys.stderr, flush=True)
                if self._screens_off and b > 0.0:
                    self._screen_hash = [None, None]  # still shows old things
                self._screens_off = b <= 0.0
                # The lock starts at 0% and ends only at 100%.
                if b <= 0.0 and not self._locked:
                    self._locked = True
                    # drop any in-flight press state so unlocking into a
                    # half-finished click/hold can't misfire
                    self._jog_down = self._jog_dirty = False
                    self._pad_held.clear()
                    self._group_held.clear()
                    self._btn_held = self._assign = None
                    if self._jam is not None:
                        self._jam.reset_input()
                    if self._my_take():
                        self._dictation = False
                        try:
                            hypr.dictation("stop")
                        except Exception:
                            pass
                elif b >= 1.0:
                    self._locked = False
                self._b_pending = True
                self._wake.set()
            if self._mode == "audio":
                # knob 8 also pops the EQ overlay — its DIM/LK column
                # shows the brightness bar while it does
                self._audio._eq_at = clock.now()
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
                step = self._knobs.choice(idx, delta, clock.now())
                if step:
                    self._games.on_encoder(idx, step)
            return
        if idx == 1:
            # system volume. Steps pile up here and the main loop flushes one
            # change per tick: spawning per HID report is a process storm
            self._vol_steps += self._knobs.value(
                1, delta, knobs.PERCENT, clock.now())
            return
        if idx in (2, 6, 7):
            step = self._knobs.choice(idx, delta, clock.now())
            if step:
                self._turned.append((idx, step))    # for the main loop
                self._wake.set()
            return
        if idx == 0:
            now = clock.now()
            if self._assign is not None:
                if now >= self._jog_mute_until:
                    self._assign.turn(delta)
                    self._wake.set()
                return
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
            self._wake.set()

    def _drain_knobs(self) -> None:
        """One action per knob, however far it turned since the last frame."""
        turned = {}
        while self._turned:
            idx, step = self._turned.popleft()
            turned[idx] = turned.get(idx, 0) + step
        for idx, steps in turned.items():
            if not steps:
                continue
            try:
                {2: self._seek_youtube, 6: self._move_window_mon,
                 7: self._move_window_ws}[idx](steps)
            except Exception as e:
                print(f"knob {idx} failed: {e}", file=sys.stderr, flush=True)
                self._say("Seek failed" if idx == 2 else "Can't move window")

    def _seek_youtube(self, steps: int) -> None:
        """YouTube's arrow keys jump 5 s each. They go to whatever window
        has the focus, so only send them when that is YouTube."""
        st = self.state
        win = next((c for c in st.clients if c.address == st.active_win), None)
        if win is None or "youtube" not in win.title.lower():
            print("seek: focused window is not YouTube",
                  file=sys.stderr, flush=True)
            self._say("Focus YouTube")
            return
        for _ in range(abs(steps)):
            hypr.send_key("Right" if steps > 0 else "Left")

    def _move_window_ws(self, direction: int) -> None:
        st = hypr.poll()
        win = self._target(st)
        if win is None:
            self._no_window(st)
            return
        if win.address != st.active_win:
            hypr.focus_window(win.address)      # it only moves the focused one
        slot = (win.workspace_id - 1) % 10 + 1
        new_slot = (slot - 1 + direction) % 10 + 1
        print(f"move win -> slot {new_slot}", file=sys.stderr, flush=True)
        hypr.move_window_slot(new_slot)
        self._jog_from(win.address)
        # With the monitors off this is the only place to see it land.
        self._say(f"Window in slot {new_slot}", 1.2)

    def _move_window_mon(self, direction: int) -> None:
        st = hypr.poll()
        if len(st.monitors) < 2:
            self._say("Only one monitor")
            return
        win = self._target(st)
        pinned, now = self._pinned(st), clock.now()
        if pinned and now < self._carried[1] and st.active_win == self._carried[0]:
            # Already on another monitor. Turning on moves the same window on,
            # not the next one off the pinned monitor.
            win = next((c for c in st.clients if c.address == st.active_win), win)
        cur = next(
            (m for m in st.monitors
             if win is not None and m.active_ws == win.workspace_id),
            None) or next((m for m in st.monitors if m.focused), None)
        if win is None or cur is None:
            self._no_window(st)
            return
        if win.address != st.active_win:
            hypr.focus_window(win.address)
        if pinned:
            self._carried = win.address, now + CARRY_SECS
        target = st.monitors[
            (st.monitors.index(cur) + direction) % len(st.monitors)]
        print(f"move win -> mon {target.group} ({target.name})",
              file=sys.stderr, flush=True)
        if target is not cur:       # a whole round ends where it began
            hypr.move_window_monitor(target.name)
        self._jog_from(win.address)
        self._say(f"Window on monitor {target.group}", 1.2)

    def _ordered_wins(self, st):
        """Every window in jog order: monitor by monitor, workspaces
        ascending, left to right.

        Computed from nothing but the current desktop. A remembered order put
        every window that knob 7 moved to an empty slot at the end of its
        monitor. Which workspace is shown must not matter either, or each
        step reshuffles the order. "Guest" workspaces (their own monitor is
        unplugged) come after those of the monitor showing them.
        """
        order = {m.block: i for i, m in enumerate(st.monitors)}
        host = {m.name: i for i, m in enumerate(st.monitors)}

        def key(c):
            ws = c.workspace_id
            block = (ws - 1) // 10
            own = block in order
            place = order[block] if own else host.get(st.ws_monitor.get(ws), 99)
            return place, not own, ws, c.spot or (c.x, c.y), c.address

        pinned = self._pinned(st)
        return sorted((c for c in st.clients if not pinned or self._on(c, pinned, st)),
                      key=key)

    @staticmethod
    def _on(c: hypr.Client, mon: hypr.Monitor, st: hypr.State) -> bool:
        """Whether the window's workspace is on this monitor. The scratchpad
        belongs to none."""
        return c.workspace_id > 0 and st.ws_monitor.get(c.workspace_id) == mon.name

    def _target(self, st: hypr.State) -> hypr.Client | None:
        """The window that the jog press and knobs 6 and 7 work on: the focused
        one. A pinned unit doesn't reach for one on another monitor, it takes
        what had the focus last on the workspace its own monitor shows."""
        win = next((c for c in st.clients if c.address == st.active_win), None)
        mon = self._pinned(st)
        if mon is None or win and (self._on(win, mon, st)
                                   or win.workspace_id <= 0 and mon.focused):
            return win
        return min((c for c in st.clients if c.workspace_id == mon.active_ws),
                   key=lambda c: c.recent, default=None)

    def _no_window(self, st: hypr.State) -> None:
        mon = self._pinned(st)
        self._say(f"No window on {mon.group}" if mon else "No window focused")

    def _close_pinned(self) -> None:
        """The jog press of a pinned unit."""
        st = hypr.poll()
        win = self._target(st)
        if win is None:
            self._no_window(st)
            return
        if win.address != st.active_win and st.ws_windows.get(win.workspace_id, 2) > 1:
            # The focus is on another monitor, so nothing shows which of these
            # windows would go. A close can't be undone: mark it first.
            hypr.focus_window(win.address)
            self._jog_from(win.address)
            self._say("Push to close it", 3)
            return
        self._follow = self._after(st, win.address)
        self._follow_at = clock.now() + 0.4
        print("jog click: close window on the pinned monitor", file=sys.stderr, flush=True)
        hypr.close_window(win.address)

    def _after_active(self) -> list[str]:
        st = hypr.poll()
        return self._after(st, st.active_win)

    def _after(self, st: hypr.State, address: str) -> list[str]:
        """Addresses after this window, all the way round. Taken before a
        close: its neighbor then slides into the very same place."""
        wins = [c.address for c in self._ordered_wins(st)]
        if address not in wins:
            return []
        at = wins.index(address)
        return wins[at + 1:] + wins[:at]

    def _jog_from(self, address: str) -> None:
        """The wheel goes on from this window, even if the pointer takes the
        focus away from it."""
        self._jog_win = address
        self._jog_step_at = clock.now()

    def _jog_cycle(self, step: int) -> None:
        """Walk windows in monitor-then-ws order; `step` may be >1 —
        accumulated wheel counts jump that many windows in one focus."""
        # fresh poll: self.state.active_win lags focus changes up to 0.5s,
        # so a first turn after a pad/group/mouse focus anchored stale.
        st = hypr.poll()
        now = clock.now()
        # The anchor is the window the last step or knob placed, as long as
        # focus still sits there, was stolen within ~0.8s, or moved to
        # *another window on the same ws* — the signature of follow_mouse
        # refocusing the window under the cursor when a ws flips. That steal
        # can come late: a slow turn would otherwise re-anchor on the
        # cursor's window every detent and ping-pong. It expires after 30s.
        # Knob 6 can have taken it off the monitor of a pinned unit.
        wins = self._ordered_wins(st)
        ws_of = {c.address: c.workspace_id for c in st.clients}
        jog_ws = next((c.workspace_id for c in wins if c.address == self._jog_win), None)
        anchored = (
            jog_ws is not None
            and now - self._jog_step_at < 30.0
            and (st.active_win == self._jog_win
                 or now - self._jog_step_at < 0.8
                 or ws_of.get(st.active_win) == jog_ws))
        if not step:
            return
        if not wins:
            if self._pinned(st):
                self._no_window(st)
            return
        target = self._target(st)
        anchor = self._jog_win if anchored else target.address if target else ""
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
        self._jog_from(nxt.address)

    def _jog_after_close(self) -> None:
        """Focus the window right after the just-closed one in jog order."""
        st = hypr.poll()   # fresh: self.state lags the just-closed window
        follow, self._follow = self._follow, []
        wins = self._ordered_wins(st)
        if not wins:
            return
        left = {c.address: c for c in wins}
        nxt = next((left[a] for a in follow if a in left), wins[0])
        print(f"jog: focus {nxt.klass or nxt.title} on ws {nxt.workspace_id}",
              file=sys.stderr, flush=True)
        hypr.focus_window(nxt.address)
        self._jog_from(nxt.address)

    # -- state poll ------------------------------------------------------------

    def poll(self) -> None:
        self.state = hypr.poll()
        roots = {p for pids in self.state.ws_pids.values() for p in pids}
        terminals = {c.pid for c in self.state.clients
                     if c.klass in self.cfg["terminal_classes"]
                     or c.klass.rsplit(".", 1)[-1] in self.cfg["terminal_classes"]}
        cpu = self.meter.tick(roots, io_comms=self.cfg["agent_comms"],
                              term_pids=terminals)
        self._poll_agents(cpu, time.time(), time.monotonic())
        self.sys_sample = self.sys.sample()
        now = clock.now()
        if now - self._titles_at > 2.0:
            self._titles_at = now
            jobs.submit("titles", "session names", self._read_titles)

    def _read_titles(self) -> None:
        agents = set().union(*self._identities.values())
        self._titles = {pid: sessions.title(pid, name, OPENCODE_DB, DEVIN_DIR)
                        for pid, name in agents
                        if name in self.cfg["agent_comms"]}

    def _introduce(self, ws: int, t: float):
        """The session names of a workspace, right after switching to it."""
        items = [(name, self._titles[pid])
                 for pid, name in sorted(self._identities.get(ws, ()))
                 if self._titles.get(pid)]
        items = list(dict.fromkeys(items))      # OpenCode runs as two processes
        key, start, seen = self._intro
        # A new name starts over, and so does coming back from another mode.
        if key != (ws, items) or t - seen > 1.0:
            key, start = (ws, items), t
        self._intro = key, start, t
        return sessions.intro(items, t - start)

    def _poll_agents(self, cpu, now, mono):
        cfg, meter = self.cfg, self.meter
        shown = clock.now()  # `now` is wall time, for comparing file dates
        names = cfg["agent_comms"] | set(cfg["browser_agent_hosts"].values())
        # Keep process identity until *after* deciding who is busy. A busy
        # editor, another terminal or a web tab cannot speak for a CLI.
        # What runs right under a browser is a helper of its extension. One
        # browser owns windows everywhere, so it would show up on all of them.
        browsers = {c.pid for c in self.state.clients
                    if _is_browser_klass(c.klass, cfg["browser_classes"])}
        local = {(root, pid, name) for pid, (root, name) in meter.agents.items()
                 if root not in browsers}
        web = {}
        for c in self.state.clients:
            if c.workspace_id <= 0:
                continue
            if c.klass in cfg["agent_classes"]:
                if not any(root == c.pid and name == c.klass for root, _, name in local):
                    local.add((c.pid, c.pid, c.klass))
                continue
            name = _webapp_agent(c.klass, cfg["browser_agent_hosts"])
            if not name and _is_browser_klass(c.klass, cfg["browser_classes"]):
                name = _title_agent(c.title, names, cfg["browser_classes"])
            if name:
                web.setdefault(c.workspace_id, set()).add((c.pid, name))

        known = self._codex.poll({pid for _, pid, name in local if name == "codex"}, now)
        known |= self._claude.poll({pid for _, pid, name in local if name == "claude"})
        # Wrappers and short-lived forks share the name of the agent they
        # belong to. Judging them by its terminal would keep an idle one busy.
        told = {(root, name) for root, pid, name in local if pid in known}
        local = {(root, pid, name) for root, pid, name in local
                 if pid in known or (root, name) not in told}
        histories = {}
        by_root = {}
        for root, pid, name in local:
            key = (root, pid, name)
            hist = histories[key] = self._activity.get(key, activity.History())
            unique = sum(n == name for _, _, n in local) == 1
            if pid in known:
                busy, since = known[pid]
                if busy:           # Claude or Codex
                    rate = meter.pty_rate.get(root)
                    typing = meter.pty_w_rate.get(root, 0) > cfg["agent_pty_input_bps"]
                    if hist.waits(mono, rate is not None and rate < activity.SILENT_BPS,
                                  not typing and (rate or 0) > cfg["agent_pty_bps"]):
                        busy, since = False, None
                else:
                    histories[key] = activity.History()
            else:
                busy, since = self._local_state(root, pid, name, hist, cpu, unique, now, mono)
            if since is not None:
                # From wall time to the clock the timer runs on.
                since = shown - max(0.0, now - since)
            by_root.setdefault(root, []).append((pid, name, busy, since))

        agents, active, identities = {}, {}, {}
        spans, work, by_name = {}, {}, {}
        for ws, roots in self.state.ws_pids.items():
            present = set()
            working = False
            mine = {}

            def clock_in(key, busy, since=None):
                span = activity.track(self._spans.get(key), busy, shown, since)
                if span:
                    spans[key] = span
                    mine.setdefault(key[-1], []).append(span)

            for root in roots:
                for pid, name, busy, since in by_root.get(root, ()):
                    present.add((pid, name))
                    working |= busy
                    clock_in((root, pid, name), busy, since)
            for pid, name in web.get(ws, ()):
                present.add((pid, name))
                key = ("web", ws, pid, name)
                hist = histories[key] = self._activity.get(key, activity.History())
                signal = (0 < cfg["browser_agent_cpu"] < cpu.get(pid, 0)
                          and not self._browser_media)
                busy = hist.observe(mono, signal, polls=4, hold=0)
                working |= busy
                clock_in(key, busy)
            if not present:
                continue
            identities[ws] = present
            if mine:
                by_name[ws] = {n: activity.longest(s) for n, s in mine.items()}
                work[ws] = activity.longest(by_name[ws].values())
            agents[ws] = {name for _, name in present}
            if working:
                active[ws] = "active"
            same = self._identities.get(ws) == present
            if not same or working:
                self._relief_until.pop(ws, None)
            elif self.ws_state.get(ws) == "active":
                self._relief_until[ws] = shown + RELIEF_SECS
            if not same or working != (self.ws_state.get(ws) == "active"):
                state = "active" if working else "idle"
                print(f"ws {ws} {','.join(sorted(agents[ws]))}: {state}",
                      file=sys.stderr, flush=True)

        self._activity = histories
        self._identities = identities
        self.ws_agents, self.ws_state = agents, active
        self._spans, self.ws_work, self.ws_spans = spans, work, by_name
        self._relief_until = {ws: end for ws, end in self._relief_until.items()
                              if ws in agents and end > shown}

    def _local_state(self, root, pid, name, hist, cpu, unique, now, mono):
        """(busy, since). `since` is None where the agent doesn't record it."""
        cfg, meter = self.cfg, self.meter
        typing = meter.pty_w_rate.get(root, 0) > cfg["agent_pty_input_bps"]
        spinner = not typing and meter.pty_rate.get(root, 0) > cfg["agent_pty_bps"]
        if name == "devin":
            level, since = self._devin_live({pid})
            if level is None:       # the last turn is over, whatever moves
                hist.until = 0.0
                return False, since
            if level == 1 and not spinner:
                return True, since
            busy = hist.observe(mono, level == 2 or spinner, polls=1, hold=DB_HOLD_SECS)
            return busy, since if busy else None
        if name == "opencode":
            # In a sandbox its database is a private one, out of reach here.
            if activity.one_shot(pid):
                return True, activity.born(pid)
            live = self._opencode_live({pid})
            if live is not None:
                return live
            signal = spinner or self._agent_fresh(name, pid, now, unique=False)
            return hist.observe(mono, signal, polls=2, hold=DB_HOLD_SECS), None

        # A window-class match without a named process owns its surface tree.
        load = meter.agent_cpu.get(pid, 0) if pid in meter.agents else cpu.get(root, 0)
        io = 0 if typing else min(meter.agent_io.get(pid, 0), cfg["agent_io_clip"])
        hist.io = 0.5*hist.io + 0.5*io
        signal = (spinner or load > cfg["agent_busy_cpu"]
                  or hist.io > cfg["agent_io_bps"]
                  or self._agent_fresh(name, pid, now, unique))
        return hist.observe(mono, signal), None

    def _agent_fresh(self, comm: str, pid: int, now: float, unique: bool) -> bool:
        """Was this agent's log/state file touched recently?"""
        pats = self.cfg["agent_log_dirs"].get(comm)
        if not pats:
            return False
        if isinstance(pats, str):
            pats = [pats]
        for pat in pats:
            if not unique and "{pid}" not in pat:
                continue
            pat = os.path.expanduser(pat)
            for f in glob.glob(pat.replace("{pid}", str(pid))):
                try:
                    if now - os.path.getmtime(f) < self.cfg["agent_log_secs"]:
                        return True
                except OSError:
                    continue
        return False

    def _opencode_live(self, pids: set[int]) -> tuple | None:
        """(busy, since) from directory-scoped lifecycle timestamps, which
        beat shared log writes."""
        cwds = set()
        for pid in pids:
            try:
                cwds.add(os.readlink(f"/proc/{pid}/cwd"))
            except OSError:
                continue
        if not cwds:
            return None
        try:
            db = sqlite3.connect(f"file:{OPENCODE_DB}?mode=ro", uri=True, timeout=0.02)
            try:
                cutoff = (time.time() - activity.STALE_SECS)*1000
                columns = {row[1] for row in db.execute("PRAGMA table_info(session_v2)")}
                if {"time_busy", "time_idle", "time_updated"} <= columns:
                    filters = ["directory = ?"]
                    if "time_archived" in columns:
                        filters.append("time_archived IS NULL")
                    suspended_col = "time_suspended" if "time_suspended" in columns else "NULL"
                    id_col = "id" if "id" in columns else "NULL"
                    query = (f"SELECT time_busy, time_idle, time_updated, {suspended_col}, {id_col}"
                             " FROM session_v2 WHERE " + " AND ".join(filters))
                    ended = []
                    births = None
                    for cwd in cwds:
                        for busy, idle, updated, suspended, sid in db.execute(query, (cwd,)):
                            if busy is not None or idle is not None:
                                ended.append((False, idle and idle/1000))
                            if not busy or busy <= (idle or 0) or max(busy, updated or 0) < cutoff:
                                continue
                            if births is None:
                                births = [activity.born(p) for p in
                                          self.meter.named.get("opencode", ())]
                            if activity.outlived(max(busy, updated or 0)/1000, births):
                                continue
                            if not self._opencode_open(db, busy, updated, suspended, sid):
                                continue
                            asked = self._opencode_asked(db, sid)
                            if asked is None:
                                return True, busy/1000
                            ended.append((False, asked/1000))
                    return activity.merge(ended)
                # Older databases: only unfinished work from the latest
                # assistant message counts. Abandoned tool rows expire.
                for cwd in cwds:
                    for (sid,) in db.execute(
                            "SELECT id FROM session_v2 WHERE directory=?", (cwd,)):
                        row = db.execute(
                            "SELECT id, type, json_extract(data,'$.time.completed'),"
                            " json_extract(data,'$.finish') FROM session_message"
                            " WHERE session_id=? AND time_created>?"
                            " ORDER BY time_created DESC LIMIT 1", (sid, cutoff)
                        ).fetchone()
                        if not row or row[1] != "assistant":
                            continue
                        if row[2] is None or row[3] == "tool-calls":
                            return True, None
                        if db.execute(
                                "SELECT 1 FROM session_part WHERE session_id=? AND message_id=?"
                                " AND json_extract(data,'$.state.status')"
                                " IN ('streaming','running','pending') LIMIT 1",
                                (sid, row[0])).fetchone():
                            return True, None
            finally:
                db.close()
        except sqlite3.Error:
            pass
        return None

    @staticmethod
    def _opencode_open(db, busy, updated, suspended, sid) -> bool:
        """Is the turn that began at `busy` still going?"""
        if suspended is None or busy > suspended:
            return True
        # Headless startup can stamp busy and suspended together.
        if busy == suspended and (updated or 0) > suspended:
            return True
        # The mark is set with the start of every turn (0 or 1 ms apart) and
        # cleared at its end, so it says nothing by itself. The turn is open
        # until an idle message closes it, also while the model thinks and the
        # prompt is still the newest one. A mark set later is a real pause,
        # which only a new reply undoes.
        if sid is None:
            return False
        try:
            row = db.execute(
                "SELECT type, time_created FROM session_message"
                " WHERE session_id=? ORDER BY seq DESC LIMIT 1", (sid,)).fetchone()
        except sqlite3.OperationalError:
            return False            # older schemas lack the message sequence
        return bool(row) and (
            row[0] in ("user", "assistant") and suspended - busy <= 5
            or row[0] == "assistant" and row[1] > suspended)

    @staticmethod
    def _opencode_asked(db, sid):
        """When the agent asked the user something and has nothing else to do.
        The turn stays open until the answer, but nobody is working."""
        try:
            rows = db.execute(
                "SELECT json_extract(data,'$.name'), time_created FROM session_part"
                " WHERE session_id=? AND message_id=(SELECT id FROM session_message"
                "  WHERE session_id=? ORDER BY seq DESC LIMIT 1) AND type='tool'"
                " AND json_extract(data,'$.state.status')"
                " NOT IN ('completed','error')", (sid, sid)).fetchall()
        except sqlite3.Error:
            return None
        if rows and all(name == "question" for name, _ in rows):
            return max(at for _, at in rows)
        return None

    def _devin_live(self, pids: set[int]) -> tuple:
        """(level, since). None = the last turn is over, 0 = no sign of work,
        1 = recent streamed activity, 2 = structurally mid-turn. `since` is
        the prompt, or the end of the last turn. Signals, all from
        sessions.db:

        - the newest message_nodes row is an assistant's without tool calls:
          the turn is over. last_activity_at still moves hours later, and an
          interrupted tool may never get its final status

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
            return 0, None
        level, since = 0, None
        try:
            db = sqlite3.connect(
                f"file:{DEVIN_DIR}/sessions.db?mode=ro", uri=True, timeout=0.02)
            try:
                ended = {}
                for s in sessions:
                    # newest committed node being 'user' = a prompt is
                    # owed a response (assistant nodes commit per step)
                    row = db.execute(
                            "SELECT json_extract(chat_message,'$.role'),"
                            "       created_at,"
                            "       json_array_length(chat_message,'$.tool_calls')"
                            " FROM message_nodes WHERE session_id=?"
                            " ORDER BY row_id DESC"      # indexed, created_at isn't
                            " LIMIT 1", (s,)).fetchone()
                    asked = self._devin_prompt(db, s)
                    if (row and row[0] == 'assistant' and row[2] == 0
                            and (asked or 0) <= row[1]):
                        ended[s] = row[1]
                        continue
                    if asked and (since is None or asked < since):
                        since = asked
                    if (row and row[0] == 'user'
                            and row[1] > time.time() - 900):
                        return 2, asked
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
                        return 2, asked
                sessions = [s for s in sessions if s not in ended]
                if not sessions:
                    return None, max(ended.values())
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
        return level, since

    @staticmethod
    def _devin_prompt(db, session):
        """When the user last asked for something, None if unknown."""
        try:
            return db.execute(
                "SELECT max(timestamp) FROM prompt_history"
                " WHERE session_id=? AND NOT is_shell", (session,)).fetchone()[0]
        except sqlite3.Error:
            return None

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
        if clock.now() < self._erase_flash_at:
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
                           if int(clock.now() * 2) % 2 else (0, 0, 0))
                elif clock.now() < self._dict_flash_until:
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
        shown, pinned = self.focused_monitor(), self._pinned()
        for gi, mon in enumerate(self.state.monitors[:8]):
            if pinned and mon is not pinned:
                self.dev.set_group_rgb(gi, 0, 0, 0)     # off, see _on_button
                continue
            best = "empty"
            for slot in range(1, 11):
                ws_id = mon.block * 10 + slot
                cls = self.ws_class(ws_id)
                if PRIORITY.index(cls) < PRIORITY.index(best):
                    best = cls
            rgb = COLORS[best]
            rgb = boost(rgb) if mon is shown else dim(rgb, 0.25)
            self.dev.set_group_rgb(gi, *rgb)
        for gi in range(len(self.state.monitors), 8):
            self.dev.set_group_rgb(gi, 0, 0, 0)

    def _play_led(self, now):
        # PLAY shares report 0x81 with the kit LEDs. Streaming it on
        # every Jam tick alongside the pad fades can stall MK2 input
        # for five seconds. Only send state changes while drumming.
        if now < self._play_flash_at:
            led = 127
        elif self._player_playing and self._mode == "jam":
            led = PLAY_LED_LIVE
        elif self._player_playing:
            led = int(PLAY_LED_LIVE *
                      (0.4 + 0.6 * (0.5 + 0.5 * math.sin(now * 3.0))))
        elif self._has_player:
            led = PLAY_LED_IDLE
        else:
            led = 0
        self.dev.set_button_led("play", led)

    def update_buttons(self) -> None:
        """Display-button LEDs: flash on press, dim while a bound
        server's port is up, blink while a serve is starting."""
        # The mode keys stay lit white in every mode
        if self._mode != self._led_mode:
            # Each mode only paints its own buttons. Without this, PAD MODE
            # stayed lit in every other mode after leaving Jam in FixVel.
            self._led_mode = self._mode
            for name in (*maschine.BUTTON_LED_INDEX, *maschine.MISC_LED_INDEX):
                self.dev.set_button_led(name, 0)
        self.dev.set_button_led("control", MODE_LED)
        self.dev.set_button_led("step", MODE_LED)
        if self._mode == "audio":
            self._audio.update_buttons()
            return
        if self._mode in ("control", "jam"):
            self._play_led(clock.now())
        if self._mode == "jam":
            self._jam.update_buttons()
            return
        if self._mode == "games":
            self._games.update_buttons()
            return
        now = clock.now()
        if now - self._ports_at > 0.75:        # port probes, ~1Hz
            self._ports_at = now
            self._port_state = {
                p: self._port_up(p)
                for p in {s["port"] for s in self._button_specs.values()
                          if isinstance(s, dict) and "port" in s}}
        for i in range(1, 9):
            name = f"display{i}"
            spec = self._button_specs.get(name) or {}
            if self._assign is not None:
                mine = name[-1] == self._assign.button and int(now * 3) % 2
                self.dev.set_button_led(
                    name, 100 if mine else 35 if self._assign.lit(name) else 0)
            elif now < self._btn_flash.get(name, 0.0) \
                    or self._btn_held and self._btn_held[0] == name:
                self.dev.set_button_led(name, 60)
            elif name in self._btn_starting:
                self.dev.set_button_led(
                    name, 45 if int(now * 2) % 2 else 0)
            elif spec.get("port") is not None:
                self.dev.set_button_led(
                    name, 18 if self._port_state.get(spec["port"]) else 0)
            else:
                self.dev.set_button_led(name, 0)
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
        dashboard.draw(c, self.font_s, self.sys_sample, time.monotonic())

    # -- right screen: robot / workspace info -----------------------------------

    def draw_robot(self, c: lcd.Canvas, mode: str, t: float,
                   relief_t: float = 0.0, agent: str = "") -> str:
        """Choose an idle gesture or play the workspace's current action."""
        looking = mode == "idle" and t < self._look_until
        if mode == "idle" and not looking and t >= self._anim_next:
            self._anim = random.choice([a for a in ROBOT_ANIMS if a != self._anim])
            self._anim_at = t
            self._anim_until = t + random.uniform(*ROBOT_ANIMS[self._anim])
            self._anim_next = self._anim_until + random.uniform(7, 14)
        if t >= self._pupil_until:
            self._pupil_x = random.choice([x for x in (0, 3, 6) if x != self._pupil_x])
            self._pupil_until = t + random.uniform(0.8, 3.5)
        gesture, phase = "", 0.0
        gaze, gaze_y = self._pupil_x - 3, 0
        if mode == "relief":
            phase = max(0, min(1, relief_t / RELIEF_SECS))
        elif looking:
            gesture = "look"
            gaze, gaze_y = self._look_dir
        elif mode == "idle" and t < self._anim_until:
            gesture = self._anim
            phase = (t - self._anim_at) / (self._anim_until - self._anim_at)
        robot.draw(c, mode, t, gesture, phase, gaze, gaze_y=gaze_y, agent=agent)
        return gesture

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
        if len(agents) > 1:
            self._draw_shared(c, ws, agents, t)
        elif agents:
            mode = self.ws_state.get(ws, "idle")
            remain = self._relief_until.get(ws, 0.0) - t
            if mode == "idle" and remain > 0:
                mode = "relief"
            agent, says = self._introduce(ws, t) or (agents[0], ())
            gesture = self.draw_robot(c, mode, t, RELIEF_SECS - max(0, remain), agent)
            span = self.ws_work.get(ws) if mode != "idle" else None
            robot.caption(c, self._agent_name(agent), mode, gesture, t, self.font, f, agent,
                          span.elapsed(t) if span else None, says)
        else:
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
                console.draw(c, "idle", t)
                # Wall time on purpose: clock.now() ignores NTP corrections.
                console.clock_panel(c, f, ws, time.time())
                return
            # Keep all seven rows for a busy workspace. Use spare space
            # for a title and larger type when there are fewer windows.
            top = 0
            if len(labels) <= 5:
                ui.header(c, f, f"WS {ws}", f"{len(labels)} WINDOW" + ("S" if len(labels) != 1 else ""))
                top = 14
            n = min(len(labels), (64-top)//(f.height+1))
            font = self.font if n <= 2 else f
            for i, lab in enumerate(labels[:n]):
                if i == n-1 and len(labels) > n:
                    lab = f"+{len(labels)-n+1} more"
                cy = top + (2*i+1)*(64-top)//(2*n)
                c.frame_rect(3, cy-3, 10, 7)
                c.fill_rect(3, cy-2, 10, 1)
                ui.label(c, 18, cy-font.height//2, 236, lab, font)

    def _draw_shared(self, c: lcd.Canvas, ws: int, agents: list[str], t: float) -> None:
        """Several agents: a row for each, and the robot of one that works."""
        spans = self.ws_spans.get(ws, {})
        modes = {}
        for a in agents:
            span = spans.get(a)
            modes[a] = ("idle" if span is None else "active" if span.end is None
                        else "relief" if t - span.end < RELIEF_SECS else "idle")
        # One that just finished celebrates first. Idle ones wait for the rest.
        cast = next(group for mode in ("relief", "active", "idle")
                    if (group := [a for a in agents if modes[a] == mode]))
        titles = {a: ", ".join(filter(None, dict.fromkeys(
            self._titles.get(pid, "") for pid, name
            in sorted(self._identities.get(ws, ())) if name == a))) for a in agents}
        # A turn lasts until the whole session name was shown. The others stay
        # on their first line: only the one that speaks may move.
        turns = [(a, line) for a in cast for line in range(
            len(robot.title_lines(titles[a], len(agents), self.font_s)) or 1)]
        agent, line = turns[int(t // robot.LINE_SECS) % len(turns)]
        done = t - spans[agent].end if modes[agent] == "relief" else 0.0
        self.draw_robot(c, modes[agent], t, done, agent)
        rows = []
        for a in agents:
            status = {"active": lambda: activity.stopwatch(spans[a].elapsed(t)),
                      "relief": lambda: "READY", "idle": lambda: "IDLE"}[modes[a]]()
            rows.append(robot.Row(self._agent_name(a), status, modes[a] != "idle",
                                  a == agent, titles[a], line if a == agent else 0))
        robot.roster(c, rows, self.font_s)

    def draw_info(self, c: lcd.Canvas, half: int) -> None:
        buttons = [self._button_caption(f"display{half*4+i+1}") for i in range(4)]
        ui.rails(c, self.font_s, buttons, KNOB_INFO[half*4:half*4+4])
        if half == 0:
            self._info_pads(c, 12)
        else:
            self._info_ctrls(c, 12)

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
        c.fill_rect(126, y0+3, 1, 32)
        for y, a, b in (
            (y0 + 1, "Tap  WS", "PLAY  Music"),
            (y0 + 10, "2x   Term", "16    Dictate"),
            (y0 + 19, "Hold Web", "16x2  Enter"),
            (y0 + 28, "STEP Mode", "1-8 2s Assign"),
        ):
            c.text(38, y, a, f)
            c.text(134, y, b, f)

    def _info_ctrls(self, c: lcd.Canvas, y0: int) -> None:
        """Icon rows for the non-pad controls (right info screen)."""
        f = self.font_s
        for i, (icon, a, b) in enumerate((
            ("grp", "A-H  Mon/Pin", "REC  Dictate"),
            ("jog", "Jog  Cycle", "Push Close"),
            ("full", "ENTER Full", "ERASE x3 VRAM"),
            ("lock", "0%   Lock", "100% Unlock"),
        )):
            y = y0 + 1 + i * 9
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
        elif kind == "full":
            c.frame_rect(x, y, 8, 8)
            for d in (2, 3):       # gaps leave four corner brackets
                c.fill_rect(x, y + d + 1, 8, 1, False)
                c.fill_rect(x + d + 1, y, 1, 8, False)

    def _draw_splash(self, left: lcd.Canvas, right: lcd.Canvas,
                     t: float) -> None:
        elapsed = splash.DURATION - (self._splash_until - t)
        frame = max(0, min(splash.COUNT - 1, int(elapsed * splash.FPS)))
        left.buf[:], right.buf[:] = self._splashes[self._mode][frame]

    def update_screens(self, force: bool = False) -> None:
        if not self.use_screens or self._screens_off:
            return
        t = clock.now()
        now = time.monotonic()
        if all(now - self._disp_at[d] < 0.033 for d in (0, 1)):
            return  # neither panel is due, a pad hit only needed its LED
        left = lcd.Canvas()
        right = lcd.Canvas()
        if t < self._splash_until:
            # splash beats peek: SHIFT+STEP switches modes backward,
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
            if t < self._matched_until:
                self._draw_notice(right, t)
        elif self._mode == "audio":
            self._audio.draw_left(left, t)
            self._audio.draw_right(right, t)
            self._draw_notice(right, t)
        elif self._mode == "jam" and self._jam is not None:
            self._jam.draw_left(left, t)
            self._jam.draw_right(right, t)
            self._draw_notice(right, t)
        elif self._mode == "games":
            self._games.draw_left(left, t)
            self._games.draw_right(right, t)
            self._draw_notice(right, t)
        elif self._assign is not None:
            dialog = self._assign       # the reader thread can close it
            dialog.draw_left(left, self.font_s, t)
            dialog.draw_right(right, self.font_s, self.font, t)
        else:
            self.draw_stats(left)
            held = self._btn_held
            group = next(reversed(list(self._group_held.items())), None)
            mon = group and self._group_monitor(group[0])
            if held and t - held[1] >= assign.SHOW_SECS:
                assign.draw_hold(right, self.font_s, self.font,
                                 f"ASSIGN BUTTON {held[0][-1]}", t - held[1])
            elif mon and t - group[1] >= assign.SHOW_SECS:
                assign.draw_hold(right, self.font_s, self.font,
                                 f"{'UNPIN' if self._pin == mon.name else 'PIN TO'} "
                                 f"MONITOR {mon.group}", t - group[1])
            else:
                self.draw_right(right, t)
                self._draw_notice(right, t)
        # hidraw acknowledges writes, not the pixels on the panel. Repeat
        # a settled frame once in case the last strip of a burst was lost.
        # Stagger the two safety repaints and never add traffic to animation.
        now = time.monotonic()
        repainted = False
        for disp, canv in ((0, left), (1, right)):
            h = hash(bytes(canv.buf))
            changed = h != self._screen_hash[disp]
            age = now - self._disp_at[disp]
            if age < 0.033:  # eight reports per screen, keep the firmware responsive
                continue
            if not changed and not force:
                if repainted or not self._lcd_repaint_pending[disp] or age < LCD_SETTLE_S:
                    continue
                repainted = True
            self._disp_at[disp] = now
            # Everything after a gap or a failure, and for the safety repaint.
            whole = not changed or self._screen_hash[disp] is None
            sent = self.dev.send_display(disp, canv.buf, whole)
            # Even the previous hash is unsafe after a partial upload.
            self._screen_hash[disp] = h if sent else None
            self._lcd_repaint_pending[disp] = changed and sent

    # -- run --------------------------------------------------------------------

    def _recover_output(self):
        # A stalled unit can lose even fully acknowledged reports.
        # Replay only the current state, including unchanged panels.
        gaps = self.dev.input_gaps
        if gaps != self._input_gaps:
            self._input_gaps = gaps
            self._screen_hash = [None, None]
            self.dev.mark_leds_dirty()

    def _power_frame(self, frame):
        left, right, pads = frame
        if self.use_screens:
            self.dev.send_display(0, left)
            self.dev.send_display(1, right)
        for i, rgb in enumerate(pads):
            self.dev.set_pad_rgb(i, *rgb)
        self.dev.flush_leds()

    def _match_screens(self, idx: int, delta: int) -> None:
        """SHIFT and knob 7 or 8: the look of this unit's LCDs. Two units
        with the same settings can look different, only eyes can tell."""
        what, name, levels, _ = SCREEN_KNOBS[idx]
        steps = self._knobs.value(idx, delta, knobs.DIM, clock.now(), "match")
        old = getattr(self.dev, what)
        level = max(levels[0], min(levels[-1], old + steps))
        if level != old:
            setattr(self.dev, what, level)
            self._b_pending = True
        self._matched_until = clock.now() + 1.8
        self._say(f"{name} {level}")

    def _light_screens(self) -> None:
        if self.use_screens:
            self.dev.set_display_backlight(not self._screens_off and not self.sleeping)

    def _begin_boot(self):
        self._screen_hash = [None, None]
        self._splash_until = 0.0
        self.dev.blackout()
        self._boot_index = -1
        self._boot_at = None
        if not self._screens_off and not self.sleeping:
            self._boot_at = time.monotonic()
            self._boot_frame()
        # Upload the first frame before lighting up a reconnected display.
        self._light_screens()

    def _boot_frame(self):
        """Keep normal polling and input running throughout the greeting."""
        start = self._boot_at
        if start is None:
            return False
        index = int((time.monotonic() - start) * power.FPS)
        if index >= len(self._arrival) or self._screens_off or self.sleeping:
            self._boot_at = None
            return False
        if index != self._boot_index:
            self._power_frame(self._arrival[index])
            self._boot_index = index
        return True

    def _goodbye(self):
        if self.dev.dead or self._screens_off or self.sleeping:
            return
        self.dev.blackout()
        start = time.monotonic()
        for i, frame in enumerate(self._farewell, 1):
            if self.dev.dead:
                break
            self._power_frame(frame)
            time.sleep(max(0, start + i / power.FPS - time.monotonic()))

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
                self._slept_at = time.monotonic(), self._suspended()
                self.sleeping = True
                self._boot_at = None
                self.dev.blackout()
                if self.use_screens:
                    self.dev.set_display_backlight(False)
            elif "false" in sig:
                self._resume()
            else:
                time.sleep(1.0)

    @staticmethod
    def _suspended() -> float:
        """Seconds this boot has spent suspended."""
        return time.clock_gettime(time.CLOCK_BOOTTIME) - time.monotonic()

    def _overslept(self) -> bool:
        """The resume signal comes once and can fall between two waits.
        Without this check the unit would stay dark until a restart."""
        awake, suspended = self._slept_at
        up = time.monotonic() - awake
        return up > 60 or up > 3 and self._suspended() - suspended > 1

    def _resume(self) -> None:
        if not self.sleeping:
            return
        if self.use_screens and not self._screens_off:
            self.dev.set_display_backlight(True)
        self.dev.mark_leds_dirty()
        self._screen_hash = [None, None]
        self.sleeping = False

    def _device_lost(self) -> None:
        """An unplug loses release edges. Never replay a hold after reconnect."""
        self._pad_held.clear()
        self._group_held.clear()
        self._last_pad_tap.clear()
        self._btn_held = self._assign = None
        if self._jam is not None:
            self._jam.reset_input()
        self._jog_down = self._jog_dirty = False
        self._jog_dir = self._erase_count = 0
        self._turned = deque()
        self._look_until = 0.0
        self._dictation_at = 0.0  # cancel any pending post-transcript Enter
        if self._my_take():
            self._dictation = False
            try:
                hypr.dictation("stop")
            except Exception as e:
                print(f"dictation stop after unplug failed: {e}", file=sys.stderr)

    def run(self) -> None:
        reader = threading.Thread(
            target=maschine.reader_loop, args=(self.dev, self.stop), daemon=True
        )
        self._begin_boot()
        reader.start()
        threading.Thread(target=self._sleep_watch, daemon=True).start()
        threading.Thread(target=hypr.watch, args=(self.stop, self._desktop_event),
                         daemon=True).start()
        # Everything alive now stays alive. Leaving it out of the collector
        # keeps long GC pauses away from the mixer.
        gc.collect()
        gc.freeze()

        while not self.stop.is_set():
            if self.dev.dead:
                self._device_lost()
                print("device lost — waiting for reconnect", flush=True)
                while not self.stop.is_set() and not self.dev.reopen():
                    self.stop.wait(2.0)
                if self.stop.is_set():
                    break
                print(f"reconnected on {self.dev.path}", flush=True)
                self._begin_boot()

            started = time.monotonic()
            try:
                period = self._frame()
            except Exception as e:
                # A drawing bug should cost a frame, not the controller.
                self._log_once("frame", e)
                period = 0.25
            # Paint as soon as a pad, button or the desktop asks for it.
            spent = time.monotonic() - started
            self.stop.wait(max(0.0, MIN_FRAME - spent))
            self._wake.wait(max(0.0, period - max(spent, MIN_FRAME)))

    def _log_once(self, what: str, error: Exception) -> None:
        text = f"{type(error).__name__}: {error}"
        if self._last_errors.get(what) != text:
            self._last_errors[what] = text
            print(f"{what} failed: {text}", file=sys.stderr, flush=True)
            if not isinstance(error, (OSError, ValueError)):
                traceback.print_exc()

    def _desktop_event(self) -> None:
        self._desktop_moved = True
        if self._mode == "control":
            self._wake.set()

    def _urgent_pads(self) -> bool:
        """Between two LCD strips: light a pad that was struck just now.
        Waiting for both panels would add up to 16 ms to every hit."""
        if self._mode != "jam" or self._jam is None or not self._wake.is_set():
            return False
        self._jam.update_pads()
        return True

    def _poll_desktop(self, now: float) -> None:
        """Only Control shows the desktop. Jam gets the time instead."""
        if self._mode != "control":
            self._away = True    # refresh at once on the way back
            return
        if not self.desk.polling.acquire(blocking=False):
            return               # another controller is at it, for all of them
        try:
            if self._away or now - self._poll_at >= self.cfg["poll_interval"]:
                self._poll_at = now
                self._away = self._desktop_moved = False
                self.poll()
            elif self._desktop_moved:
                self._desktop_moved = False
                self.state = hypr.poll()
            self._last_errors.pop("poll", None)
        except Exception as e:
            self._log_once("poll", e)
        finally:
            self.desk.polling.release()

    def _frame(self) -> float:
        """One pass over inputs, LEDs and screens. Returns the time to the next."""
        self._wake.clear()
        now = clock.now()
        if self._follow_at and now >= self._follow_at:
            self._follow_at = 0.0
            try:
                self._jog_after_close()
            except Exception as e:
                print(f"follow focus failed: {e}", file=sys.stderr, flush=True)
        if self.sleeping:
            if not self._overslept():
                return 0.2
            self._resume()
        self._poll_desktop(now)
        if now - self._media_at > 2.0 and self._mode in ("control", "jam"):
            self._media_at = now
            jobs.submit("media", "player poll", self._poll_player)
        if self._mode == "audio":
            self._audio.tick(now)
        elif self._mode == "jam":
            self._jam.tick(now)
        elif self._mode == "games":
            self._games.tick(now)
        self._pad_long_press()
        self._watch_hold(now)
        if self._dictation and now - self._dict_check_at >= 0.8:
            jobs.submit("dictation", "dictation status",
                        lambda: self._watch_dictation(clock.now()))
        # queued encoder work — the reader thread only accumulates
        if self._jog_dir:
            d, self._jog_dir = self._jog_dir, 0
            try:
                self._jog_cycle(d)
            except Exception as e:
                print(f"jog failed: {e}", file=sys.stderr, flush=True)
        if self._turned:
            self._drain_knobs()
        if self._vol_steps:
            steps, self._vol_steps = self._vol_steps, 0
            hypr.nudge_volume(steps)
        if self._b_pending and now - self._bwrite_at > 1.0:
            self._save_brightness()
        self._recover_output()
        if self._boot_frame():
            self._light_screens()
            return 0.025
        self.update_pads()
        self.update_groups()
        self._buttons()          # pick up buttons.toml edits
        self.update_buttons()
        self.dev.flush_leds()    # light first, both LCDs take 16 ms
        self.update_screens()
        self._light_screens()    # after the picture, it can be an old one
        busy = self._mode != "control" or now < self._splash_until
        return FRAME if busy else self.cfg["tick"]

    def _save_brightness(self) -> None:
        self._b_pending = False
        self._bwrite_at = clock.now()
        self._remember("brightness", f"{self.dev.brightness:.3f}")
        for what, _, _, default in SCREEN_KNOBS.values():
            level = getattr(self.dev, what)
            if level != default or self._recall(what):
                self._remember(what, str(level))

    def shutdown(self) -> None:
        self.stop.set()
        # Let the existing lifecycle worker stop the mixer during shutdown.
        if self._mode in ("jam", "games"):
            self._mode = "control"
            self._mode_changed.set()
        try:
            self._goodbye()
        except OSError as e:
            print(f"goodbye interrupted: {e}", file=sys.stderr)
        finally:
            try:
                self.dev.blackout()
                if self.use_screens and not self.dev.dead:
                    self.dev.send_display(0, power.BLANK)
                    self.dev.send_display(1, power.BLANK)
                    self.dev.set_display_backlight(False)
            finally:
                self.dev.close()
        self._audio.exit()
        if self._my_take():
            try:
                hypr.dictation("stop")
            except Exception:
                pass
        if self._b_pending:
            self._save_brightness()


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

    if args.selftest:
        print(f"Maschine MK2 on {dev.path}", flush=True)
        selftest(dev)
        return

    cfg, desk = load_config(), Desk()
    units = rack.Rack(lambda dev: App(dev, cfg, not args.no_screens, desk))

    def _sig(*_):
        # unwind through run()'s finally -> units.shutdown(). Raising (not
        # shutting down inline) avoids deadlocking if the signal lands
        # while the main thread holds the device write lock.
        raise SystemExit(0)

    signal.signal(signal.SIGINT, _sig)
    signal.signal(signal.SIGTERM, _sig)
    try:
        units.add(dev)
        if not args.device:
            units.scan()                # don't let the others wait
        units.run(threading.Event(), search=not args.device)
    finally:
        units.shutdown()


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
