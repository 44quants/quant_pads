# quant_pads

Turn a **Native Instruments Maschine MK2** into a controller for
**Hyprland / Omarchy**. A small Python daemon talks to the hardware over
`hidraw`: no MIDI, no NI software.

![Control, Audio, Jam and Games on the two MK2 screens](examples/modes.gif)

The MK2 is excellent hardware, with 16 pressure-sensitive pads, a jog wheel,
8 endless knobs and two LCDs, but it depends on a proprietary driver stack, and
Native Instruments ended its support in 2024. quant_pads gives it a second life
and keeps working units out of the waste. A desk full of agent terminals is the
modern studio, so it has special support for **AI agents**: a pad lights up
red while the agent on that workspace is really working, and a robot on the
LCD shows who it is and for how long.

**CONTROL** opens Control, **STEP** cycles through the other three modes:

| Mode | What it does |
|---|---|
| **Control** | pads are workspaces, group buttons are monitors, the wheel walks through windows. The LCDs show system stats and your agents |
| **Audio** | parametric EQ on the knobs, live spectrum on the pads, a cassette on the LCD, and a dance party for the agents |
| **Jam** | a velocity-sensitive drum machine with eight kits |
| **Games** | Memory, Gopher, Ships and Tic-Tac-Toe for up to four players |

![MK2 agent display animation](examples/agent.gif)

## Quick reference

In Control mode:

| Control | Action |
|---|---|
| pad 1-10 (from the top left) | tap: go to workspace · double-tap: terminal · hold: browser |
| bottom-right pad | hold: dictate · double-tap: Enter |
| group A-H | focus a monitor |
| jog wheel | turn: next window · press: close it. With no windows left it offers to power off |
| knob 1 / 6 / 7 / 8 | volume / window to monitor / window to workspace / brightness and lock |
| display buttons | your own commands |

Pad colors: red = agent working, blue = agent idle, yellow = browser,
purple = other app, green = terminal.

Hold **SHIFT** in any mode for a cheat sheet on the LCDs.

Several controllers work side by side, each in a mode of its own. See the
[guide](docs/guide.md#two-or-more-controllers).

## Install

> quant_pads is made for one desktop: **Hyprland with Omarchy**. It doesn't run on macOS,
> Windows, GNOME or KDE, and other Maschine models aren't supported.

You need a Maschine MK2 (USB id `17cc:1140`), Python 3.11 or newer, and
Hyprland with Omarchy's Lua API (`hyprctl repl`). Developed and used on
Omarchy. NumPy is the only Python dependency and installs with the package.

```bash
git clone https://github.com/44quants/quant_pads.git && cd quant_pads
uv sync
```

Give your user access to the device, then replug the controller:

```bash
sudo cp examples/99-maschine-mk2.rules /etc/udev/rules.d/
sudo udevadm control --reload && sudo udevadm trigger
```

Try it:

```bash
uv run quant-pads --selftest   # lights the LEDs and prints every event
uv run quant-pads              # runs in the foreground, Ctrl-C stops it
```

To start it with your session, copy the unit and set `ExecStart` to
`<repo>/.venv/bin/quant-pads`, so a restart is enough to run edited code.
The shipped path, `~/.local/bin/quant-pads`, is where `uv tool install .`
puts a separate copy.

```bash
cp examples/quant-pads.service ~/.config/systemd/user/
systemctl --user daemon-reload
systemctl --user enable --now quant-pads
journalctl --user -u quant-pads -f
```

"Permission denied" means the udev rule didn't apply. Check that
`udevadm info -a /dev/hidrawN` shows the `17cc:1140` ids.

### External tools

Each one serves a single feature. Without it, only that feature stops.

| Tool | Needed for |
|---|---|
| `omarchy-launch-terminal`, `omarchy-launch-browser` | pad gestures |
| `omarchy-audio-output-volume` | volume and mute, with the on-screen display |
| `omarchy-dictation`, `voxtype` | dictation and its recording light |
| `wtype` | Enter after dictation, YouTube seek keys |
| `gdbus` | media control (MPRIS) |
| `busctl` | noticing suspend |
| `ffprobe` | track length of players without MPRIS, such as mpv |
| `pactl`, `parec` | routing, media source detection and the spectrum |
| `pipewire`, `pw-cli`, `pw-dump` | the EQ |
| `pw-cat` | sound in Jam and Games |
| `nvidia-smi` | fallback when NVIDIA's NVML library can't be read. AMD uses sysfs |
| `ollama` | the ERASE × 3 VRAM sweep. It also runs `deepseek stop`, a script of the author, and skips it when missing |
| `omarchy` | powering off from the jog wheel |
| `hyprctl` | fallback when Hyprland's socket can't be reached |

## Documentation

| Read | For |
|---|---|
| [User guide](docs/guide.md) | every control in every mode, and the rules of the games |
| [Configuration](docs/configuration.md) | config files, your own buttons, tuning |
| [Architecture](docs/architecture.md) | modules, threads, agent detection, how to extend it |
| [AGENTS.md](AGENTS.md) | rules for changing the code, for AI agents and people |
| [Firmware](docs/firmware.md) | the versions, why some units are slow, and how to rescue them |
| [Notes](docs/notes) | measured findings and traps, per subsystem |

## Support

This is a personal project, and **support is best effort**: I read issues when I
have time, and can't promise answers, fixes or dates. Bug reports and pull requests
are welcome. For a bug, add the log (`journalctl --user -u quant-pads`) and remove
your controller's serial number, window titles and session names from it.

It comes without any warranty. quant_pads isn't affiliated with Native Instruments,
Omarchy or Hyprland. Maschine is a trademark of Native Instruments.

## Credits and license

Copyright (C) 2026 Krzysztof Suchcicki. quant_pads is free software under the
[GNU AGPL, version 3 or later](LICENSE): you may use, change and share it. If you
pass on a modified version, or let others use one over a network, offer them its
source code under the same license.

The bundled recordings keep their own licenses, CC0 1.0 and CC BY-SA 3.0.
[THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md) has the details.

The MK2 protocol was reverse-engineered by others:

- [shaduzlabs/cabl](https://github.com/shaduzlabs/cabl) (MIT): HID report
  layouts for buttons, encoders, pads, LEDs and displays.
- [elmokki/maschine-synth-editor](https://github.com/elmokki/maschine-synth-editor)
  (MIT): the feature reports that control the LCD backlight.

The `omarchy-*` helpers and the `o.workspaces.*` Lua actions come from
[Omarchy](https://omarchy.org).

Part of [44quants](https://github.com/44quants).
