# Working notes for agents

Project facts and hard-won findings that are NOT obvious from the
code. Read before implementing features; update when something new
bites.

## Workflow

- Tests: `uv run python -m unittest discover -s tests`
- Deploy: `systemctl --user restart quant-pads` — the service runs
  straight from the repo venv (`.venv/bin/python`), a restart is all
  it takes. Logs: `journalctl --user -u quant-pads -f`.
- Commit after each completed change. Push only when explicitly asked.
- **Never `pkill -f <pattern>`** — the pattern matches the calling
  shell's own command line and kills it. Use exact PIDs from `pgrep`.
- Editing `~/.config/` (mpv.conf, quant_pads TOMLs, the EQ conf) is
  expected — the omarchy skill blesses it.
- `quant-pads.service` is `KillMode=control-group`: any child process
  dies on service restart. Anything that must survive (the EQ daemon)
  goes through `systemd-run --user --unit=<name> --collect`.

## PipeWire / pactl traps

- **`wpctl set-default <id>` does not take pw-dump/pactl ids** — it
  wants its own object ids and fails "Node not found". Use
  `pactl set-default-sink <name>`: works by name, and migrates live
  streams (sink-inputs re-target automatically).
- **The pactl default survives a quant-pads restart** (WirePlumber
  metadata). "Already default" is a real state — pin volumes/repair
  state even when route() early-returns.
- `pactl -f json list sink-inputs` → `client` is a **string** id;
  `list clients` → `index` is an **int**. Join via `str(client)`.
- Sink-input `properties` identify the player:
  `application.id` / `application.name` / `node.name` match the MPRIS
  bus-name head (`mpv`→`mpv`, `"Google Chrome"`→`chromium` by prefix).
  `node.virtual = true` marks plumbing streams (our own
  `effect_output.qp_eq`) — filter them out of source detection.
- **corked = the truth about playback.** mpv corks on pause; a muted
  tab stays MPRIS "Playing" while its sink-input sits corked. Stream
  state beats status claims.
- Filter-chain sink **monitors can emit silence**
  (`effect_input.qp_eq.monitor` stayed IDLE). To meter EQ'd audio, tap
  the hardware sink's monitor — it's post-EQ anyway.
- `pactl` output is localized; parse with `LC_ALL=C` (Omarchy's own
  scripts do).

## The EQ chain (eq.py)

- `effect_input.qp_eq` (Audio/Sink) → 8 biquads →
  `effect_output.qp_eq` (Stream/Output/Audio, node.passive) → hardware
  sink, hosted by a dedicated `pipewire -c` daemon so the user's
  PipeWire is never restarted.
- **Routing is scoped to audio mode**: `enter()` -> `route()`
  (ensure + `pactl set-default-sink`), `exit()` -> `unroute()`.
  `ensure()` itself NEVER touches the default — commit 9da8311's
  whole point was that a daemon restart must not steal it. Do not put
  routing back into ensure().
- **One volume**: `omarchy-audio-output-sink` resolves
  `effect_input.*` -> `effect_output.*` -> the physical sink, so
  keys/OSD/jog write hardware loudness while processing sees
  full-scale input. The EQ input must stay at 100% or the level
  applies twice (63%+63% measured −8dB). `route()` pins it;
  `enforce_volume()` (per audio tick, beside `recover_default()`)
  forwards stray writes on qp_eq (pavucontrol, `wpctl @DEFAULT@`) to
  hardware and resets — mute included.
- `set_band` writes `pw-cli set-param <nid> Props '{ params = [
  "eq_band_N:Gain" <dB> ] }'`; `recover_default()` hands a stale
  qp_eq default back to hardware if the node died.
- `_hw_sink()` picks the best real sink by `priority.session` —
  same heuristic WirePlumber uses for defaults.

## Media source (mpris.py)

- **mpv has NO MPRIS on this box.** Bare streamers become pseudo-
  sources `stream:<app>` from uncorked sink-inputs; metadata comes
  from the stream's `media.name`; `players()` only sees real bus
  names.
- Player identity = bus-name HEAD (`chromium` from
  `chromium.instanceNNNN`), never the tail segment.
- `pick_player()`: uncorked stream or uncorked-Playing qualifies;
  last-to-become-active wins; target is sticky while paused and while
  the player is registered; commanding a player makes it the target.
- **mpv real position needs `input-ipc-server=/tmp/mpvsocket`**
  (`~/.config/mpv/mpv.conf`). A running mpv can NEVER gain a socket —
  relaunch required. `stream_state()` verifies the socket by mpv's own
  `pid` property (stale sockets can't impersonate).
- Transport for streams: IPC `cycle pause`, `seek <s>
  relative+exact`, `playlist-next/prev`; `send_shortcut` keys as
  fallback (mpv: space=play-pause, Left/Right=±5s, less/greater=playlist).
- Duration for streams: ffprobe on the last argv of the streamer's
  cmdline (pid via `list clients`), probed once per `media.name`.
  Position fallback: client-side clock, frozen while corked, re-synced
  by our own seeks via `adjust_stream()`.

## Dictation (voxtype)

- Backend caps takes at `max_duration_secs = 60` — recording can end
  under a held button. `_watch_dictation` polls `voxtype status`
  (idle/recording/transcribing) ~1/s while we believe we record,
  with a 3s grace for warm-up.
- Pad 16: dark at rest, red blink while recording, green flash on
  double-tap Enter. REC button = click-to-talk toggle (NOT hold), no
  tap actions. During a take: one tap stops; double-tap stops and
  queues Enter fired only after the transcript pastes
  (`_enter_when_transcribed`, ~20s cap). REC key LED is single-color
  hardware; pads are RGB.

## History traps

- Commits `fe938f6`/`fad19b2` (source colors + revert) were rebased
  OUT of history — that feature was explicitly rejected. Don't
  resurrect pad color-coding or "highlight the dictation pad": the
  user rejected both.
- `_mpv_sock()` / `test_*` helpers in tests must stay hermetic — mock
  `_mpv_sock` to a fake socket or None when touching `stream_state`.
