# Working on quant_pads

Rules for anyone changing this code, AI agent or human. Keep this file
short, because it is loaded into every agent session. Findings about one
subsystem go into [docs/notes](docs/notes).

## What it is

A Python daemon that turns a Maschine MK2 into a Hyprland/Omarchy
controller. One process, any number of units, four modes: Control, Audio, Jam
and Games.
[docs/architecture.md](docs/architecture.md) has the module map, the
threads and the agent detection.

## Read before you edit

Every rule in the notes was measured on the hardware or paid for with a
bug. Much of the code looks odd for a reason that only the notes explain.

| Changing | Read |
|---|---|
| `app.py` `rack.py` `desk.py` `hypr.py` `activity.py` `sessions.py` `usage.py` `jobs.py` `clock.py` `knobs.py` `maschine.py` `apps.py` `assign.py` | [control.md](docs/notes/control.md) |
| `audio.py` `eq.py` `mpris.py` `spectrum.py` | [audio.md](docs/notes/audio.md) |
| `jam.py` `engine.py` `synth.py` `kits.py` | [jam.md](docs/notes/jam.md) |
| `games/` | [games.md](docs/notes/games.md) |
| `lcd.py` `ui.py` `dashboard.py` `console.py` `robot.py` `personas.py` `splash.py` `power.py`, any screen | [screens.md](docs/notes/screens.md) |
| `party.py` `moves.py` `groove.py` `stage.py` | [party.md](docs/notes/party.md) |

## Commands

```bash
# all tests, about a minute
uv run python -m unittest discover -s tests

# the same tests, one process per module, about half the time
ls tests/test_*.py | xargs -n1 basename -s .py |
  PYTHONPATH=tests xargs -P 8 -I{} .venv/bin/python -m unittest -q {}

# one test
PYTHONPATH=tests uv run python -m unittest test_jam.TouchTest

# deploy and watch, when the service runs from this repo's .venv
systemctl --user restart quant-pads
journalctl --user -u quant-pads -f
```

- **Never pipe a test run into `tail` or `grep` inside an `&&` chain.** The
  chain sees the exit code of `tail`. 22 failures were pushed that way.
- **Never `pkill -f <pattern>`.** It matches your own shell. Take exact PIDs
  from `pgrep`.
- Commit and push each completed change. Always tell the user that it was
  committed and pushed, with the commit hash, or that the push failed.
- Never write firmware to a unit or switch it to update mode without the user's OK
  for that step. Read [docs/firmware.md](docs/firmware.md) first.
- Editing the user's `~/.config/quant_pads/` and `~/.config/mpv/mpv.conf` is
  fine when the task needs it.

## Rules for the code

- Python 3.11 or newer. NumPy is the only dependency, don't add more. Only
  Jam needs it: everything else must still work when the import fails.
- **Nothing that starts a process or waits belongs in `_frame()` or a HID
  callback.** Submit it to a lane with `jobs.submit()`.
- Several units run at once, each with its own `App`. What exists once on the
  desk is `Shared`, and a job for one unit names it as the owner.
- Time: `clock.now()` for app timers, `time.monotonic()` inside Jam, the
  engine and the games, `time.time()` only against file dates, database
  rows and the clock on the screen. Mixing them has shipped bugs.
- Only `hypr.py` talks to Hyprland.
- Every knob steps through `knobs.py`, so they all feel alike.
- Child processes die when the service restarts. What must survive, like
  the EQ, starts through `systemd-run --user --unit=<name> --collect`.
- Anything that can't be undone asks for a second press: power off, ending a
  game, resetting a kit or the EQ. A press that does nothing says why, with
  `App._say()` or `AudioMode.notify`.
- A missing tool or a bad config value disables one feature and logs a
  line. It never takes the controller down.
- Comments explain why, not what. Match the compact style around you.

## Rules for the tests

- `unittest`, no pytest, no hardware. They run on a live desktop, so mock
  everything that could reach it: `app.jobs.submit`, `hypr.shutdown`,
  `hypr.close_active`, `mpris._mpv_sock`. One run toggled the real player.
- Drive an injected clock instead of sleeping.
- Tests can't see an unreadable LCD or a stalled USB input. After changing
  drawing, LEDs or timing, look at the frames and try the real unit.
- `tests/test_soak.py` runs the whole app on a fake USB device with random
  input and failing tools. After changing threads, input or drawing, try more:
  `QP_SOAK=30 QP_SEED=5 PYTHONPATH=tests .venv/bin/python -m unittest test_soak`.
- `tests/test_docs.py` checks links, the module map and the example config.

## Already rejected

The user tried these and said no. Don't bring them back.

- Pads colored by audio source, or a highlighted dictation pad.
- Colored or lit pads during game setup. The board stays dark.
- Hearts anywhere, a face on the Memory card, a wink on arrival.
- Tilted or bent robot heads, angry or silly faces, shouting "wow".
- Hits that mute a ringing drum voice in Jam.

## Keeping the docs current

Update them in the commit that changes the behavior.

| Changed | Update |
|---|---|
| what a control does | [docs/guide.md](docs/guide.md) and the SHIFT cheat sheet |
| a config key | [docs/configuration.md](docs/configuration.md) and `examples/` |
| a module, thread or interface | [docs/architecture.md](docs/architecture.md) |
| you learned something the code can't show | the matching file in `docs/notes` |
| the look of a screen | the pictures in `examples/` |
