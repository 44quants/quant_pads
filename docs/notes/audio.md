# Notes: Hypr Audio mode

PipeWire, the EQ, media sources and the spectrum. Read before changing
`audio.py`, `eq.py`, `mpris.py` or `spectrum.py`. The party has
[its own notes](party.md).

## PipeWire and pactl traps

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
- **`audible()` is the playing verdict everywhere** (PLAY LEDs,
  position ticker): claim "Playing" PLUS an uncorked stream. Two
  zombie variants otherwise breathe the LED forever: the muted/
  backgrounded tab (corked stream) and the closed window — chromium's
  background process keeps the bus name AND its frozen PlaybackStatus
  registered after the tab's stream is gone entirely. The browser
  agent (`_browser_media`) deliberately keeps the raw claim — it
  cares about decode activity, not audibility.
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

## EQ output routing

- QP EQ can be healthy and unmuted while sending audio to the wrong
  device. The long-lived daemon had target.object set to onboard IEC958
  even though the direct default was the MG-XU. Check the actual sink of
  effect_output.qp_eq via pactl sink-inputs and move only that stream.
  Match Pulse indices to pactl sinks, never to PipeWire node IDs.
- The app's mode worker serializes enter/exit. Keep EQ routing on it so
  an unfinished audio enter cannot change the default after exit.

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

- Seek presses add up in one lane. Each used to verify itself in its own
  thread, took the others' jump for a player that ignores Seek and fired
  the fallbacks on top.

## Cassette

- A skip can briefly pair the NEW title with the OLD artist even when
  both fields are populated. Confirm the source and normalized title
  across audible polls. Keep A/B independent of reel position.
- Select the player once per LCD poll. Several sink inputs can share
  an app name, so prefer the uncorked input for both media and PID.

## Spectrum capture: the WirePlumber mislink race

- **`parec -d <monitor>` does not always get the monitor it asked
  for.** WirePlumber's linking races and lands the capture on a
  wrong source about 1 spawn in 5 (measured live: 1/5-6 spawns
  attached to `effect_input.qp_eq.monitor` despite the explicit
  Yamaha monitor request). A mislinked capture streams ZERO bytes
  forever — `effect_input` monitors emit silence — so the spectrum
  dies permanently for the whole mode session, and with it the
  old cassette animation. Reels now follow audible playback. Check the real
  attachment in `pactl -f json list source-outputs` (join `source`
  index against `list sources`). For throughput use `wchar` in
  /proc/<pid>/io (~128000 B/s healthy at 32 kHz stereo) — NEVER `write_bytes` (block
  devices only, always 0 for pipes) and never `rchar` (PipeWire
  audio rides shared memory, not read() syscalls, so even a healthy
  parec barely grows it).
- **The capture loop self-heals now**: `_attached_source()` verifies
  the stream's real link by `application.process.id`; a wrong link
  kills and respawns parec (~2-4s to heal). Detection rides the
  select timeout during silence — flowing data needs no verification
  (the Yamaha monitor is the only source that can produce it), and
  "stream not found" is UNKNOWN, never proof of mislinking.
- Reads are `select`+`os.read` on the raw fd — never the buffered
  reader's `.read()`, which would block past any hope of timeout.
- The failure looked source-dependent to the user (YT Music worked,
  videos/flowtunes didn't) but was coincidental: the race outcome is
  decided per-spawn at audio-mode entry, so whatever was playing in
  the broken sessions took the blame.

## Spectrum responsiveness

- Consume complete stereo hops on the capture thread. Preserve partial
  frames across reads. The display loop can stall during external polls.
  `levels()` drains the peak latch once for both the pads and cassette.
- The three Hann windows share a 3200-point FFT grid. With separately
  rounded bins, rejecting leakage at both edges erased a 350 Hz tone.
  Keep the crossover, steady drone and missed-burst tests in
  tests/test_spectrum.py when changing band edges or time constants.
