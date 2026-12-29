# Architecture

One Python process owns the controllers. It reads HID reports, asks Hyprland
and `/proc` what is going on, and writes LEDs and two 256 × 64 LCDs.

## Modules

Everything is in `src/quant_pads/`.

| Module | Job |
|---|---|
| **Core** | |
| `app.py` | the application: main loop, Control mode, mode switching, agent classification |
| `rack.py` | finds the controllers and runs an `App` for each |
| `desk.py` | the state all controllers share |
| `maschine.py` | hidraw driver: input reports, LEDs, LCDs, backlight, reconnect |
| `hypr.py` | Hyprland queries, actions and events. The only module that talks to the compositor |
| `jobs.py` | background lanes for anything that blocks |
| `clock.py` | epoch time that ignores system clock changes |
| `knobs.py` | the shared feel of the eight knobs |
| **Control** | |
| `usage.py` | CPU, I/O and terminal traffic per window's process tree |
| `activity.py` | agent signals, debouncing and the work timer |
| `sessions.py` | names of the agents' sessions |
| `stats.py` | CPU, RAM, GPU, network and disk |
| `apps.py` | a workspace on a display button: capture, launch with its layout, edits to `buttons.toml` |
| `assign.py` | the naming dialog after a two-second hold |
| `dashboard.py` | the system stats screen |
| **Screens** | |
| `lcd.py` | 1-bit canvas, console font loading, block letters |
| `ui.py` | shared labels, badges, meters and rails |
| `console.py` | the terminal and clock of an empty workspace |
| `robot.py` | the agent robot and its captions |
| `personas.py` | headgear, ears and lines of each agent |
| `splash.py` | transitions between modes |
| `power.py` | arrival and farewell |
| **Audio** | |
| `audio.py` | Audio mode: input, screens, spectrum pads |
| `eq.py` | the EQ's PipeWire daemon, routing and gains |
| `mpris.py` | media players: which one is audible, metadata, transport |
| `spectrum.py` | stereo capture and band levels |
| `party.py` | SWING: the cast and the direction |
| `moves.py` | dance steps as functions of the beat |
| `groove.py` | beat tracking |
| `stage.py` | cached sprites on one canvas across both LCDs |
| **Jam** | |
| `jam.py` | Jam mode: strike detection, velocity, editing, screens |
| `engine.py` | mixer and the `pw-cat` stream |
| `synth.py` | recorded and synthesized voices |
| `kits.py` | the eight kits as data |
| **Games** | |
| `games/__init__.py` | the shell: game picker, input, sound, scores |
| `games/memory.py`, `games/gopher.py`, `games/tictactoe.py`, `games/deep_signal.py` | the games. Deep Signal is called SHIPS on the unit |
| `games/host.py` | the robot's lines |
| `games/icons.py` | artwork for the rules cards |
| `games/seascape.py` | the ocean behind SHIPS |

The recordings are in `metals.npz`, `drums.npz` and `rock_crash.npz`. Their
sources are in [THIRD_PARTY_NOTICES.md](../THIRD_PARTY_NOTICES.md).

## Several controllers

`Rack` looks for controllers every 2 s and starts an `App` on a thread for
each serial number. Mode, screens, knobs, Jam and games belong to that `App`.
It stays while its controller is unplugged.

An attribute declared as `Shared(...)` in `App` lives on the common `Desk`
instead: the desktop, the agents, dictation, the media player and the wheel's
position. Any `App` in Control may poll, and the others skip that round. The
EQ, its gains and the spectrum capture are one `audio.Sound`, switched off by
the last controller that leaves Audio mode.

A job whose result belongs to one controller passes it to `jobs.submit()` as
the owner. Without it, two controllers replace each other's waiting jobs.

## Threads

Each controller has the first three, a suspend watch, a Hyprland event
listener and its own sound engine.

| Thread | Does | Must never |
|---|---|---|
| HID reader | calls `on_pad`, `on_pad_pressure`, `on_button`, `on_encoder` | block. Reports arrive about 750 times a second |
| main loop, `App._frame()` | polls Hyprland, updates LEDs, draws the LCDs | start a process |
| mode worker | `enter()` and `exit()` of the modes, which can take a second | replay skipped modes |
| job lanes | volume, media, seeking, dictation status, EQ gains, capturing and opening apps. One thread per lane, in order | |
| Hyprland events | wakes the main loop when the focus changes | |
| suspend watch | puts the unit to sleep with the machine | |
| spectrum capture | Audio mode only | |
| Jam renderer and mixer | sound in Jam and Games | wait for the HID reader |

The main loop polls the desktop every 0.5 s (`poll_interval`), and only in
Control mode. It repaints every 50 ms in Control (`tick`) and every 36 ms
elsewhere. Input and Hyprland events wake it earlier. `maschine.py` paces the
writes, because too many reports stall the controller's input.

Programs you launch run through Hyprland's `hl.exec_cmd`, so they survive a
restart of the service.

## Pad numbers

Index 0 is the top-left pad and index 15 the bottom-right one, everywhere in
the code. Two sets of numbers face the user:

- Control counts from the top left, so workspace 1 is index 0 and the
  dictation pad, "pad 16", is index 15.
- Jam and the log use the number printed on the unit, `PAD_LABELS` in
  `maschine.py`. Index 0 is printed 13 and index 15 is printed 4.

