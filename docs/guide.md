# User guide

How every control behaves in the four modes. For installation see the
[README](../README.md), for config files see [configuration](configuration.md).

- [Modes](#modes)
- [Two or more controllers](#two-or-more-controllers)
- [Control mode](#control-mode)
- [Hypr Audio mode](#hypr-audio-mode) and [the agent party](#the-agent-party)
- [Jam mode](#jam-mode)
- [Games mode](#games-mode)

![The two LCDs in all four modes](../examples/screens.png)

## Modes

**CONTROL** opens Control mode from anywhere. **STEP** cycles Audio → Jam →
Games, and **SHIFT + STEP** goes back. From Control, STEP starts at Audio and
SHIFT + STEP at Games. Each switch plays a 1.5-second transition, but you can
already play or switch again. For Audio, Jam and Games the left LCD lists the
cycle and marks where you are. Modes you don't want can be
[removed from the cycle](configuration.md#modestoml-unplugging-modes).

These work the same in every mode:

| Control | Action |
|---|---|
| hold SHIFT | cheat sheet for the current mode on both LCDs |
| knob 8 | brightness of the LEDs and both screens. At 0% everything is off and the unit locks. Turning back lights it from the first step, but it ignores everything else until 100% |
| SHIFT + knob 7 / 8 | contrast / full brightness of this unit's screens, to match two units side by side |
| PLAY | play or pause media. In Games it starts and resets the game |

On startup or USB reconnect the robot arrives on the screens. Any pad,
button or encoder skips it. On a normal service stop it waves goodbye, then
the LEDs and backlights go off.

![Startup and shutdown on both LCDs, alongside the 16 pads](../examples/power.gif)

## Two or more controllers

Plug in another MK2 and it joins within a few seconds. Each one has its own
mode, screens, brightness and lock, so one can run Audio while the other
controls the desktop. Unplugged, it comes back in the mode it was in.

By default every controller in Control mode shows the focused monitor.
Hold a **group button A-H** for 2 s to pin one to that monitor: its pads,
workspace LEDs and right LCD no longer follow the focus. Hold the same button
again to unpin it. The right LCD counts down and confirms. While pinned, the
other group buttons are dark and only say how to unpin. If the monitor is
unplugged, they work until it is back. The pin is remembered per controller,
also after a restart.

A pinned controller works on its own monitor, wherever the focus is:

| Control | Pinned |
|---|---|
| jog wheel, turn | cycles through the windows of that monitor only, without the scratchpad |
| jog wheel, press | closes a window of that monitor only. If the focus is on another monitor and several windows are visible, the first press focuses one and says **Push to close it**, the second closes it |
| knob 7 | moves a window between the slots of that monitor |
| knob 6 | sends a window of that monitor to another one. Within 5 s, further turns move the same window on, or back |

They use the focused window. If the focus is on another monitor, they take the
one that had it last on the workspace you see, and the focus goes there.

| Shared by all | Separate |
|---|---|
| system volume, media, the EQ curve | mode, brightness, lock |
| dictation: any of them can stop a take | drum kits, volume edits and drive in Jam |
| the jog wheel's place in the row of windows | games and scores |
| the commands on the display buttons | the monitor it stays on |

## Control mode

### Pads

```
 [ 1][ 2][ 3][ 4]      1-10  workspaces of the focused monitor
 [ 5][ 6][ 7][ 8]      .     unused
 [ 9][10][ .][ .]      16    dictation and Enter
 [ .][ .][ .][16]
```

Control counts pads in reading order from the top left. The numbers printed
on the unit start at the bottom left instead, and the service log uses those.
Pad 16 here is printed 4.

| Pad | Gesture | Action |
|---|---|---|
| 1-10 | tap | focus that workspace |
| 1-10 | double-tap | open a terminal there |
| 1-10 | hold 600 ms | open a browser there |
| 16 | hold 350 ms | dictate until you let go |
| 16 | double-tap | press Enter |
| 16 | tap while recording | stop |
| 16 | double-tap while recording | stop, then press Enter once the transcript lands |

The highest priority wins. The focused workspace is brighter than the rest.

| Color | Meaning |
|---|---|
| red | an AI agent on that workspace is **working** |
| blue | an agent lives there, idle |
| yellow | a browser |
| purple | any other app |
| green | terminals only |
| near-dark | empty |
| pad 16 | dark at rest, blinks red while recording, flashes green on Enter |

How "working" is decided is described in
[architecture](architecture.md#agent-activity-detection).

### Buttons, wheel and knobs

The knobs feel the same in every mode. Only the distance counts, not the
speed. **Values** like volume, EQ and Jam sounds take about one full turn for
their whole range and ignore a light touch. Brightness takes less than half a
turn. **Choices** like a
slot, a monitor or a game setting take about a tenth of a turn each. The jog
wheel does one thing per click.

| Control | Action |
|---|---|
| group A-H, tap | focus a monitor when you let go, ordered top left to bottom right. The LED takes the highest-priority color on that monitor |
| group A-H, hold 2 s | [pin the controller](#two-or-more-controllers) to that monitor, or unpin it |
| display buttons 1-8 | your own commands or whole workspaces. Hold one for 2 s to [assign it](#a-workspace-on-a-button) |
| PLAY | play or pause the active player. Green while a player exists, brighter while it plays |
| REC | click to start dictating, click again to stop |
| ENTER (nav cluster) | toggle fullscreen on the focused window |
| ERASE three times | free VRAM: unload every ollama model, then run `deepseek stop`. The right LCD counts the presses and says when it is done |
| jog wheel, turn | cycle through all windows: monitor by monitor, workspace by workspace, left to right. Scratchpad windows come last |
| jog wheel, press | close the focused window and move to the next one. With no windows left anywhere it asks **POWER OFF?** A second press within 3 s shuts the machine down, anything else cancels |
| knob 1 | system volume |
| knob 2 | seek a YouTube video by 5 s per step. Only when its window is focused |
| knob 6 | move the focused window to another monitor. The right LCD shows which |
| knob 7 | move the focused window to another workspace slot. The right LCD shows which |

### A workspace on a button

Open the apps you want on one workspace, then hold a display button for two
seconds. Let go earlier to cancel. The left LCD lists what was found, and the
right one shows a keyboard:

| Control | Action |
|---|---|
| jog wheel | turn to a letter, push to pick it. The first letter replaces the suggested name |
| display buttons 5-8 | space, delete, cancel, save. The labels are right below them |
| ERASE, ENTER | delete, save |

A name has up to six characters and appears on the SHIFT screen. After a
minute without input, or when you switch modes, nothing is saved.

A press then opens everything on the workspace shown on the active monitor. If
it is empty, the windows also get their old places and sizes. If something is
already there, Hyprland arranges them as usual. If you leave the workspace while
they open, the rest opens without a layout.

| Window | What comes back |
|---|---|
| terminal | the same folder. An agent starts there as a new session, any other program that ran inside does not |
| app | a new window, without the documents or tabs |
| web app | the same site. If one of your buttons already knows its port, also its server and login |

![Assigning a button: the hold, the keyboard, removing the apps](../examples/assign.png)

Holding the button on an empty workspace offers to remove the apps. The command
that was there before comes back.

### Screens

Short messages appear at the bottom of the right LCD when a press can't do
anything, such as an unset display button or a seek without YouTube in
focus. While you dictate, `REC` and the time are shown there.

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
  When you switch to a workspace with one kind of agent, the caption first
  says what each of them is working on: the name of its session, or the project folder while it
  has none. This covers Claude Code, Codex, OpenCode and Devin.
  A single agent gets a status, name and caption, with a timer next to
  WORKING. The final time stays up for a moment on READY. Pauses of up to
  five seconds count as the same stretch of work. Claude Code, Codex,
  OpenCode and Devin are timed from your prompt. Any other agent that was
  already busy when quant-pads started is timed from there. Several
  agents get a row each. A solid bar with a timer means that agent works,
  IDLE means it is free. Up to three also show what they work on. The robot
  is one of those that work, and a small tail on the row says which. An agent
  that finishes says READY and celebrates, also while others go on. Other workspaces show window titles. An empty
  one shows a terminal with the workspace number, time, date and ISO week.
  The line under the time fills up once a minute.

![MK2 agent display animation](../examples/agent.gif)

- **Info mode** — hold `SHIFT` to peek. NI-style
  help layout: boxed captions for the 4 display buttons across the top
  (derived from each binding's command, or an explicit `label` field in
  buttons.toml), the pad pictogram + icon cheat-sheet between solid
  dividers, and knob captions along the bottom under each knob.

## Hypr Audio mode

- **Left LCD** — the current track, artist, album, play/pause state
  and playback times. Long titles and credits page every two seconds.
  The active player is the one actually feeding audio — a live stream beats a bare `Playing`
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
- **ERASE twice** within two seconds — sets the EQ back to flat.
- **Jog wheel** — system volume, 1% per click; **press** toggles mute. Both go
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

![Agents walk in, find the beat and dance across both screens](../examples/party.gif)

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

## Jam mode

Jam starts on **A · ACOUSTIC**. Pad numbers here are the ones printed on
the unit, so 1 is bottom left and 13 top left. Pad 13 uses a Paiste 18" Innovations
medium crash from the [Salamander Drumkit](../THIRD_PARTY_NOTICES.md#salamander-drumkit--cc-by-sa-30).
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
  setting. After 180 ms at rest, any partial step is discarded.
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

Velocity calibration and master drive live in
[`jam.toml`](configuration.md#jamtoml-velocity-and-drive). Jam needs NumPy.
Without it the mode drops out of the cycle.

## Games mode

![MK2 setup and live screens for all four games](../examples/games.png)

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
  seconds per player; hit any pad to take the hot seat. **Knob 1** picks
  the level in setup: *Normal*, *Hard* (the default) or *Wild*. Each step
  brings more gophers at once, shorter lives and more bombs. Slot **F is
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
  ships and gets one sonar scan. A [short video](../examples/deep-signal.mp4)
  shows a match.
- **PLAY has one meaning everywhere**: in setup it starts the game, at
  the score sheet it returns to player selection. Mid-game it asks first,
  and the same key within 2.5 seconds ends the game. So do the group
  buttons, and a pad press carries on playing.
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
