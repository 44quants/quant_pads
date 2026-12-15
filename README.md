# quant_pads

Turn a **Native Instruments Maschine MK2** into a
**Hyprland / Omarchy workspace controller**. A small Python daemon talks
to the controller over `hidraw` (no MIDI, no NI software, no
dependencies beyond the Python standard library) and maps its pads,
group buttons, jog wheel and encoders onto your desktop:

- the 8 **group buttons** select a monitor,
- the 16 **pads** show and drive that monitor's ten workspaces,
- the **jog wheel** cycles every open window and clicks to close,
- the **8 knobs** move windows, set volume and dim the unit,
- the **two LCDs** show system stats and a little robot that tells you
  what your AI agents are doing.

Tested on Omarchy (Arch + Hyprland). The Hyprland glue lives in one
module, so porting to another compositor or binding different actions
is straightforward — see *Customization*.

## Motivation

The Maschine MK2 is excellent hardware — 16 velocity pads, a jog wheel,
8 endless encoders and two LCDs, all metal — that Native Instruments
abandoned to a proprietary driver stack. quant_pads gives it a second
life as a first-class **Linux controller**: a dumb hidraw protocol, no
MIDI, no NI runtime — every surface mapped onto your desktop instead of
a DAW. And because a desk full of agent terminals is the modern studio,
it has particular support for **agent harnesses**: pads light up red
when the model on that workspace is actually working (not just when the
terminal chatters), the LCDs show who's thinking and who's idle, and
the knobs drive the tools around them.

## Hardware map

```
 Group buttons A..H           -> monitor in spatial order (top-left -> bottom-right)
   (LED color = highest-priority workspace color on that monitor)

 Pads (4x4, visual order)
   [ 1][ 2][ 3][ 4]           slots 1-10 of the focused monitor's
   [ 5][ 6][ 7][ 8]           workspace block. 11-14 free.
   [ 9][10][ .][ .]
   [PLY][ .][ .][DICT]        pad 13 = play/pause · pad 16 = dictation / Enter

 Buttons above the screens    -> user-defined, see "Display buttons" below
   display1..display8 (left to right), bound in buttons.toml

 Jog wheel                    -> global window cycler (mon A->H, ws, x/y),
                                 press = close focused window, auto-advance
 Knob 1 (leftmost)            -> system volume (wpctl)
 Knob 2                       -> YouTube seek -/+5s (arrow keys, one per 3 knob steps; needs the YT window focused)
 Knob 6                       -> move focused window to next/prev monitor
 Knob 7                       -> move focused window to next/prev ws slot
 Knob 8 (rightmost)           -> LED brightness; 0% locks the unit, 100% unlocks
```

## Pad gestures

| Pad | Gesture | Action |
|---|---|---|
| 1-10 | tap | focus that workspace |
| 1-10 | double-tap | spawn a terminal there (`omarchy-launch-terminal`) |
| 1-10 | hold 600 ms | spawn a browser there (`omarchy-launch-browser`) |
| 13 | tap | media play/pause (MPRIS `PlayPause` on the active player — YouTube, Spotify, …) |
| 16 | tap | nothing |
| 16 | double-tap | send Enter to the focused window (`wtype -k Return`) |
| 16 | hold 350 ms | dictation start (`omarchy-dictation`), release = stop |

## Pad colors

Solid colors, highest priority wins; the focused workspace is brighter,
everything else is dimmed.

| Color | Meaning |
|---|---|
| red | an AI agent on that workspace is **working** |
| blue | an agent lives there, idle |
| yellow | a browser |
| purple | any other app |
| green | terminals only |
| near-dark | empty |
| (pad 13) | dark idle · yellow flash on play/pause tap |
| (pad 16) | faint red idle · green flash on Enter · blinking red while dictating |

## Screens

- **Left LCD** — GPU per-device usage, VRAM, RAM, CPU bars (all GPUs,
  evenly distributed).
