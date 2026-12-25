# quant_pads

Turn a **Native Instruments Maschine MK2** into a
**Hyprland / Omarchy workspace controller**. A small Python daemon talks
to the controller over `hidraw` (no MIDI, no NI software, no
dependencies beyond the Python standard library) and maps its pads,
group buttons, jog wheel and encoders onto your desktop:

- the 8 **group buttons** select a monitor,
- the 16 **pads** show and drive that monitor's ten workspaces,
- the **jog wheel** cycles every open window and clicks to close —
  once nothing is left open, a click shuts the machine down,
- the **8 knobs** move windows, set volume and dim the unit,
- the **two LCDs** show system stats and a robot that tells you
  what your AI agents are doing,
- and `CONTROL` flips the whole unit into **Hypr Audio** mode —
  a parametric EQ on the knobs, a realtime spectrum on the pads, a
  cassette on the right screen and transport on the arrows and jog wheel.

Tested on Omarchy (Arch + Hyprland). The Hyprland glue lives in one
module, so porting to another compositor or binding different actions
is straightforward — see *Customization*.

Press **CONTROL** to cycle modes or **SHIFT + CONTROL** to go back.
Each 1.5-second transition shows the desktop robot for Control,
a stereo scope for Audio, a robot drummer for Jam or a grid tunnel for Games.
You can play or switch again immediately.

![Control, Audio, Jam and Games on the two MK2 screens](examples/modes.gif)

On startup or USB reconnect, falling bits reveal the robot while blue
lights run down the pads. Its visor scans, both eyes open, and a
shockwave starts the level meters and ripples across the pads before its
sunglasses drop into place. A pad, button or encoder takes over
immediately. On a normal service stop, the left screen types `LOGOUT`,
tears into `EXIT 0`, and the robot waves in its sunglasses. Both screens
dissolve back into rising bits, the sunglasses drop, and everything
shrinks to a dot. The controller clears the screens and LEDs and
switches off both backlights before closing the device.

![Startup and shutdown on both LCDs, alongside the 16 pads](examples/power.gif)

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
   [ .][ .][ .][DICT]        pad 16 = dictation / Enter

 PLAY button (transport)      -> media play/pause — MPRIS PlayPause on the
                                 active player. LED is green whenever a
                                 player exists (brighter while Playing);
                                 works in both modes and dims with the rest.

 Buttons above the screens    -> user-defined, see "Display buttons" below
   display1..display8 (left to right), bound in buttons.toml

 Enter button (nav cluster)   -> toggle fullscreen on the focused window (SUPER+F)
REC button                   -> click to start dictating, click again
                               to stop (toggle, no tap combos). Blinks
                               red while voxtype is listening — the
                               daemon polls `voxtype status` so a take
                               that ends on its own (max_duration_secs)
                               stops the blink

