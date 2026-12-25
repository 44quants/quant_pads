# Working notes for agents

Project facts and hard-won findings that are NOT obvious from the
code. Read before implementing features; update when something new
bites.

## Workflow

- Tests: `uv run python -m unittest discover -s tests`
- **NEVER pipe the test run into tail/grep inside an && chain** —
  `cmd | tail -1 && next` takes the exit code of TAIL (always 0),
  not the tests. Broken tests shipped once exactly this way (22
  failures pushed). Run the suite unpiped, or check output text.
- Chord lockout (150ms) guards ttt/memory against two-pads-one-hand
  smacks. It is `self.chord_lock` — instance-tunable because test
  choreography legitimately plays instant sequences; factories zero
  it and chord tests restore it explicitly. Gopher is exempt by
  design: two-handed whacking is skill there.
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

## Jam (the drum machine)

Architecture and traps, in decreasing order of pain caused:

### Output path
- `pw-cat --playback --latency 64 -` fed a streaming WAV (header lengths
  maxed — libsndfile then streams indefinitely) is the output. `--latency`
  REQUANTIZES THE WHOLE PIPEWIRE GRAPH while the stream lives (measured
  1024→64 frames) and restores it on close. Other audio (mpv etc.) copes
  fine, but know that jamming affects the graph globally.
- The Yamaha accepts quantum 64. Use FIONREAD to check the actual
  pw-cat pipe backlog. PREFILL alone did not constrain it (6 blocks
  median, up to 11 measured). Cap at three blocks and write a second
  block on empty. A cap without refill caused repeated PipeWire errors.
- The always-uncorked drum stream needs node.name=quant-pads.drums
  and the matching exclusion in mpris._sink_inputs or PLAY can
  select the drums instead of the backing track.