- **Right LCD** — on an agent workspace: a robot (idle = blinking
  wander + occasional smile; active = brainwave + pupils tracking) and
  the agent names. Otherwise the workspace's app titles.
- **Info mode** — `CONTROL` toggles it, holding `SHIFT` peeks. NI-style
  help layout: boxed captions for the 4 display buttons across the top
  (derived from each binding's command, or an explicit `label` field in
  buttons.toml), the pad pictogram + icon cheat-sheet between solid
  dividers, and knob captions along the bottom under each knob.

## How it works

```
src/quant_pads/
  maschine.py  hidraw driver: report parsing, LED/LCD writes, feature reports
  hypr.py      Hyprland queries/dispatches via `hyprctl repl` (Omarchy Lua API)
  lcd.py       1bpp framebuffer + PSF font loading + canvas primitives
  stats.py     /proc + nvidia-smi/amdgpu system sampling
  usage.py     per-workspace process-tree CPU/io metering
  app.py       state machine: polls Hyprland, classifies workspaces,
               renders LEDs/screens, handles all input gestures
```

Two loops: a reader thread dispatches HID events (`on_pad`, `on_button`,
`on_encoder`) and the main loop polls Hyprland every 0.5 s and repaints
LEDs/screens every 0.1 s. Everything spawned (terminals, dictation,
Enter) goes through `hl.exec_cmd` in the compositor's context so it
survives daemon restarts.

### Agent activity detection

A workspace counts as an *agent workspace* when a window class, title or
process in its tree matches `agent_comms`/`agent_classes`. It is *active*
when any of these holds for two consecutive polls:

- **Devin / OpenCode** — db-scoped, no heuristics: an in-flight tool call
  or a turn still streaming. Devin (`sessions.db`): a `tool:` live row
  without a final `tool_call_state` row (tool in flight), any
  `live_row_times` row fresh (`thought:`/`text:` items stream live —
  that's what shows "thinking"), `prompt_history` fresh (covers the
  silent span between submit and first token), or
  `sessions.last_activity_at` fresh (it freezes while the session waits
  for input). OpenCode: a `session_part` in
  `streaming`/`running`/`pending` state, or the newest assistant message
  unfinished or ending in `tool-calls` — scoped to the ws via the
  processes' cwd → `session_v2.directory`; plus `opencode.db` mtime.
  Both get an ~8s hold below the busy threshold so the model's silent
  thinking gaps between DB writes don't flap the pad.
- **everything else** — tree CPU above `agent_busy_cpu`, smoothed io
  above `agent_io_bps`, or a fresh agent log (`agent_log_dirs`).

The generic io/cpu path is skipped for Devin/OpenCode workspaces: their
idle process chatter (ACP keepalives, db writes) hovers right at the
threshold and pinned the state "active" even while waiting for input.

## Install & run

```bash
uv sync
uv run quant-pads            # foreground
uv run quant-pads --selftest # cycle LEDs, print raw events
```

As a systemd user service (runs on login, survives restarts):

```ini
[Unit]
Description=quant_pads Maschine controller
After=graphical-session.target

[Service]
ExecStart=/path/to/quant_pads/.venv/bin/quant-pads
Restart=on-failure

[Install]
WantedBy=default.target
```

```bash
systemctl --user enable --now quant-pads
journalctl --user -u quant-pads -f   # watch decisions/actions
```

The daemon needs read/write access to the controller's `/dev/hidrawN`
node — grant your user access with a udev rule for `17cc:1140`, e.g.
`TAG+="uaccess"` on the device.

## Customization

### Display buttons

The 8 buttons above the screens (`display1`–`display8`, left to right)
are bound per user in `~/.config/quant_pads/buttons.toml` — the file
is **not** part of the repo (`examples/buttons.toml` is a template).
It is re-read on every change, no restart needed.