Erase button                 -> triple-press: unload every loaded ollama
                                model, then `deepseek stop` — a graceful
                                VRAM sweep; confirmed by one orange
                                all-pads flash (erase's led is white-only)

 CONTROL button               -> cycle modes forward: Control -> Audio
                                 -> Jam (see "Hypr Audio mode" below);
                                 SHIFT+CONTROL cycles backward

 Jog wheel                    -> cycles every app: monitors A->H,
                                 workspaces ascending inside each, windows
                                 left->right inside each ws. Guest
                                 workspaces (kept on a host monitor after
                                 theirs was unplugged) sort under the host;
                                 scratchpad apps ride at the tail.
                                 Press = close focused window,
                                 auto-advance to the next app.
                                 With no windows left anywhere, press
                                 powers the machine off (omarchy
                                 system shutdown — safe, no UI apps
                                 remain to lose)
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
| 16 | tap | nothing — while recording: stop dictating |
| 16 | double-tap | send Enter (`wtype -k Return`) — while recording: stop, then Enter once the transcript lands |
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
| (pad 16) | dark at rest · green flash on Enter · blinking red while dictating |

## Screens

[Preview the two LCDs in all four modes](examples/screens.png)

- **Control, left LCD** — CPU and RAM stay at the top. With one to four
  GPUs, each row shows activity and used/total graphics memory. With five
  to eight, the meters split into two columns. Larger sets page every four
  seconds. The VRAM percentage covers all reporting cards on every page.
  Memory uses MiB (M) and GiB (G). With one or no GPU readings, you also
  get network and disk rates. Their bars scale to recent peaks.
- **Right LCD** — the robot types while an agent works and raises its
  hands when the workspace returns to idle. Its eyes follow the MK2
  controls you touch. The visor can show binary rain, a shell prompt or
  a moving waveform. Every agent has its own headgear, ears and lines:
  a turning starburst for Claude, a prompt and brace ears for Codex, a
  bolt and chip pins for OpenCode, twin stars for Gemini and a hard hat
  for Devin. Cursor, Aider, Amp, Goose, Ollama, ChatGPT, Perplexity,
  Copilot and Grok have theirs too. Any other agent gets the original
  robot. The rotating captions are just for fun.
  A single agent gets a status, name and caption, with a timer next to
  WORKING. The final time stays up for a moment on READY. Pauses of up to
  five seconds count as the same stretch of work, and an agent that was
  already busy when quant-pads started is timed from there. Multiple
  agents share the space as a list, and the robot becomes each one in turn
  with its name highlighted. Other workspaces show window titles. An empty
  one shows a terminal with the workspace number, time, date and ISO week.
  The line under the time fills up once a minute.

![MK2 agent display animation](examples/agent.gif)

- **Info mode** — hold `SHIFT` to peek. NI-style
  help layout: boxed captions for the 4 display buttons across the top
  (derived from each binding's command, or an explicit `label` field in
  buttons.toml), the pad pictogram + icon cheat-sheet between solid
  dividers, and knob captions along the bottom under each knob.

## Hypr Audio mode

`CONTROL` cycles the modes forward: **Hypr Control** (the workspace
controller above — the default) → **Hypr Audio** (media center) →
**Jam** (the drum machine) → **Games** → back; `SHIFT`+`CONTROL` walks the
same cycle backward — one press back out of a mode you overshot.
Any mode can be unplugged from the cycle —
see `modes.toml` below. On each switch the screens clear, the left LCD
shows the mode name and the right plays a short animation (~1.5s).

- **Left LCD** — the current track, artist, album, play/pause state
  and playback times. Long titles and credits page every two seconds. The active player is the one
  actually feeding audio — a live stream beats a bare `Playing`
  claim (a muted tab can report Playing while silent), the last
  source to go live wins, and the target sticks while paused, so
  screens, pads and transport always describe the same source.
- **Right LCD** — the cassette starts on A. The reels turn while the
  player has an uncorked audio stream, including during quiet passages.
  The tape winds onto the right reel and never wraps mid-song. The
  side flips once after two polls confirm a different playing source or
  a different title on the same source. Pause, seek, and late artist or
  duration updates leave the side alone. Four meters between the reels
  follow the same spectrum bands as the pads.
- **Pads** — the four columns show sub-bass (30–125 Hz), bass
  (125–350 Hz), mids (350 Hz–2.5 kHz) and highs (2.5–8 kHz), left
  to right. The high column also listens for shimmer at 8–16 kHz.
  Only that upper octave unlocks its fourth pad. Each column keeps
  its own color, and the leading pad changes brightness between rows.
  A sustained note holds the meter up. A new hit can jump above it,
  even when other notes in the same band are fading.
- **Knobs 1-7** — 7 EQ bands of an 8-band parametric filter chain,
  ±12dB per band (60 / 170 / 400 / 1k / 2.5k / 6k / 12k Hz). Knob 8
  stays the global brightness/lock in every mode.
- **Jog wheel** — system volume; **press** toggles mute. Both go
  through `omarchy-audio-output-volume`, so they hit the real output
  sink (never the EQ node) and raise the Omarchy OSD — exactly like
  the keyboard's volume keys.
- **transport < >** and the **master < >** arrows under the jog —
  seek -/+5s (MPRIS `Seek`; if the player swallows it — Chromium
  does — the player gets `SetPosition`, then a `h`/`l` -/+10s key
  is sent straight to the YouTube window, no focus needed);
  **browse < >** — previous/next track.
- **SWING** — throws a party for the agents, see below. The button
  glimmers while it waits and shines while they dance.
- **Group buttons** — disabled.
- **display1..display8** — bound in
  `~/.config/quant_pads/audio_buttons.toml` — same file style as
  `buttons.toml` (`run`/`open`/`label` only), meant for media apps
  (e.g. YouTube Music, Flowtunes). They open on the active workspace.

`SHIFT` still peeks — in audio mode the cheat sheet shows the audio
button captions up top, the EQ band frequencies under each knob, and
the transport legend in the middle.

### The agent party

![Agents walk in, find the beat and dance across both screens](examples/party.gif)

Press **SWING** and the info and tape screens sink away. Agents walk in
from both sides, put on headphones, hold a hand to one ear and watch the
raw sound on their visors. Once the tracker finds the beat, the tempo
appears on their faces and they start to dance, small nods first.

- They all hit the beat, but not in unison. Most go deep on the kick, some
  live on the upbeat, one waits for the snare and one takes it easy at half
  speed. More bass means deeper moves.
- Each agent is a character with its own faces, its own way of moving and a
  favorite place in the beat. Codex thinks in prompts, Copilot scans the
  room, Goose whistles.
- They are robots. Heads are rigid boxes that travel, slide and rise on a
  telescopic neck. Servos move fast, then stand still, which also keeps
  the LCD sharp. Eyes, hands and gadgets do the expressing.
- When the bass leaves, everybody sinks lower and lower. On the first kick
  back the whole floor bursts up and bounces while it rains bits. A short
  break ends in one deep slam.
- Guests come in one by one until there are six, and nobody has to push
  past anybody. Everyone picks their own step: live coding, patching a
  modular synth, soldering, watching the bass on an oscilloscope, pushing
  up the glasses, a Vulcan salute, the Robot, a piston neck, air drums. The
  energy of the track decides which. Music without a beat makes them float.
- They glance at each other, answer glances and wave at newcomers. One of
  them runs the decks. Every half a minute or so somebody takes a break for
  10 to 30 seconds. The others spread out and make room again later.
- They talk like geeks. One says `ping`, a neighbor answers `pong` on the
  next kick.
- Every half a minute or so something happens: a d20 flies over both screens
  from hand to hand, somebody solves a magic cube or plays Pong, two of them
  high-five on the snare, one explains a bug to a rubber duck, has too much
  coffee, crashes and reboots, or buffers.
- In silence they wait for the next track. They rub their hands, stand on
  tiptoes and drum their fingers while the DJ digs through the crate and
  holds up a record. The first sound makes them jump.

Press **SWING** again and they walk off as the normal screens rise back.
Switching modes ends the party at once. Pads, EQ, volume and transport
keep working. Finding the beat needs NumPy.

### How the EQ works

On first entry the mode spawns `pipewire -c
~/.config/quant_pads/eq-filter-chain.conf` — a dedicated filter-chain
daemon, so the main PipeWire instance is never restarted. It registers
`effect_input.qp_eq` as a sink pinned to your real output. While the
mode is active it becomes the session default so audio flows through
the EQ (flat at 0dB); leaving the mode hands the default back to your
hardware sink — a daemon restart or crash never steals routing.
There is only one volume: `omarchy-audio-output-sink` resolves
`effect_input.* -> effect_output.* ->` the physical sink, so volume
keys and the jog write hardware loudness while the EQ input stays
pinned at 100% — a stray write landing on it gets forwarded to the
hardware sink and reset. Knobs write `eq_band_N:Gain` via
`pw-cli set-param`. The daemon is
intentionally left running so the EQ node survives a quant-pads
restart; killing the unit (or logging out) removes it.

The analyzer reads stereo audio from the hardware output monitor
after EQ. It measures each channel separately so stereo effects survive.
With NumPy, overlapping windows analyze the lows over 64 ms, mids over
32 ms and highs over 16 ms. Every 8 ms the analyzer updates the levels
and saves brief peaks for the next pad and LCD refresh. Without NumPy,
the fallback uses a single 32 ms window with a 16 ms step.

The mode lives in
`audio.py` + `mpris.py` + `spectrum.py` + `eq.py` (plus `party.py`,
`moves.py`, `stage.py` and `groove.py` for SWING), kept separable from
the workspace controller.

## Jam mode

Jam starts on **A · ACOUSTIC**. Pad 13 uses a Paiste 18" Innovations
medium crash from the [Salamander Drumkit](THIRD_PARTY_NOTICES.md#salamander-drumkit--cc-by-sa-30).
Two alternating takes per dynamic layer keep repeated rock accents varied.
The remaining pads use recordings from the
[Versilian Community Sample Library](https://github.com/sgossner/VCSL).
The acoustic and hand percussion kits use recorded instruments throughout.
Electronic kits layer recorded attacks with synthesized bass, snare and effects.
The banks load before playback and work offline. Hold **SHIFT** for the control guide.

| Group | Sound | Try this |
|---|---|---|
| A · ACOUSTIC | Recorded bass drum, snare, toms, independent crash and ride | Add quiet ghost notes from the top right even in FixVel. |
| B · TECHNO-9 | Hard 909 kick, short bright hats, driven snare | Alternate kicks with both hands, then roll down to the sub. |
| C · BOX-8 | Sustained analog bass, recorded cowbell, layered handclap | Play the four descending toms into the kick. |
| D · BOOM BAP | Saturated, filtered skins and a short dark hat | Drop the sub just after a ghost snare. |
| E · PERCUSSION | Cajón bass, quinto slap, short and long shakers | Alternate open hand drums with the slap and clave. |
| F · ELECTRO | Swept kick, bright snare, FM fills | Answer the cowbell with a descending electronic fill. |
| G · HOUSE | Round kick, spread clap stack and long open hat | Play four kicks per bar, open hats between kicks, stack on 2 and 4. |
| H · TOYBOX | Eight marimba notes over kick, pop, tick and ding | Climb the C major pentatonic scale from the right of row two. |

The two lower rows mirror each other. Read from the top of the MK2 down.

```
accent    accent    accent    accent
fill      fill      fill      fill
open      closed    snare     kick
kick      snare     closed    open
```

Alternate pads 2 and 7 for a snare roll, or 3 and 6 for closed hats.
Each stroke rings independently in both velocity modes. Closed hats,
repeated hits and held pads leave earlier strokes ringing. Knob edits stay independent per pad. Groups
E and H substitute equivalent percussion articulations in those slots.

The fixed core follows [The Quest for Groove](https://questforgroove.com/basic-finger-drumming-technique-pad-layout/).
The mirrored row is our adaptation for two-handed playing. Voicing references
include [Roland on 808 and 909 design](https://articles.roland.com/designing-custom-drums-for-roland-clouds-tr-909-and-tr-808/),
[Native Instruments on boom bap](https://blog.native-instruments.com/6-iconic-sounds-of-the-90s/)
and [Meinl on hand technique](https://meinlpercussion.com/content/percussion/service/downloads/catalog-archive/catalogs/2020_MPE_Catalog.pdf#page=141).

- Press **PLAY** to pause or resume your backing track in Jam. The green
  LED stays bright during playback, dims on pause and flashes on a
  press. Drums keep working either way.
- Jam starts in **DynVel** with **PAD MODE** unlit. Try a snare roll from a
  whisper to a full accent. Each hit responds continuously to how far
  the pad moves above your resting finger (75%) and how fast the
  pressure rises (25%). On instruments with soft and hard recordings,
  the two blend as you play harder. Light strokes also sound darker.
- A struck pad flashes white and cools through the kit color. It lights
  within about 4 ms, ahead of the screens.
- The strike keeps its original timestamp. At roughly 750 reports per
  second, the renderer can use one more pressure reading in the first
  2 ms. If that reading is late, the original hit still plays. Pressure
  after the attack doesn't raise the volume of a ringing sound.
- Press **PAD MODE** to enable **FixVel**. The button lights up, strike
  level stays fixed. Press again for DynVel.

- Jam ignores small knob movements. Turn continuously to adjust a
  setting. After 180 ms at rest, any partial step is discarded. The
  jog wheel keeps its usual sensitivity.
- **Hit a pad, press screen button 7, then turn knob 7** to balance
  that pad against the kit. The lit button means pad gain. Each step
  is 0.5 dB from −60 to +12 dB. Return to 0 dB for the preset level.
  Changes apply to new hits and leave ringing sounds alone. Press 7
  again for master drive into the soft clipper (the startup setting).
- **Button 8 pins the last pad** for editing. While it's lit, play
  the rest of the kit freely. Press again to follow the latest hit.
  The pin follows the same physical position across kit changes.
- **Knobs 1–6** adjust tune, decay, attack, snappy/noise, drive and
  pan where supported. **Buttons 1–6** each reset the corresponding
  knob's edit on the selected pad. Edits including gain are independent
  per kit and physical pad, even for mirrored sounds. They last until
  the service restarts. The jog controls system volume and knob 8 dims
  and locks the unit.
- **Tap ERASE twice within two seconds** to restore the current kit.
  The first tap lights ERASE and shows the kit letter. The second
  restores all 16 pads, including tuning, pan and gain. To cancel,
  let the light go out. Switching kits or editing a pad cancels too.
  Other kits, master drive, velocity mode and pinning stay as they were.
- **Left LCD** shows the kit, velocity mode, knob 7 mode and pad map.
  Squares grow with the strike. Below are the last voice, its gain and
  a velocity meter.
  Turning a knob briefly shows the parameter and value. Hold **SHIFT**
  for a quick guide across both screens. The top labels show what
  pressing each button does. The bottom labels show what each knob
  currently adjusts.
  **Right LCD** — a phosphor-persistence
  oscilloscope of the master bus with auto-gain (you *see* the kick
  waveform you just struck) plus a stereo peak strip.

Jam mixes each hit into the first available audio block after rendering.
It checks how much audio is waiting in the pipe every 64 frames and
refills when the buffer runs low. Above 32 simultaneous voices, the
oldest fades out over 4 ms. A tanh soft clipper protects the master bus. Output is a streaming WAV pipe into `pw-cat`, which
requantizes the PipeWire graph to 64 frames while jamming and restores
it when you leave the mode.

Tuning lives in `~/.config/quant_pads/jam.toml` — velocity capture
style (`slope` uses the pressure blend, `peak` keeps the legacy response),
the full-force slope reference, the velocity
curve gamma, master drive, and a `debug_velocity` flag that logs every
hit's measured slope so you can calibrate the feel to your fingers.

The mode lives in `jam.py` + `engine.py` + `synth.py` + `kits.py` and
needs numpy — the project's single dependency, justified by mixing
headroom. If numpy is missing the mode simply drops out of the cycle.

## Games mode

![MK2 setup and live screens for all four games](examples/games.png)

The fourth mode turns the controller into a **party-console**: the
pads are the board, the group buttons are the game shelf, the screens
are the manual. Curated over crowded — eight slots maximum, and a
game only earns its slot by making great use of the hardware.

- **Group buttons A–H — the game shelf.** One game per slot, its
  signature color burning in the LED; empty slots stay dark and inert
  rather than filler. Slot **A is MEMORY**: the classic concentration
  game — 16 face-down pads hide 8 color pairs, pick two, a match
  scores and you go again, a miss shows both for a memorization beat
  and passes the turn. Slot **B is GOPHER**: whack-a-mole with a cast —
  lazy greens (1pt), fast blues (2pt), a rare flashing gold (5pt) and
  red bombs (−2) that punish indiscriminate mashing. 45 escalating
  seconds per player; hit any pad to take the hot seat. Slot **F is
  4X4 TIC-TAC-TOE**: continuous territory skirmish for 2–4 — marks in
  your color, three in a row scores and VANISHES, so blocking is
  never permanent and the skill is fork-building; one placement
  completing two lines scores both. First to the target wins — knob 1
  tunes it in setup (1–99, default 5). Empty pads breathe faintly in
  the current player's color: the board itself tells you whose turn
  it is. **The deadlock law**: a full board with nothing mid-vanish
  unlocks OVERWRITE — steal any pad with your color; opponent pads
  shimmer, yours burn steady. Scoring frees cells, so the next player
  is automatically back to empty-only rules. (Exhaustively verified:
  only 18 deadlock boards exist in 2-player, and every steal in them
  scores — the steal is always the kill move.)
- **E · SHIPS** is a two-player naval duel. Each captain hides two
  ships and gets one sonar scan.
- **PLAY has one meaning everywhere**: in setup it starts the game;
  mid-game or at the score sheet it returns to player selection.
  A rematch is PLAY, PLAY — the count is re-confirmed every round,
  which matches party reality. ENTER and the jog click duplicate it.
- **Turn the jog wheel** to choose 1–4 players in setup (2–4 for
  Tic-Tac-Toe, exactly 2 for SHIPS). During a game, turning
  the jog adjusts system volume at the same sensitivity as Audio and Jam.
  Clicking the jog still acts like PLAY.
- **During play** the robot on the left calls the next move. The right
  screen highlights the active player and tracks progress and scores.
  Memory names the exposed color and counts attempts, so solo players
  can try to beat their last run. Gopher shows consecutive successful
  whacks until you hit a bomb or empty pad. Tic-Tac-Toe calls out
  scoring lines, forks and when to steal. Tied leaders share the
  highlight on the final scoreboard.
- **Hold SHIFT** for controls only. It never reveals hidden pads.
- **Sound** uses the Jam engine. Listen for rising chimes on a match,
  a falling pair on a miss, and different sounds for green, blue and
  gold gophers. Games also work silently without numpy.

### SHIPS · Group E

Press **PLAY**. The robot closes its eyes and asks the other player to look away. Use the
lit keys above the right screen for the actions shown directly below them.
Player 1 owns the **orange** fleet and player 2 owns the **cyan** fleet.
Both boards use dark blue water.

1. Tap a blue pad to preview a two-pad ship. Turn **knob 1**
   left for horizontal or right for vertical. Tap again anywhere to move
   the preview. At an edge it extends back onto the board. Red means overlap.
2. Press **PLACE**, then position the second ship. **UNDO** brings the first
   ship back for editing. **LOCK** saves both ships and clears the pads to
   blue. Player 2 can place ships immediately after Player 1 locks.
3. After the second **LOCK**, both players can watch. Press **READY** once
   to start the battle. Player 1 fires first.
   At the start of each turn, two ships circle the pads in the enemy color
   and fade into your firing history. Their path gives away no positions.
   Player 1 hunts cyan ships and player 2 hunts orange ships.
4. For an optional sonar scan, turn **knob 5** to frame a 2×2 area.
   The question marks and brighter blue pads show all untried squares
   in that area. Press **PING** above the right screen once per player
   per match. You still get to shoot.
   - **ECHO** means at least one unhit ship section was there when you
     scanned. **NO ECHO** means there were none. The result stays fixed.
   - Sonar needs at least two untried pads in the area so it can't
     pinpoint a lone target. Choose another area if needed.
5. Tap a blue pad to fire. A hit blinks between the enemy color and red.
   Hit the other half to sink the ship. Both halves stay lit
   in the ship’s own color.
   Every hit earns another shot. A grey miss automatically passes the turn.
   Repeated shots don't count. Sink both ships to win.

## How it works

```
src/quant_pads/
  maschine.py  hidraw driver: report parsing, LED/LCD writes, feature reports
  hypr.py      Hyprland queries, dispatches and events over its sockets
  lcd.py       1bpp framebuffer + PSF font loading + canvas primitives
  stats.py     /proc + NVML/amdgpu system sampling
  usage.py     per-workspace process-tree CPU/io metering
  mpris.py     media players over gdbus: metadata, status, transport
  spectrum.py  stereo monitor capture, spectrum and pad envelopes
  eq.py        filter-chain EQ daemon: provisioning + band gains
  audio.py     Hypr Audio mode: handlers, screens, spectrum pads
  groove.py    beat tracking on the live spectrum
  party.py     SWING: the cast, the direction and the painting
  moves.py     dance steps as functions of the beat
  stage.py     cached sprites on one canvas across both LCDs
  synth.py     Jam sample playback and synthesis (numpy)
  engine.py    Jam mixer: voice stealing, pw-cat stream
  kits.py      the eight kit definitions as data
  jam.py       Jam mode: velocity capture, screens
  jobs.py      background lanes for slow helpers (volume, media, EQ)
  clock.py     epoch time that ignores system clock changes
  app.py       state machine: polls Hyprland, classifies workspaces,
               renders LEDs/screens, handles all input gestures
```

Two loops: a reader thread dispatches HID events (`on_pad`, `on_button`,
`on_encoder`) and the main loop polls Hyprland every 0.5 s and repaints
LEDs/screens every 0.1 s. Everything spawned (terminals, dictation,
Enter) goes through `hl.exec_cmd` in the compositor's context so it
survives daemon restarts.

### Agent activity detection

A workspace counts as an *agent workspace* when a window class, a
browser tab title's site brand (the outer ` - ` title segments — chat
titles merely mentioning an agent don't count) or a process in its tree
matches `agent_comms`/`agent_classes`. A `--app` browser window
(`chrome-<host>` class) identifies itself by host via
`browser_agent_hosts` — the most reliable signal of all, immune to
window titles.

The pad turns red when **any** agent on the workspace is working. It
returns to blue when all are idle. The robot uses the same decision.

- **Codex** follows turn starts, completions and interruptions in the
  session files held open by each process. One running turn keeps the
  pad red through quiet thinking and tool calls. Each poll checks for
  appended events, caching only offsets, sizes and activity flags.
- **OpenCode** uses busy and idle timestamps for sessions matching
  the process working directory. If OpenCode marks a session suspended
  during startup, a new assistant reply after that marker confirms work.
  Two instances in the same directory
  can share a status. Older databases use recent unfinished assistant
  messages and tools. Abandoned OpenCode work and silent Codex turns
  expire after 30 minutes without updates.
- **Devin** checks session locks, unanswered prompts, unfinished tools
  and recent streaming activity. Devin and older OpenCode sessions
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

## Setup

### Requirements

- a **Maschine MK2** (USB id `17cc:1140`), **Python ≥ 3.11**, **Hyprland**
  with Omarchy's Lua API (`hyprctl repl`). Python dependencies: **numpy**,
  for Jam's synthesis — everything else is standard-library only
  (and without numpy the drum machine simply drops out of the mode
  cycle).
- External tools, used per feature (a missing one only disables its
  feature — the rest keeps working):

  | Tool | Needed for |
  |---|---|
  | `hyprctl` | fallback when Hyprland's socket is unreachable |
  | `wpctl` | EQ default-sink routing |
  | `omarchy-audio-output-volume` | volume/mute + OSD (keyboard path) |
  | `wtype` | dictation Enter, YouTube seek keys |
  | `gdbus`, `busctl` | media play/pause (MPRIS), suspend watch |
  | `parec`, `pactl` | spectrum capture, sink resolution (audio mode) |
  | `pw-cat` | Jam audio output |
  | `pipewire`, `pw-cli`, `pw-dump` | audio-mode EQ daemon + band gains |
  | `omarchy-launch-terminal` / `-browser` / `-files` | pad gestures, example button |
  | `omarchy-dictation` | pad 16 push-to-talk |
  | `nvidia-smi` | NVIDIA GPU stats, normally read through its NVML library (AMD GPUs use sysfs) |

### Install

```bash
git clone <this repo> && cd quant_pads

uv sync                        # or: python -m venv .venv && .venv/bin/pip install .
uv run quant-pads --selftest   # cycle LEDs, print raw events — verify hardware
```

For a permanent install on PATH (what the systemd unit below expects):

```bash
uv tool install .              # or: pipx install .
```

### Device permission

The daemon needs read/write access to the controller's `/dev/hidrawN`
node. A ready udev rule is shipped — it grants the logged-in user access:

```bash
sudo cp examples/99-maschine-mk2.rules /etc/udev/rules.d/
sudo udevadm control --reload && sudo udevadm trigger
```

Replug the controller once, then `uv run quant-pads` (or `--selftest`)
should find it. A "permission denied" message after this means the rule
didn't apply — check `udevadm info -a /dev/hidrawN` shows the 17cc:1140
ids.

### Configure (optional)

```bash
mkdir -p ~/.config/quant_pads
cp examples/buttons.toml ~/.config/quant_pads/   # display-button bindings
cp examples/config.toml  ~/.config/quant_pads/   # tunables (all optional)
cp examples/audio_buttons.toml ~/.config/quant_pads/   # audio-mode buttons
```

Both files are re-read live — no restart on edits. Without
`buttons.toml` the 8 display buttons are simply unbound; everything else
works.

### Run

```bash
uv run quant-pads              # foreground (Ctrl-C stops cleanly)
```

As a systemd user service — a ready unit is shipped:

```bash
cp examples/quant-pads.service ~/.config/systemd/user/
# edit ExecStart inside if the binary isn't at ~/.local/bin/quant-pads
systemctl --user daemon-reload
systemctl --user enable --now quant-pads
journalctl --user -u quant-pads -f   # watch decisions/actions
```

## Customization

### Let your agent do it

Paste this to your agent:

```
Tweak quant_pads — a daemon that maps a Maschine MK2 controller onto
Hyprland/Omarchy:
1. Read README.md, especially "How it works": stdlib-only Python, one
   module per concern; every Hyprland call is isolated in
   src/quant_pads/hypr.py.
2. Hard rules: Python ≥3.11, standard library ONLY — do not add
   dependencies. Match the existing style (compact, sparse comments).
3. Verify with `python -m unittest discover -s tests` (unittest — no
   pytest); `uv run quant-pads --selftest` exercises the hardware.
4. It usually runs as the quant-pads systemd user service and does NOT
   reload itself — apply code changes with
   `systemctl --user restart quant-pads`, then watch decisions in
   `journalctl --user -u quant-pads -f`.
5. User knobs: ~/.config/quant_pads/config.toml overrides any key in
   DEFAULTS (src/quant_pads/app.py); display buttons come from
   buttons.toml / audio_buttons.toml (templates in examples/).
6. Ask me what I want changed — pads, knobs, screens, buttons, agent
   detection — then implement it and verify on the real unit.
```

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
| `label` | peek-screen caption (else derived from the command) |
| `open` | command that opens the UI (shell-expanded — `$(...)` works for tokens) |
| `serve` | server command, started only when `port` isn't accepting |
| `port` | TCP port that marks the server as up |
| `wait_s` | max wait for the port after `serve` (default 20) |

Press semantics: `run` fires; else if `port` is up → `open`; else
`serve` and `open` once the port comes up. LED: bright flash on press,
blink while a server is starting, dim while its port is up.

### Unplugging modes — modes.toml

Don't care for a mode? `~/.config/quant_pads/modes.toml` removes it
from the `CONTROL` cycle entirely — as if it doesn't exist:

```toml
[modes]
control = true
audio = true
jam = false        # no drum machine — CONTROL toggles control/audio
```

Missing file or missing keys mean *enabled*; at least one mode always
survives no matter what the file says. Takes effect on the next
daemon start.

### Config file

`~/.config/quant_pads/config.toml` overrides any key in `DEFAULTS`
(`src/quant_pads/app.py`):

```toml
poll_interval = 0.5
agent_busy_cpu = 8.0        # %cpu that marks an agent active
agent_io_bps = 800.0        # smoothed agent io B/s
agent_io_clip = 1000.0      # per-poll io clamp (burst protection)
agent_pty_bps = 400.0       # terminal pty traffic = animating TUI
agent_log_secs = 10.0       # log freshness window

agent_comms = ["devin", "opencode", "claude", "..."]
agent_classes = ["devin", "opencode"]     # window classes
browser_classes = ["chrome", "firefox", "..."]
terminal_classes = ["foot", "alacritty", "..."]

[agent_log_dirs]
claude = "~/.claude/projects/*/*.jsonl"
codex = "~/.codex/log/codex-tui.log"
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
