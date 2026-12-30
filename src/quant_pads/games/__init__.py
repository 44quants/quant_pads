# Copyright (C) 2026 Krzysztof Suchcicki
# SPDX-License-Identifier: AGPL-3.0-or-later

"""Games — the party mode: hardware games on the pads, as independent
of the Hyprland machinery as Jam is.

The shell owns the frame: group buttons pick the game (one per slot,
quality over quantity — empty slots stay dark and inert rather than
filler), PLAY starts and resets, jog enters the player count with
jog-click/ENTER as confirm. The screens show the host and scores.
The games themselves are small state machines behind a
narrow interface (start/on_pad/tick/pad_color/phase/cue) — adding one is
a new module plus one registry line, no shell surgery.
"""

import math
import threading
import time

from .. import clock, console, hypr, lcd, robot, ui
from . import deep_signal, gopher, memory, tictactoe

try:                                # sound is a bonus, not a requirement:
    from .. import engine, synth    # no numpy -> silent games, not dead ones
except Exception:                   # pragma: no cover
    engine = synth = None

# slot A..H -> (game class, signature group color). Empty slots don't
# exist here at all — the shell treats them as unpopulated.
QUIT_SECS = 2.5         # a second press within this time ends a running game
GAMES = {
    0: (memory.MemoryGame, (150, 0, 180)),     # A: memory — purple
    1: (gopher.GopherGame, (0, 60, 200)),      # B: gopher — dark blue
    4: (deep_signal.DeepSignal, (0, 155, 255)),  # E: SHIPS
    5: (tictactoe.TicTacToeGame, (230, 90, 0)),  # F: tic-tac-toe — orange
}