```toml
[display1]
run = "omarchy-launch-files"          # plain command, runs on press

[display2]
# `serve` inside a terminal keeps the daemon's agent children visible
# to the pads (they'd hang off the session, not a window, otherwise);
# closing that window is the off switch.
serve = "omarchy-launch-terminal ~/.local/bin/qfit serve"
port = 8401
open = 'omarchy-launch-webapp "http://127.0.0.1:8401/?token=$(cat ~/.config/quantfit/token)"'
```

| Field | Meaning |
|---|---|
| `run` | shell command to execute on press |
| `open` | command that opens the UI (shell-expanded — `$(...)` works for tokens) |
| `serve` | server command, started only when `port` isn't accepting |
| `port` | TCP port that marks the server as up |
| `wait_s` | max wait for the port after `serve` (default 20) |

Press semantics: `run` fires; else if `port` is up → `open`; else
`serve` and `open` once the port comes up. LED: bright flash on press,
blink while a server is starting, dim while its port is up.

### Config file

`~/.config/quant_pads/config.toml` overrides any key in `DEFAULTS`
(`src/quant_pads/app.py`):

```toml
poll_interval = 0.5
agent_busy_cpu = 8.0        # %cpu that marks an agent active
agent_io_bps = 800.0        # smoothed tree io B/s
agent_io_clip = 1000.0      # per-poll io clamp (burst protection)
agent_log_secs = 10.0       # log freshness window

agent_comms = ["devin", "opencode", "claude", "..."]
agent_classes = ["devin", "opencode"]     # window classes
browser_classes = ["chrome", "firefox", "..."]
terminal_classes = ["foot", "alacritty", "..."]

[agent_log_dirs]
claude = "~/.claude/projects/*/*.jsonl"
opencode = ["~/.local/share/opencode/log/*.log",
            "~/.local/share/opencode/opencode.db*"]
```

### Retuning the feel

| What | Where |
|---|---|
| Pad press sensitivity | `PAD_PRESS_THRESHOLD` in `maschine.py` |
| Double-tap window | `0.12 < gap < 0.4` in `_on_pad` |
| Hold delays | `0.6` in `_pad_long_press`, `DICTATION_HOLD` |
| Encoder stiffness | `engage`/`cadence`/`idle` in `_enc_step` |
| Volume/dimmer rates | the `0.3`/`0.005` factors in `_on_encoder` |
| Colors | `COLORS` + `PRIORITY` in `app.py` |

### Binding knobs/buttons to other actions

`_on_encoder(idx, delta)` gets called with knob index (0=jog, 1-8=knobs)
and signed tick delta; `_on_button(name, down)` with names like
`"play"`, `"rec"`, `"group_a"`…`"group_h"`. Route them to any
`hypr.*` helper — `hl.exec_cmd(...)` runs arbitrary commands inside
Hyprland, so scripts, playerctl, omarchy-* tools, etc. are one line away.

### Different compositor

Only `hypr.py` talks to Hyprland (`hyprctl repl` + Omarchy's `o.*`
Lua helpers). Reimplement its ~10 functions (`poll`, `focus_workspace`,
`focus_window`, `move_window_slot`, `close_active`, `spawn_*`,
`dictation`, `send_enter`) and the rest works unchanged.

## Credits & license

quant_pads is licensed under **GPL-3.0-or-later** (see `LICENSE`).

The Maschine MK2 protocol was reverse-engineered by others; this project
implements it from their public documentation, credited in
`THIRD_PARTY_NOTICES.md`:

- [shaduzlabs/cabl](https://github.com/shaduzlabs/cabl) (MIT) — HID
  report layouts for buttons, encoders, pads, LEDs and displays.
- [elmokki/maschine-synth-editor](https://github.com/elmokki/maschine-synth-editor)
  (MIT) — `docs/PROTOCOL.md`, in particular the 0xF8/0xF9
  feature reports that control the LCD backlight.

Omarchy-specific helpers (`omarchy-launch-*`, `omarchy-dictation`,
the `o.workspaces.*` Lua actions) come from
[Omarchy](https://omarchy.org).