## The EQ

Audio mode starts `pipewire -c ~/.config/quant_pads/eq-filter-chain.conf` as
its own daemon, so your PipeWire is never restarted. It adds the sink
`effect_input.qp_eq` in front of the real output. Entering the mode makes it
the default sink and leaving hands the default back.

The daemon keeps running when quant-pads restarts. There is only one volume,
the one of the real output. The EQ's own input stays at 100%.

## Agent activity detection

A workspace counts as an *agent workspace* when a window class, a
browser tab title's site brand (the outer ` - ` title segments — chat
titles merely mentioning an agent don't count) or a process in its tree
matches `agent_comms`/`agent_classes`. A `--app` browser window
(`chrome-<host>` class) identifies itself by host via
`browser_agent_hosts` — the most reliable signal of all, immune to
window titles. A process right under a browser, like the helper of the
Claude extension, is not a session and doesn't count.

The pad turns red when **any** agent on the workspace is working. It
returns to blue when all are idle. The robot uses the same decision.

- **Codex** follows turn starts, completions and interruptions in the
  session files held open by each process. One running turn keeps the
  pad red through quiet thinking and tool calls. Each poll checks for
  appended events, caching only offsets, sizes, times and activity flags.
  Without such a file nothing was asked yet, so it is idle.
- **Claude Code** writes its status and the time of the last prompt to
  `~/.claude/sessions/<pid>.json`. Without that file, or with a status
  other than busy and idle, it is judged like any other local agent.
- A busy **Codex** or **Claude Code** whose terminal stays silent for 10
  seconds waits for an answer and counts as idle until its spinner is back.
- **OpenCode** started as `opencode run` answers one prompt and exits, so
  it works for as long as the process lives. Otherwise it uses busy and
  idle timestamps for sessions matching
  the process working directory. It marks a session suspended at the start
  of every turn, so the turn counts as open until its idle message. After
  a later mark only a new assistant reply confirms work. While its only
  unfinished tool is a question, it waits for you and counts as idle.
  Two instances in the same directory
  can share a status. Older databases use recent unfinished assistant
  messages and tools. Abandoned OpenCode work and silent Codex turns
  expire after 30 minutes without updates. Work that began before the
  agent's process did was cut off, and doesn't count.
- **Devin** checks session locks, unanswered prompts, unfinished tools
  and recent streaming activity. A reply without tool calls ends the turn. Devin and older OpenCode sessions
  also use their terminal spinner with a three-second grace period.
- **Other local agents and Codex without readable markers** use CPU
  from the agent and its tools, smoothed agent I/O, recent logs and
  output from the hosting terminal. Keyboard input suppresses repaint
  and I/O signals. Two consecutive polls confirm work, with 1.25 seconds
  of grace for pauses. Shared log patterns are ignored when multiple
  instances of the same agent are present. Use `{pid}` for per-process
  log paths.
- **Browser agents** show presence only by default. Tabs share a
  browser process. Set `browser_agent_cpu` above zero to infer work
  from four consecutive high CPU readings while browser media is
  stopped. Other tabs in the same process can trigger this heuristic.
## Extending it

### Bind a control

`App._on_button(name, down)` gets names such as `"play"` or `"group_a"`, all
listed in `BUTTON_NAMES`. `App._on_encoder(idx, delta)` gets 0 for the wheel
and 1-8 for the knobs. Knobs have no detents, so pass their deltas through
`knobs.Knobs`. Launch programs with `hypr.exec_cmd()`, and submit anything
that waits to `jobs.submit()`. Update the SHIFT cheat sheet too.

### Add an agent

1. Add the process name to `agent_comms`, or the site to
   `browser_agent_hosts`, in `DEFAULTS` and `examples/config.toml`.
2. Add its display name to `AGENT_NAMES` in `app.py`.
3. Give it a look in `personas.py` and a character in `TASTE` and
   `CHARACTER` in `moves.py`. Tests check that these lists match.

Generic signals already tell working from idle. If the agent records its
turns somewhere, read that instead, as `CodexTurns` in `activity.py` does.

### Add a game

Write a module in `games/` and register it with a group and color in `GAMES`.
A game has no hardware code:

| Member | Meaning |
|---|---|
| `name`, `rules`, `ICON` | the rules card. Five lines, a 50 × 50 icon |
| `PLAYERS_MIN`, `PLAYERS_MAX`, `WANTS_TARGET`, `LEVELS` | what the setup screen offers. `LEVELS` are names, and the index goes to `start(level=)` |
| `SOUNDS`, `events` | append an event name, the shell plays its notes |
| `start(players)`, `on_pad(idx)`, `tick(mono)` | the state machine |
| `pad_color(idx, mono)` | RGB of a pad |
| `cue(mono)`, `phase()`, `scores`, `current`, `over`, `winner()` | what the robot and the scoreboard say |
| `on_button`, `on_encoder`, `controls`, `draw_panel` | optional, see `deep_signal.py` |

### Port to another compositor

Reimplement the functions of `hypr.py`: `poll()`, `watch()`, the focus, move
and close actions, `exec_cmd()` and the key helpers. Omarchy's `o.*` Lua
functions and its ten workspaces per monitor are assumed there. The volume,
dictation and launcher helpers in it are Omarchy commands.