- The mix loop paces writes against `time.monotonic()` and keeps the
  pipe nearly empty. `_restart_stream()` must NOT spawn a new mix
  thread (it's called from inside the loop) — reopen the process only.

### Synthesis — do not regress the measurements
- Voices are validated against simonklee.dk/synth/drums/ (measured
  TR-808 service-manual data). The exact targets are in synth.py
  docstrings. Key numbers: kick sigh is only 5-16% (NOT a dramatic
  dive) leaking over ~1s; first half-cycle doubled for 4ms (the knock);
  snare networks 238/476Hz with taus 27/19ms; clap = 3 retriggers 11ms
  apart dying in 6ms + room tail tau 52ms; rimshot stops within 10ms;
  claves 2500Hz tau 13ms; toms sigh 5-20% by velocity, tau≈8000/f.
- "Falls to a tenth in X ms" in the references is -20dB time —
  tau = X/2.3, NOT X. (This mistake was made once already.)
- Voices render as arrays at trigger time — there is NO realtime
  synthesis. Consequences: aftertouch pitch bend is impossible within
  this architecture (don't promise it).
- `_norm()` bakes velocity into peak level; the engine ALSO applies
  v**1.5 gain. The double application is deliberate (wide dynamic
  range) — think twice before "fixing" it.

### Velocity capture (jam.py)
- Pads stream 12-bit pressure ~750/s. A strike is ballistic: the rise
  rate out of zero over the first ~2-4ms measures force. `slope_ref` in
  jam.toml is the pressure/sec for full force — calibrated on synthetic
  curves only; `debug_velocity = true` logs every hit's slope to the
  journal for real-finger calibration. `velocity_mode = "peak"` is the
  safe fallback (fires at threshold, costs the peak window).
- Retrigger guard 35ms caps intentional roll speed but kills membrane
  bounce doubles.
- TIME DOMAINS: `time.monotonic()` everywhere in jam/engine internals;
  the app's main loop passes epoch `time.time()` into tick(). Mixing
  them silently corrupts expiry logic (this bug shipped once).

### Threading
- The HID reader queues hits. A separate render worker resolves
  pressure and synthesizes outside the lock. Jam mixes ready hits at
  the first available frame. Games keep PIPELINE_DELAY for sequencing.
- The mode switch worker exists because enter/exit can block ~1s
  (spectrum thread join) and running that on the HID reader eats pad
  presses. Jam's engine.start() is fast but goes through the same path.

### Config surface
- ~/.config/quant_pads/jam.toml — velocity_mode/slope_ref/vel_gamma/
  master/debug_velocity. modes.toml [modes] control/audio/jam booleans
  filter the CONTROL cycle (restart to apply). At least one mode
  always survives. numpy missing → jam drops out by itself.

## LCD text rendering (lcd.py)

- The font is whatever console font load_font() finds (here:
  lat4-16, PSF2, 256 glyphs, 8x16). Titles arrive in full Unicode —
  the resolution chain in Font.glyph() is: exact unicode-table match,
  ASCII translation of typographic punctuation (_PUNCT) and
  undecomposable letters (_LETTERS — ł is the one Polish letter with
  no canonical decomposition), NFKD base stripping, then '?'. Every
  stage is load-bearing: curly apostrophes/dashes have NO glyph in
  latin console fonts (the "I?m 22 years old" regression), while
  é/ą/curly-dquotes DO and must render exactly.
- PSF2 unicode tables concatenate alternative codepoints per glyph
  without separators (space+nbsp+em-spaces share one entry); base+
  combining fragments map ONLY their NFC-composed char — reverse-
  mapping the bare base letter would accent every plain 'e'.
  tests/test_lcd.py has both traps.
- text() NFC-normalizes and expands (… ß æ) string-wise before
  per-glyph lookup. Never index glyphs by bare ord() — legacy direct
  indexing exists only for table-less fonts.

- Measure dynamic strings after `lcd.display_text()` expansion. Seven
  8px letters with 1px spacing occupy 62px of a 64px control column.
  `tests/test_screens.py` checks occupied text cells, including spaces.
- Control reserves the top 12 pixels for CPU/RAM. Page only GPU readings
  beyond eight devices. VRAM is weighted across all reporting devices.
- Jam packs a 224px scope in the first 28 bytes of each 32-byte LCD row.
  Reserve the remaining four bytes for the stereo peak meters.

## Games mode — shell contract and traps

- The shell (`games/__init__.py`) owns the frame; a game
  (`games/memory.py` …) is a state machine behind
  `start(players)/on_pad/tick/pad_color/phase/over` — hardware-free
  and fully unit-testable. New games: one module + one GAMES line.
- **Sound is event-queue driven**: games append names to
  `self.events` and own a `SOUNDS` table (event -> notes); the shell
  swap-drains the queue in on_pad AND tick (input-thread latency for
  hit feedback) and plays what it finds — never hardcode per-game
  sound logic in the shell. `on_pad` also returns the event name as
  a convenience for tests, but the queue is the sound path.
  Tick-driven events (countdown beeps, round whistles) only exist
  because of the queue — don't bypass it.
- Games carry `ICON` (pixel rows) standing right-center of the
  rules card; rules text must fit LEFT of it (~20 chars at font_s).
  Use native 50x50 rows in games/icons.py with bold silhouettes
  and simple cutouts. Keep Memory face-free. The user rejected the
  profile head even after the expression was softened.
- The setup pad board stays DARK always — the palette parade
  (dimmed pair colors on the pads in setup) was rejected on
  hardware as too bright. Don't resurrect it; a board looks like
  a game board only once the game runs.
- Time domains: memory internals are `time.monotonic()`; the shell's
  tick ignores the epoch param it receives and passes monotonic —
  same lesson as jam.
- The SHIFT peek must NEVER reveal game state — controls only, or
  the peek is a cheat sheet.
- Sound rides the jam engine (engine.start/stop in enter/exit);
  numpy missing → engine None → silent games, never dead ones. Game
  sounds are scheduled via trigger's `when` — arpeggios cost one
  input-thread call, never block.
- Rejected presses are silent BY DESIGN: a locked pad (reveal
  window, already-matched) must not reward button-mashing with
  sound — feedback would train exactly the wrong behavior.
- Empty group slots are dark AND inert — the registry has no entry,
  so the button can't even select them. Curation over quantity is
  the product decision; don't fill slots with filler.
- Gopher timing is injectable (`clock=` constructor param) — timing
  IS the game, tests drive the clock rather than sleep. New games
  with time-critical logic should follow this pattern, not memory's
  direct time.monotonic() calls.
- Games can carry `WANTS_TARGET` (knob-1 setup tuning, shell passes
  `target=` at start) and `PLAYERS_MIN/MAX` (jog clamps to what the
  game can host — tic-tac-toe is 2-4, solo is meaningless).
- Tic-tac-toe's turn indication lives ON THE BOARD: empty pads
  breathe faintly in the current player's color. A screen flash per
  placement would be pure noise — every placement passes the turn.
  Design affordances must match event frequency.
- **Synth voices speak two dialects**: the toybox (blip/zap) takes
  `pitch=`, the 808 drums (cowbell/rimshot/...) take `tune=`. Passing
  pitch to a drum voice lands in its `**_` swallow and is SILENTLY
  ignored — the fork peal collapsed to one pitch and only the user's
  ear caught it. The shell routes via inspect (games/_pitch_kw).
  Spectral proof pattern: zero-crossing rate ratio over ~20 averaged
  renders (random per-render phases defeat array comparison).
- The overwrite rule is DERIVED per turn (`overwrite_mode()`), never
  latched: full board + nothing mid-vanish. Scoring always frees
  cells, so normal rules restore themselves — there is no mode flag
  to corrupt. Exhaustively proven (2^16 scan): exactly 18 deadlock
  boards exist in 2-player and EVERY opponent-pad steal in them
  scores; non-scoring steals only exist with 3+ players. Fixtures
  DL2/DL3 in tests are canonical deadlocks — the line-freeness test
  guards them.

## Responsiveness (measured 2026-12)

- Control went from 14.5% to 5.7% of a core at twice the refresh rate.
  Hyprland is polled in one batch over its socket (0.2 ms against 11 ms
  for four hyprctl processes) and NVML replaced nvidia-smi (0.4 ms
  against 40 ms). The desktop is polled only in Control.
- **Nothing that spawns a process belongs in `_frame()` or a HID
  callback.** Submit it to a lane in jobs.py. One lane keeps order, and
  a waiting job under the same key is replaced by the newer one.
- `_wake` paints early after input or a desktop event. In Jam,
  `send_display` asks `urgent_pads` between LCD strips, so a strike lights
  its pad in about 2 ms (4 ms worst) instead of 30 (100 worst).
- Audio, Jam, Games and splashes run at FRAME = 36 ms. A 40 s Jam soak on
  the real MK2 kept 748 input reports/s with a 3.4 ms longest gap. Repeat
  that soak before raising the report rate.
- hyprctl's repl discards io.write and answers "ok" to a chunk without a
  value. Only `return` can report failure. The old check never failed,
  so shortcuts sent to missing windows counted as delivered.
- A Hyprland request whose reply is lost must not be repeated through
  hyprctl. It could close a second window.
- Use `clock.now()` for app timers and `time.time()` only against file
  dates and database rows. NTP steps used to freeze gestures.
- Tests that press PLAY, skip or turn volume must mock `app.jobs.submit`.
  A real lane toggled the desktop's actual player from the test suite.

## Jam trigger logic — invariants that look optional but aren't

The velocity/re-arm machine in jam.py (`on_pressure`) rests on
non-obvious interactions. All of these have regression tests in
tests/test_jam.py — if you change the logic, extend the strike
simulator tests, don't just eyeball it:

- **Re-arm is dynamic and resting-aware**: pressure must fall most of
  the way back toward a TRACKING baseline (EMA tau ~300ms) — never
  near-zero: a resting finger reads 0.03-0.05 forever, a firm lean
  0.2-0.3+, and any fixed or peak-only threshold eventually sits
  below the baseline and kills the pad after one hit. There is also
  a stability re-arm: pressure inside a ±0.03 band for 120ms IS a
  rest whatever its level.
- **The rise floor is load-bearing**: noise wobble on a resting finger
  is ±0.01-0.02 and the stability re-arm would machine-gun phantom
  taps without it — strikes require ≥0.045 total displacement from
  the dip. Real ghost notes displace far more; noise never does.
- **Firing requires rise evidence**: the dynamic re-arm can trigger
  inside the strike's own falling tail — without the dip-walk gate
  (`base_p >= p` => not a strike) the tail machine-guns re-fires all
  the way down. The gate must run BEFORE `fired_at`/`armed` are
  consumed, or phantom edges poison the 35ms retrigger guard.
- **Slope is measured from the dip, not from zero** — a resting
  baseline must not dilute velocity, and the dip-walk tolerates 0.02
  of sensor jitter before concluding the dip is behind us.
- Sparse-history benefit-of-doubt (a strike whose rise vanished into
  a report gap) assumes a fast strike over one report period. Dense
  history with no rise is always a falling tail: never fire.
- RETRIG_S=35ms is the membrane-bounce guard; it also caps true
  double-stroke speed.
- **The FixVel trigger is a redesign proven against 230 real hits —
  every piece of it is a measured bug fix, do not regress:**
  - The edge references the rate-capped smoothed pressure
    (smooth + STRIKE_P). The cap (5/s) follows muscle-speed rest
    changes but can never chase a strike's 100+/s rise — an
    uncapped fast tracker chases small presses just enough to EAT
    them; a slow one machine-guns its whole convergence window.
    Never reference the running noise minimum (noise dips drag the
    edge down and noise pops re-fire it) or a slow EMA unaided.
  - The smooth update must happen at on_pressure ENTRY, before the
    re-arm early-return — same bug class as the _prev_p lesson.
  - Stability detection must compare SMOOTHED pressure: raw ±0.02
    sensor noise spans 0.04 peak-to-peak, wider than any useful
    band — raw comparison never proves stability in real noise, so
    the baseline snap never fires.
  - The speed-gate slope measurement must be STATELESS: a fixed
    4ms window. The dip-walk overextends into the noise floor and
    measures presses-from-rest attenuated enough to die to the
    gate; a tracked breakout timestamp goes stale exactly in
    convergence windows. Over 4ms noise can fake at most ~10/s
    (its whole amplitude is 0.04), real contact is always faster.
  - FIXVEL_MIN_SLOPE 20/s sits in the measured gap: echo hits
    cluster 3-19/s, intentional presses populate 40+ (journal
    histogram). Config key fixvel_min_slope. Sparse in-window
    history gets benefit-of-doubt (a fast strike by construction).
- Keep PLAY steady in Jam. Pulsing it updates the entire 0x81 group
  report alongside 0x80 pad fades. With live LCDs and mpv we measured
  a 5.1 s MK2 input stall while the mixer stayed at 750 blocks/s.
  A mock device misses this. Check live input report gaps while the
  pad and group LEDs are both in use. Control keeps its pulse.
- **Crosstalk suppression is ratio-based, never a floor** (XTALK_MS/
  XTALK_RATIO in jam.py): board shake edges within milliseconds of
  the strike that caused it, at a fraction of its force. Intentional
  simultaneous hits (kick+hat, snare+crash — groove constants, the
  user warned explicitly) differ far less in force and MUST survive.
  A suppression that eats real doubles is worse than the phantom.
  Every suppression is logged (`jam xtalk:`) with both slopes and
  dt — that stream is the calibration data for tuning the constants.
  Sparse-history strikes use the pressure change over 1.5ms —
  a zero slope makes the hardest hits invisible as references.
- Test-choreography trap: simultaneous-pad scenarios must interleave
  the pressure feeds in lockstep; sequential feeding inflates the
  inter-fire interval past the xtalk window and tests nothing.

## Pad modes (FixVel/DynVel)

- FixVel is edge-triggered at st.smooth+STRIKE_P where
  smooth is the RATE-LIMITED tracker described in the trigger-logic
  section above — NOT the running pressure minimum and NOT the EMA
  baseline (both journal-verified machine-gun machines; an earlier
  revision of this paragraph recommended the minimum, which is the
  bug itself — noise dips drag it down and noise pops re-fire it).
  `_prev_p` updates at on_pressure ENTRY — the re-arm early-return
  otherwise eats reports and the edge detector goes blind (12/12
  rapid-fire tested this).
- Jam pads always ring independently in both modes. Keep group=-1 on
  all kits. Holds and repeated strikes must never mute a ringing voice.
  Games still uses grouped sounds. At the 32-voice limit, exclude voices
  already fading when counting how many more to fade.
- DynVel uses a continuous curve. Keep slope-based phantom rejection
  separate from the pressure curve. One accepted hit creates one
  _Strike. The renderer resolves velocity once for both the sample and
  the mixer. Only the next HID report within 2 ms may raise that velocity.
  Never wait on the HID or mixer thread. Some paired VCSL takes have
  unequal lengths (conga, quinto, tumba), so blend with zero extension.
- DynVel is the default. PAD MODE toggles FixVel, LED lit = FixVel. The button LED is
  single-color hardware — cyan is physically impossible.
- jam.toml keys: fixed_velocity, slope_ref, vel_gamma. The former
  layer_soft/mid/hard keys are ignored.

## Jam synthesis — naturalness architecture (post-808-realism round)

The kit realism rests on four pillars, all in synth.py — removing any
of them reverts to the "computer sound" the user complained about:

- **Round-robin variation**: `_vary(depth)` per hit — pitch ±~0.6%,
  decay ±~4.5% log-normal. Deterministic-per-velocity rendering is the
  machine-gun effect; depth is 0.45 for machine voices (808s really
  are tight), 1.0 for acoustic.
- **Membrane physics** (SoS Synth Secrets, Gordon Reid): acoustic
  kick/snare/toms use quasi-harmonic partials, DOUBLED low modes a
  few Hz apart (membrane-air coupling — the beat is the organic
  wobble), and pitch drop ∝ velocity² (tension ∝ displacement²).
  Snare velocity split is measured fact: soft = mode-dominated/tonal,
  hard = noise-dominated. The cables are impact chatter (`_rattle`),
  not smooth noise.
- **Recorded metals** use the bundled VCSL bank, preloaded at import.
  Keep both velocity takes of each plate the same length for blending.
  open0/1 are loose hats. Keep open2/3 dominant even at low velocity
  so a soft open hat still sustains.
- **Room baked at render time**: `_room_ir` + `roomify_attack` —
  convolution is linear so per-voice convolution IS the shared room;
  windowed to the first 150ms because room under a ring-out tail is
  inaudible but costs full-length FFTs. Zero realtime cost.

Render-time budget: PIPELINE_DELAY is 5.3ms and voices render
serially on one thread. All voices measured ≤5.6ms at default decay
(cymbal_acoustic worst); average density cost is a few percent of the
thread. `_fast_n` (5-smooth FFT sizes) is MANDATORY for any new
full-length FFT voice — an 11- or 101-factor size multiplies
transform cost several-fold (this mistake was made twice).

## Jam audio pipeline — hard-won invariants (do not regress)

- **The pacing loop must carry small negative delays, never re-anchor them.**
  python's `sleep(1.33ms)` overshoots 30-60µs every cycle. Re-anchoring on
  negative delay discards the overshoot debt → production runs ~1% slow →
  the pipe drains in ~20s of playing → chronic underrun starvation noise
  ("crackling that appears after seconds and never stops, resets on engine
  restart"). Verified correct: exactly 750.0 blocks/sec, stable occupancy.
- Verifying stream health: instrument `engine._proc.stdin.write` for rate
  (must be 750/sec) and reconstruct pipe occupancy from write timestamps.
  The mix data itself can be perfectly clean while delivery is broken —
  always check BOTH. `/tmp/qp_rec` at engine start records mix+telemetry.
- **No voice may end hot**: playback hard-stops at the buffer end, so a
  voice still ringing there clicks on EVERY hit — in a rhythmic sequence
  the clicks interleave between hits and read as crackle (the TECHNO-9
  kick crackle was exactly this: 8 of 19 voices ended at up to 5.7%
  amplitude). `_trim` in synth.py is the choke point every voice passes
  through and fades the final 15ms to zero — KitIntegrityTest.
  test_no_voice_ends_hot enforces it at 3 velocities. The companion
  lesson: buffer length must follow the decay tau (kick_909 had a fixed
  0.7s buffer against a ring that needs ~1.05s — sized like kick_808's
  now), or the fade amputates the sustain audibly.
- numpy releases the GIL; pure-python (font rendering, byte shuffling)
  does not. GIL-stress tests must use pure-python hogs or they prove nothing.
- **Phantom hits**: membrane bounce re-fires pads at low velocity mostly
  within ~70-150ms of the real strike (measured: 92% of vel<0.1 hits are
  inside that window). Suppressed via VEL_FLOOR + in-window BOUNCE_VEL.
  Ghost notes are core vocabulary — never suppress so hard they die.
- Velocity calibration lives in ~/.config/quant_pads/jam.toml:
  slope_ref 460 = measured from 5000+ real hits (p99≈500/s). With
  vel_gamma 0.6: soft~0.25, medium~0.5, hard~0.8 — 32% of hits pinned at
  max before calibration, which is why only two levels were feelable.

## Spectrum capture — the WirePlumber mislink race (fixed 2025-12)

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

## Acoustic room level

- Keep the room impulse response at unit energy. Peak normalization
  measured a norm of 8.67, making a 0.16 room send louder than the
  direct signal on broadband hits. The room is regenerated at startup.

## Jam performance layout

- Report indices 8–11 mirror 15–12. They share preset definitions but
  edits stay per physical pad.
- Check active PipeWire errors with `pw-top -b -n 3`. The first sample
  can show C with rate and quantum zero even during healthy playback.

## Jam startup crackle

- Splash scenes are written in beats (ten a second) and sampled at 24 fps.
  Poses take a fractional beat, so index tables with int(f) or `_between`.
- Test from the first frame with the splash and normal LCD rendering
  running alongside the mixer. An audio-only test missed this. The static
  logo used to cost 18 ms per frame and caused 20 ms delivery gaps.
  `splash.prepare()` now renders both LCDs for all four transitions once
  before playback. Index by elapsed time since the switch so rapid
  changes restart the animation. Keep Jam's thread switch interval below
  the 4 ms prefill. Restore it on exit or a failed start.

## Missed hits and duplicate strikes

- The HID decoder forwards only one zero at lift. After a zero followed
  by silence longer than the history window, discard stale rest pressure.
  A report gap during a hold is different. Use displacement from the last
  pressure, or DynVel can turn a resting finger into another strike.
- Only a sounded hit starts the 35 ms guard. A rejected first crossing can
  be followed by a much steeper rise. Reconsider for at most 4 ms with
  another 0.045 rise. Preserve the crosstalk threshold even if the
  neighboring hit ages out. Only a confirmed open hat following a kick
  uses the lower 0.16 ratio. Never queue a second hit after acceptance.

## EQ output routing

- QP EQ can be healthy and unmuted while sending audio to the wrong
  device. The long-lived daemon had target.object set to onboard IEC958
  even though the direct default was the MG-XU. Check the actual sink of
  effect_output.qp_eq via pactl sink-inputs and move only that stream.
  Match Pulse indices to pactl sinks, never to PipeWire node IDs.
- The app's mode worker serializes enter/exit. Keep EQ routing on it so
  an unfinished audio enter cannot change the default after exit.

## Fast CONTROL switching

- The HID reader counts every press. The mode worker owns the active
  lifecycle and rechecks the requested mode after teardown. Never replay
  a backlog of intermediate audio routes. Spectrum retry delays must
  use stop.wait() or every Audio exit pays a full second after parec dies.

## Pad balance

- Peak normalization alone left a 5 dB spread between full-strength kicks.
  Keep pad gains in kits.py and compare repeated takes using 400 ms of
  K-weighted audio after pan and the master tanh, including both hands.
  Ghost snares are deliberately quieter. Never normalize each live hit
  to a fixed loudness, as that would erase velocity dynamics.

## Control agent detection

- A single Codex PID can hold several rollout files open. Check all of
  them. Live headers can include an ordinal between timestamp and type.
  Item completion and tool output do not end a turn. Keep tests synthetic.
- OpenCode's shared database changes even when the visible session is
  idle. Prefer time_busy/time_idle in milliseconds by directory. Historical
  running tool rows can survive a completed session.
- Headless OpenCode can set time_suspended and time_busy to the same
  millisecond at launch, then update the session while both run and
  serve are quiet. Accept a tie only with later session progress.
  Interactive OpenCode also stamped suspension 1 ms AFTER busy, with
  the new assistant reply created 14 ms after suspension. Check the
  latest message by seq in that session. An older reply updated after
  suspension doesn't count. A subsequent idle still ends the turn.
- Difference CPU counters per PID before grouping. Summing lifetime
  counters first lets an exiting tool erase a sibling's current CPU.

## Work timer and clock panel

- Busy detection flickers. Of 65 journaled Claude pauses, 37 ended within
  5 s and only two more within 20 s. `activity.RESUME_SECS` bridges them,
  or the timer restarts mid-turn. Spans belong to an agent process, not to
  a workspace, and survive the other modes, where nothing is polled.
- The clock panel is the one place that shows `time.time()`. `clock.now()`
  ignores NTP corrections, so it would display a wrong time after boot.

## Hypr Audio cassette

- A skip can briefly pair the NEW title with the OLD artist even when
  both fields are populated. Confirm the source and normalized title
  across audible polls. Keep A/B independent of reel position.
- Select the player once per LCD poll. Several sink inputs can share
  an app name, so prefer the uncorked input for both media and PID.

## LCD delivery

- Each panel takes eight HID reports. Losing the final 0xE1 report
  leaves the bottom eight rows of the right LCD stale. This was
  reproduced by fault injection, not confirmed on the physical panel.
  A short write invalidates the whole cached frame. Even successful
  writes lack a panel acknowledgement, so repaint a settled screen
  once after 600 ms. Stagger the two repaints and keep the 33 ms cap.

- The journal recorded a 16 s input gap about 6 s after Jam → Games
  while the reader was still running. The cause remains unconfirmed.
  Pace writes across panel and LED boundaries. With 1 ms spacing,
  499 dual-panel frames plus all three LED reports per frame over 20 s
  had a maximum observed input gap of 1.91 ms. Pause writes after
  50 ms of silence and invalidate both panels and all LEDs on recovery.
  The farewell still needs writes after the reader stops.

## LCD visual style

- Keep the original binary robot arrival and hand wave on the right LCD,
  with QUANT PADS and EXIT 0 on the left. The arrival must not wink: the
  user asked for a cooler greeting. A visor scan opens both eyes, a ring
  starts the level meters, then sunglasses land and stay on.
- The farewell mirrors it: LOGOUT is typed and tears into EXIT 0 while
  the robot waves in its sunglasses, then both screens dissolve upwards
  into bits, the sunglasses fall, and the CRT collapses to a dot.
- Keep the robot on the Control splash and agent workspaces, including
  idle eye tracking. Jam pairs the current title with the original robot
  drummer on the right LCD during entry. The robot also hosts Games from setup through the
  final scores. Keep the grid tunnel for Games entry. Avoid captions suggesting
  a real Git operation. Keep hearts off both screens and pads, including
  negative space in game icons.
- The idle robot sits between controls 5 and 6 on the right LCD, over
  pad column 2. The jog, transport (including REC), groups and the whole
  SCENE–MUTE strip are to its left. Display buttons are above the eyes.
  Track PLAY before its early return in the button handler.

- Agents differ only by headgear, ears, helmet corners and lines, all in
  personas.py. Eyes, gestures and gaze stay shared so behavior is equal.
  Ten rows above the helmet and 42 px either side of center is the limit.
  Captions hold 17 cells. The splash, power and Games robots stay generic.

## Input and transport regression checks

- One HID report can contain both SHIFT and CONTROL, or a jog release
  and the last turn. Publish SHIFT before callbacks and process the turn
  before releasing the jog. Require a matching Control press. An empty
  cached client list can mean a failed poll. Only a fresh explicit []
  confirms shutdown. Always mock shutdown and close_active in tests.
- A disconnected MK2 loses release edges. Clear holds on unplug and
  invalidate the closed descriptor before retrying. Other threads can
  reuse its number while the device is absent.
- Consume a dictation hold once. Otherwise the recorder timeout becomes
  a new start on the next tick. A failed status poll is unknown. A result
  from an earlier take must never stop or submit a newer one.
- An absent stream PID and a failed mpv probe both produce None, which
  used to pass the equality check. Require a positive PID. Match IPC
  replies by request_id, since events can precede a split reply.

## Samples and strokes

- Equal peaks are not equal loudness. Alternating takes are matched in
  `_match_takes` at five points of the soft/hard blend. Do not compare
  only the ends, a closed hat was 2 dB off halfway.
- Peaky noise (hats, shaker, swish, tambourine) is leveled against the
  source's peak. Resampling moves the rendered peak on every hit.
- Machine layers can pin `take=0`. Tried and rejected for the rest:
  polarity alignment of layers and a soft-clipped 808 clap.
- `_touch` darkens light strokes and leaves full force untouched. It
  avoids np.convolve and np.linalg.norm because they wake the BLAS thread
  pool. That turned 1.5 ms renders into 15 ms ones.
- Shaker and swish have their slow swell cut at load. Keep new samples
  at half level within about 5 ms or they drag behind the pad.
- `_flash` holds (velocity, strike time). Never fade it in place: the
  display thread overwrote strikes landing at the same moment.
- The EQ daemon outlives the app. `_sync_gains` adopts its gains after an
  app restart and restores ours after a daemon restart.

## SWING, the agent party

- `groove.py` predicts the beat, dancers never react to it. `party.LEAD`
  covers display and capture lag. Tune only that if nods look late.
  Checked on 24 local tracks and synthetic loops from 76 to 174 BPM: the
  right tempo or its half, found in about 3 s.
- Three rules in the tracker are load-bearing: a better tempo must win
  for 3 s before it replaces the current one, an offbeat hat cannot turn
  the count around, and the count is held while the kick is away.
- The snare outvotes the kick on where the beat falls (`SNARE`). Pickup
  kicks and bass had two of the 24 tracks dancing half a beat off. Judge
  phase by where the snare lands, bass onsets are syncopated.
- `Spectrum.listener` gets the age of a hop, not a time. The capture
  thread uses time.monotonic() and the app uses clock.now(). An offline
  harness that patches both to the same value hides a mix-up.
- The HID thread only flips `Party.wanted` or drops the party. All cast
  changes happen in `frame()`. A mode switch calls `end_party()`.
- Sprites are rows of integers, rasterized once per pose. Both screens
  take about 0.6 ms a frame. Keep live drawing to `Stage.bar`.
- Hand shapes are finger bits. Never use f2, it is a middle finger.
- Keep confetti behind the dancers. In front it reads as broken pixels.
- The user asked for this balance: a full floor of six, few walks, one gag
  at a time about every half a minute, most of the attention on moving to
  the music. Silence means anticipation.
- Nobody walks over anybody. `Party.row` keeps the order from left to right,
  only its ends may leave, and newcomers join at an end while `_arrange`
  makes room. The booth follows the DJ. One change about every 30 s is what
  the user asked for. Shouting "wow" and "nice!" was rejected.
- Heads are rigid. The user rejected tilted and sheared heads, so `Stage.put`
  cannot bend a sprite. Express with eyes, mouth, hands, gadgets, sliding
  (`shift`) and the telescope (`neck`).
- `moves.nod` hits every beat, deeper on the kick, and stands still for half
  of the time. Two versions failed on the hardware: following each bass hit
  looked like spectrum bars and blurred, one nod per two beats looked like
  not dancing at all.
- In time, not in unison. `moves.FEELS` puts a dancer on the beat, the upbeat,
  the snare or half speed. At most `OFFBEAT` of them leave the downbeat, so
  the pulse of the floor stays clear. The DJ always keeps it.
- No clones. `moves.CHARACTER` gives every persona a quirk, a feel and faces,
  `_change_mood` never repeats a face on the floor. Any scene for the whole
  floor (drop, break) needs a variant per dancer. Steps set a face only when
  it belongs to the step (`ACTED`).
- The dancers are geeks: curious, focused, impressed. The user rejected
  angry or sly eyes, bared teeth, tongues, dabs and other kid-like gags.
  Lowered lids and zigzag mouths read as evil at this size.
- Fire the drop on the first kick back. Judging it by averages was half a
  second late. Confidence is held in a break, or a long one ended in a drop
  that nobody danced to. After 20 s it is no break, just quiet music.
