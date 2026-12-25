# Notes: Games mode

The contract between the shell and a game. Read before changing
anything in `games/`.

## Shell contract and traps

- Memory and Tic-Tac-Toe ignore a second pad within 150 ms, so one hand
  smacking two pads counts once. It is `self.chord_lock`. Tests that play
  instant sequences set it to zero. Gopher has none by design, whacking
  with two hands is skill there.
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
- Gopher levels: on Normal at most 3 gophers are up and one spawns every
  0.45 s at best, so a fast player waits for the game. Pace is the first
  lever, not lifetime. Lifetimes stop at `MIN_LIFE_S`, and bombs keep
  their full life on every level, because a short-lived bomb is easier.
- Games can carry `WANTS_TARGET` (knob-1 setup tuning, shell passes
  `target=` at start) and `PLAYERS_MIN/MAX` (jog clamps to what the
  game can host — tic-tac-toe is 2-4, solo is meaningless).
- Tic-tac-toe's turn indication lives ON THE BOARD: empty pads
  breathe faintly in the current player's color. A screen flash per
  placement would be pure noise — every placement passes the turn.
  Design affordances must match event frequency.
- The engine's pan runs from 0 (left) to 1 (right). Games once passed 0.0
  for the middle and played every sound in the left ear only.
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
