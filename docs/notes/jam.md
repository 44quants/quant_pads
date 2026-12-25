# Notes: Jam mode

Output, strike detection and sound. Read before changing `jam.py`,
`engine.py`, `synth.py` or `kits.py`. Most rules here are fixes for bugs
heard or measured on real hits, so extend the strike simulator in
`tests/test_jam.py` when you change one.

## Overview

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
- Pads stream 12-bit pressure ~750/s. A strike is ballistic, so the rise
  rate over the first ~2-4ms tells a hit from a lean. It decides whether
  a hit counts. Loudness is `_Strike.force`: 75% displacement above the
  resting finger, 25% rise rate.
- `slope_ref` in jam.toml is the pressure/sec for full force. The default
  of 230 comes from synthetic curves. 460 fits real fingers (see the
  calibration below). `debug_velocity = true` logs every hit's slope.
  `velocity_mode = "peak"` is the legacy response.
- Retrigger guard 35ms caps intentional roll speed but kills membrane
  bounce doubles.
- TIME DOMAINS: `time.monotonic()` everywhere in jam/engine internals;
  the app's main loop passes epoch `clock.now()` into tick(). Mixing
  them silently corrupts expiry logic (this bug shipped once).

### Threading
- The HID reader queues hits. A separate render worker resolves
  pressure and synthesizes outside the lock. Jam mixes ready hits at
  the first available frame. Games keep PIPELINE_DELAY for sequencing.
- The mode switch worker exists because enter/exit can block ~1s
  (spectrum thread join) and running that on the HID reader eats pad
  presses. Jam's engine.start() is fast but goes through the same path.

### Config surface
- Keys are listed in [configuration](../configuration.md). jam.toml is
  read once, at startup. numpy missing → jam drops out by itself.

## Audio pipeline invariants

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
- Velocity calibration belongs in ~/.config/quant_pads/jam.toml.
  slope_ref 460 was measured from 5000+ real hits (p99≈500/s). With
  vel_gamma 0.6: soft~0.25, medium~0.5, hard~0.8 — 32% of hits pinned at
  max before calibration, which is why only two levels were feelable.

## Startup crackle

- Splash scenes are written in beats (ten a second) and sampled at 24 fps.
  Poses take a fractional beat, so index tables with int(f)
  or interpolate between them, as `_stick` does.
- Test from the first frame with the splash and normal LCD rendering
  running alongside the mixer. An audio-only test missed this. The static
  logo used to cost 18 ms per frame and caused 20 ms delivery gaps.
  `splash.prepare()` now renders both LCDs for all four transitions once
  before playback. Index by elapsed time since the switch so rapid
  changes restart the animation. Keep Jam's thread switch interval below
  the 4 ms prefill. Restore it on exit or a failed start.

## Trigger logic: invariants that look optional but aren't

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
- The former layer_soft/mid/hard keys in jam.toml are ignored.

## Synthesis: what makes it sound natural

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

## Acoustic room level

- Keep the room impulse response at unit energy. Peak normalization
  measured a norm of 8.67, making a 0.16 room send louder than the
  direct signal on broadband hits. The room is regenerated at startup.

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

## Pad balance

- Peak normalization alone left a 5 dB spread between full-strength kicks.
  Keep pad gains in kits.py and compare repeated takes using 400 ms of
  K-weighted audio after pan and the master tanh, including both hands.
  Ghost snares are deliberately quieter. Never normalize each live hit
  to a fixed loudness, as that would erase velocity dynamics.

## Performance layout

- Report indices 8–11 mirror 15–12. They share preset definitions but
  edits stay per physical pad.
- Check active PipeWire errors with `pw-top -b -n 3`. The first sample
  can show C with rate and quantum zero even during healthy playback.
- pw-cat has died now and then for an unknown reason, 7 times in a week in
  December 2026. The stream is back in 0.2 s. The log line carries the exit
  status and pw-cat's last words, so read them before guessing.