class GamesMode:
    def __init__(self, dev, font_s, font):
        self._lock = threading.Lock()  # serialize HID actions with timed events
        self.dev = dev
        self.font_s = font_s
        self.font = font
        self._slot = 0                    # selected group slot
        self._players = 2                 # jog-entered, remembered per session
        self._target = tictactoe.TARGET_DEFAULT  # knob-1, games that want it
        self._level = gopher.LEVEL_DEFAULT       # the same knob, games with LEVELS
        self._state = "setup"             # setup | running | over
        self._game = None                 # live instance while running/over
        self._vol_steps = 0
        self._press_flash = 0.0           # PLAY press feedback
        self._quit = ("", 0.0)            # key that asked to quit, and until when
        self._entered_at = 0.0
        self._engine = engine.Engine() if engine is not None else None

    # -- lifecycle ---------------------------------------------------------------

    def enter(self) -> None:
        self._entered_at = clock.now()
        if self._engine is not None:
            self._engine.start()

    def exit(self) -> None:
        with self._lock:
            self._vol_steps = 0
            self._quit = ("", 0.0)
        if self._engine is not None:
            self._engine.stop()

    # -- helpers -------------------------------------------------------------------

    def _game_cls(self):
        entry = GAMES.get(self._slot)
        return entry[0] if entry else None

    def _new_game(self):
        cls = self._game_cls()
        if cls is None:
            return None
        g = cls()
        if getattr(cls, "WANTS_TARGET", False):
            g.start(self._players, target=self._target)
        elif hasattr(cls, "LEVELS"):
            g.start(self._players, level=self._level)
        else:
            g.start(self._players)
        return g

    def _start(self) -> None:
        g = self._new_game()
        if g is None:
            return
        self._game = g
        self._state = "running"
        self._quit = ("", 0.0)
        self._sound(g.SOUNDS.get("start", []))

    def _sound(self, notes) -> None:
        """notes: (voice, pitch, velocity, delay_s). Scheduled through
        the engine's frame-accurate `when`, so an arpeggio is one
        call and never blocks the input thread."""
        eng = self._engine
        if eng is None or synth is None:
            return
        now = time.monotonic()
        for voice, pitch, vel, delay in notes:
            fn = getattr(synth, voice)
            # the toybox voices speak `pitch`, the drum voices speak
            # `tune` — passing pitch to a tune-only voice lands in its
            # **_ swallow and is SILENTLY IGNORED: the ascending score
            # chirp and the fork peal collapsed to one pitch (measured
            # spectrally: ratio 1.00 vs the intended 1.58)
            kw = self._pitch_kw(voice, fn)
            eng.trigger(lambda v, fn=fn, p=pitch, kw=kw: fn(v, **{kw: p}),
                        vel, 0, 0, 0.5, when=now + delay)

    _KW_CACHE: dict = {}

    @classmethod
    def _pitch_kw(cls, voice: str, fn) -> str:
        if voice not in cls._KW_CACHE:
            import inspect
            params = inspect.signature(fn).parameters
            cls._KW_CACHE[voice] = "pitch" if "pitch" in params else "tune"
        return cls._KW_CACHE[voice]

    # -- input -------------------------------------------------------------------

    def on_pad(self, idx: int, down: bool, pressure: float) -> None:
        with self._lock:
            if not down or self._state != "running" or self._game is None:
                return
            self._quit = ("", 0.0)
            self._game.on_pad(idx)
            self._drain_events()

    def _sure(self, name: str) -> bool:
        """The jog is the volume knob during a game, so it gets bumped.
        Ending a game takes the same key twice."""
        if self._state != "running":
            return True
        key, until = self._quit
        now = time.monotonic()
        if key == name and now < until:
            self._quit = ("", 0.0)
            return True
        self._quit = name, now + QUIT_SECS
        return False

    def on_button(self, name: str, down: bool) -> None:
        with self._lock:
            if not down:
                return
            if self._state == "running" and name.startswith("display"):
                if hasattr(self._game, "on_button"):
                    self._game.on_button(name)
                    self._drain_events()
                return
            if name.startswith("group_"):
                gi = ord(name[-1].lower()) - ord("a")
                if gi in GAMES and self._sure(name):
                    self._slot = gi
                    # mid-game switch abandons without ceremony — the
                    # group buttons ARE the game picker, hesitation
                    # would be worse; setup state shows the new rules
                    self._state = "setup"
                    self._game = None
                    # the count belongs to the NEW game's range now:
                    # memory's solo round must not haunt tic-tac-toe
                    cls = GAMES[gi][0]
                    lo = getattr(cls, "PLAYERS_MIN", 1)
                    hi = getattr(cls, "PLAYERS_MAX", 4)
                    self._players = min(hi, max(lo, self._players))
                return
            if name in ("play", "enter", "main") and self._sure(name):
                # one uniform meaning everywhere: in setup, start the game;
                # mid-game or at the score sheet, go BACK to player
                # selection — parties change size between rounds, so the
                # count is re-confirmed every time. Rematch is PLAY, PLAY.
                if name == "play":
                    self._press_flash = time.monotonic()
                if self._state == "setup":
                    self._start()
                else:
                    self._state = "setup"
                    self._game = None

    def on_encoder(self, idx: int, delta: int) -> None:
        with self._lock:
            if self._state == "running":
                if idx == 0:
                    self._vol_steps += delta  # 1% per click, as in Audio and Jam
                elif hasattr(self._game, "on_encoder"):
                    self._game.on_encoder(idx, delta)
                return
        if idx == 0:
            # player count is jog-entered whenever no game is in
            # motion — clamped to what the selected game can host
            cls = self._game_cls()
            lo = getattr(cls, "PLAYERS_MIN", 1) if cls else 1
            hi = getattr(cls, "PLAYERS_MAX", 4) if cls else 4
            self._players = min(hi, max(lo, self._players + delta))
        elif idx == 1:
            cls = self._game_cls()
            if cls is not None and getattr(cls, "WANTS_TARGET", False):
                self._target = max(tictactoe.TARGET_MIN,
                                   min(tictactoe.TARGET_MAX,
                                       self._target + delta))
            elif hasattr(cls, "LEVELS"):
                self._level = max(0, min(len(cls.LEVELS) - 1, self._level + delta))

    # -- frame -------------------------------------------------------------------

    def tick(self, now: float) -> None:
        with self._lock:
            if self._game is not None:
                self._game.tick(time.monotonic())
                self._drain_events()
                if self._state == "running" and self._game.over:
                    self._state = "over"
            volume, self._vol_steps = self._vol_steps, 0
        if volume:
            hypr.nudge_volume(volume)

    def _drain_events(self) -> None:
        """Games append event names; the shell swaps the list out
        atomically (input thread vs main loop) and maps through the
        game's own SOUNDS table — sound is the game's design, the
        shell is just the amplifier."""
        game = self._game
        if game is None or not getattr(game, "events", None):
            return
        events, game.events = game.events, []
        for ev in events:
            self._sound(game.SOUNDS.get(ev, []))

    # -- LEDs -------------------------------------------------------------------

    def update_pads(self) -> None:
        mono = time.monotonic()
        game = self._game
        for i in range(16):
            if game is not None:
                self.dev.set_pad_rgb(i, *game.pad_color(i, mono))
            else:
                # clean dark board in setup — the palette parade was
                # tried and rejected on hardware: too bright, and a
                # game board should look like one only once it is
                self.dev.set_pad_rgb(i, 0, 0, 0)

    def _breath(self) -> float:
        """0..1 sine, shared by PLAY and the selected group so the two
        breathe as one — the hardware truth is that PLAY is a fixed-
        green single-color LED (only pads and groups are RGB), so the
        game's color can never come FROM the button; it comes from
        synchrony instead."""
        return 0.5 + 0.5 * math.sin(time.monotonic() * 3.0)

    def update_groups(self) -> None:
        # the breathing pair — selected group + PLAY in synchrony —
        # means "PLAY is the way forward from here": true in setup,
        # true again at the score sheet. Mid-game the group burns
        # steady: nothing to start, PLAY only abandons.
        breathing = self._state in ("setup", "over")
        breath = self._breath() if breathing else 0.0
        for gi in range(8):
            if gi in GAMES:
                c = GAMES[gi][1]
                if gi == self._slot:
                    dim = (0.35 + 0.65 * breath) if breathing else 1.0
                else:
                    dim = 0.15
                self.dev.set_group_rgb(gi, *(x * dim for x in c))
            else:
                self.dev.set_group_rgb(gi, 0, 0, 0)

    def _display_actions(self):
        game = self._game
        if self._state == "running" and hasattr(game, "controls"):
            return game.controls()
        return "", ""

    def update_buttons(self) -> None:
        # PLAY is THE action here: it breathes in phase with the
        # selected group's color wherever pressing it moves the party
        # forward — setup AND the score sheet (synchrony IS the color
        # coding; the LED itself is fixed green hardware). Dim mid-game
        # where it only abandons back to setup, flash on press
        mono = time.monotonic()
        if mono - self._press_flash < 0.25:
            led = 127
        elif self._state in ("setup", "over"):
            led = 30 + int(60 * self._breath())
        else:
            led = 12
        self.dev.set_button_led("play", led)
        # transport/display LEDs belong to other modes — jam's lesson:
        # whatever they last lit stays frozen unless we darken it
        for name in ("rec", "erase", "restart", "grid"):
            self.dev.set_button_led(name, 0)
        left, right = self._display_actions()
        self.dev.set_button_led("transport_right", 0)
        for i in range(1, 9):
            lit = (i == 5 and left) or (i == 8 and right)
            self.dev.set_button_led(f"display{i}", 100 if lit else 0)

    # -- screens ------------------------------------------------------------------

    def _draw_panel(self, game, c, half):
        if game.over or not hasattr(game, "draw_panel"):
            return False
        with self._lock:
            return game.draw_panel(c, half, self.font_s, self.font)

    def _host(self, c, t, gesture=""):
        mode = gesture if gesture in ("active", "relief") else "idle"
        robot.draw(c, mode, t, gesture, t % 1, 3, gaze_y=2 if gesture == "look" else 0)

    def draw_left(self, c: lcd.Canvas, t: float) -> None:
        self._draw_left(c, t)
        key, until = self._quit
        if self._state == "running" and time.monotonic() < until:
            key = {"main": "JOG"}.get(key, key.replace("_", " ").upper())
            c.fill_rect(0, 45, 256, 19, False)
            ui.badge(c, 4, 49, 248, f"{key} again ends the game", self.font_s)

    def _draw_left(self, c: lcd.Canvas, t: float) -> None:
        cls = self._game_cls()
        f = self.font_s
        game = self._game
        if game is None or self._state == "setup":
            ui.header(c, f, f"{chr(65+self._slot)}  {cls.name}", "RULES")
            console.stamp(c, 205, 13, cls.ICON)
            for i, line in enumerate(cls.rules):
                ui.label(c, 4, 14 + i*10, 198, line, f)
            return

        if self._draw_panel(game, c, 0):
            return
        if game.over:
            title = game.name
            action = game.phase()[0] if game.players > 1 else "Round complete!"
            hint = "PLAY for setup"
            gesture = "shades" if t % 4 < 1 else "relief"
        else:
            with self._lock:
                cue = game.cue(time.monotonic())
            title = f"PLAYER {game.current + 1}"
            action, hint, gesture = cue.action, cue.hint, cue.gesture
        self._host(c, t, gesture)
        ui.badge(c, 96, 3, 158, title, f)
        ui.label(c, 96, 22, 158, action, self.font, "center")
        ui.label(c, 96, 47, 158, hint, f, "center")

    def draw_right(self, c: lcd.Canvas, t: float) -> None:
        cls = self._game_cls()
        f = self.font_s
        game = self._game
        if self._state == "setup" or game is None:
            self._host(c, t, "wink" if t % 4 < 0.5 else "")
            ui.label(c, 96, 2, 158, "A B E F   Game", f, "center")
            fixed = getattr(cls, "PLAYERS_MIN", 1) == getattr(cls, "PLAYERS_MAX", 4)
            count = f"{cls.PLAYERS_MIN} players only" if fixed else f"JOG   Players  {self._players}"
            ui.label(c, 96, 16, 158, count, f, "center")
            if getattr(cls, "WANTS_TARGET", False):
                detail = f"KNOB 1  Win at {self._target}"
                ui.label(c, 96, 30, 158, detail, f, "center")
            elif hasattr(cls, "LEVELS"):
                detail = f"KNOB 1  {cls.LEVELS[self._level]}"
                ui.label(c, 96, 30, 158, detail, f, "center")
            else:
                for i in range(4):
                    x = 119 + 30*i
                    if i < (cls.PLAYERS_MIN if fixed else self._players):
                        c.fill_rect(x, 30, 20, 10)
                        for dx in (4, 13):
                            c.fill_rect(x+dx, 33, 3, 4, False)
                    else:
                        c.frame_rect(x, 30, 20, 10)
            ui.badge(c, 96, 49, 158, "PLAY / ENTER  Go", f)
            return

        if self._draw_panel(game, c, 1):
            return
        if game.over:
            for x in (10, 238):
                console.stamp(c, x, 6, robot.STAR)
            final = getattr(game, "summary", "FINAL SCORES")
            ui.label(c, 24, 2, 208, final, self.font, "center")
            c.fill_rect(4, 23, 248, 1)
        else:
            with self._lock:
                cue = game.cue(time.monotonic())
            ui.label(c, 2, 0, 252, cue.headline, self.font, "center")
            ui.meter(c, 4, 19, 248, 6, cue.progress)
        width = 256//len(game.scores)
        for i, score in enumerate(game.scores):
            x = i*width
            marked = score == max(game.scores) if game.over else i == game.current
            if marked:
                ui.badge(c, x+3, 30, width-6, f"P{i+1}", f)
            else:
                ui.label(c, x, 32, width, f"P{i+1}", f, "center")
            ui.label(c, x, 46, width, str(score), self.font, "center")

    def draw_info(self, c: lcd.Canvas, half: int) -> None:
        """Controls only. Never expose a memory board through SHIFT."""
        ui.header(c, self.font_s, "GAMES", "CONTROLS" if half == 0 else "SETUP")
        knob = "Level" if hasattr(self._game_cls(), "LEVELS") else "4x4 win target"
        rows = ([("PADS", "Play"), ("PLAY", "Start, 2x ends"), ("ENTER", "Same as PLAY"),
                 ("STEP", "Next, SHIFT: back"), ("CONTROL", "Hypr Control")]
                if half == 0 else
                [("A B E F", "Pick a game"), ("JOG", "Players / start"),
                 ("KNOB 1", knob), ("KNOB 8", "Dim / lock")])
        if not half and self._state == "running":
            rows[2] = ("JOG", "System volume")    # a sixth row would overlap
        if half and hasattr(self._game_cls(), "controls"):
            rows = [("KNOB 1", "Ship direction"), ("KNOB 5", "Aim sonar"),
                    ("KEY 5", "Undo / ping"), ("KEY 8", "Ready / confirm"),
                    ("PADS", "Place / fire")]
        ui.keys(c, self.font_s, rows)
