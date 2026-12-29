# Configuration

Everything works without config files. They live in `~/.config/quant_pads/`.

| File | For | Read |
|---|---|---|
| `buttons.toml` | display buttons in Control mode | on every save |
| `audio_buttons.toml` | display buttons in Audio mode | on every save |
| `config.toml` | polling and agent detection | at startup |
| `modes.toml` | which modes exist | at startup |
| `jam.toml` | velocity and drive in Jam | at startup |
| `eq-filter-chain.conf` | generated for the EQ, don't edit | |

```bash
mkdir -p ~/.config/quant_pads
cp examples/{buttons,audio_buttons,config}.toml ~/.config/quant_pads/
systemctl --user restart quant-pads    # for the files read at startup
```

A wrong type or an unknown key in `config.toml` is ignored and logged.
Each controller remembers its brightness, contrast, screen light and monitor in
`~/.local/state/quant_pads/`, in files that end in its serial number.

## buttons.toml: display buttons

`display1` to `display8` are the buttons above the screens, left to right.

```toml
[display1]
run = "omarchy-launch-files"          # plain command, runs on press

[display2]
# Serving inside a terminal window keeps the server's agents in that
# window's process tree, so the pads can see them. Closing the window
# stops the server.
serve = "omarchy-launch-terminal ~/.local/bin/qfit serve"
port = 8401
open = 'omarchy-launch-webapp "http://127.0.0.1:8401/?token=$(cat ~/.config/quantfit/token)"'
```

| Field | Meaning |
|---|---|
| `run` | command to run on press |
| `open` | command that opens the UI. `$(...)` works |
| `serve` | server command, started only when nothing listens on `port` |
| `port` | TCP port that shows the server is up |
| `wait_s` | how long to wait for the port after `serve` (default 20) |
| `label` | caption on the SHIFT screen, up to 7 characters. Otherwise taken from the command |
| `apps` | a list of apps to open together, see below |

A press runs `run` if it is set. Otherwise it opens `open` when the port is
up, or starts `serve` and opens once the port answers. The LED flashes on a
press, blinks while a server starts and stays dim while its port is up.

### Several apps on one button

[Holding a button](guide.md#a-workspace-on-a-button) for two seconds writes
this for you. You can also write or change it by hand:

```toml
[display2]
label = "WORK"
apps = [
  { run = "omarchy-launch-terminal", dir = "/home/me/project", agent = "claude", place = [0, 0, 50, 100] },
  { run = "uwsm-app -- google-chrome.desktop", place = [50, 0, 50, 100] },
]

[display2.before]          # what the button did until then
run = "omarchy-launch-files"
```

An app has `run`, or `serve`, `port` and `open` like a button, and also:

| Field | Meaning |
|---|---|
| `dir` | folder to start in |
| `agent` | command to run in a terminal. Its shell stays open afterwards |
| `place` | x, y, width and height in percent of the monitor. Used on an empty workspace, when every app has one |
| `float` | `true` for a floating window |

The controller changes only the section of the button you hold. The rest of the
file, with its comments, stays as it is, and the last version is kept in
`buttons.toml.bak`. When you remove the apps, `before` becomes the button again.
A button written as `display2 = { ... }` can't be edited this way, so nothing is
saved and the log says why.

`audio_buttons.toml` has the same format, with only `run`, `open` and `label`.

## modes.toml: unplugging modes

```toml
[modes]
jam = false        # STEP now skips the drum machine
```

The keys are `control`, `audio`, `jam` and `games`. Missing ones are enabled.
If you disable all of them, Control stays.

## config.toml: polling and agent detection

[`examples/config.toml`](../examples/config.toml) lists every key with its
default and an explanation. Most people only need these:

| Key | Why change it |
|---|---|
| `agent_comms` | process names that count as agents |
| `agent_classes`, `browser_classes`, `terminal_classes` | window classes for the pad colors |
| `browser_agent_hosts` | web apps that count as agents |
| `agent_busy_cpu`, `agent_io_bps`, `agent_pty_bps` | an agent shows as working too easily, or not at all |
| `agent_log_dirs` | log files that show an agent is active |

A list or table replaces the default one, so copy the entries you want to
keep. How the signals combine is in
[architecture](architecture.md#agent-activity-detection).

## jam.toml: velocity and drive

| Key | Default | Meaning |
|---|---|---|
| `slope_ref` | 230 | pressure per second of a full-force hit. Lower makes full velocity easier to reach. 460 was measured on the author's fingers |
| `vel_gamma` | 0.6 | velocity curve. Below 1 lifts soft hits |
| `master` | 1.0 | drive into the soft clipper |
| `fixed_velocity` | 1.0 | strike level in FixVel, up to 1 |
| `fixvel_min_slope` | 20 | slowest rise that still counts as a hit |
| `velocity_mode` | `"slope"` | `"peak"` brings back the old response |
| `debug_velocity` | off | logs every hit |

To fit Jam to your fingers, set `debug_velocity = true`, restart, play soft
and hard, and read the slopes with `journalctl --user -u quant-pads -f`. Put
`slope_ref` near the slope of your hardest hits.

## Tuning in the code

| What | Where |
|---|---|
| pad press sensitivity | `PAD_PRESS_THRESHOLD` in `maschine.py` |
| double-tap window | `0.12 < gap < 0.4` in `App._on_pad` |
| hold delays | `0.6` in `App._pad_long_press`, `DICTATION_HOLD` |
| knob stiffness: volume, brightness | `PERCENT` and `DIM` in `knobs.py` |
| knob stiffness: slots, monitors, YouTube, games | `CHOICE` in `knobs.py` |
| knob stiffness: EQ, Jam sounds | `EQ_STEP_TICKS` in `audio.py`, `KNOB_TICKS` in `jam.py` |
| pad colors and their priority | `COLORS` and `PRIORITY` in `app.py` |
