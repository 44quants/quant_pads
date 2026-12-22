# Copyright (C) 2025 Krzysztof Suchcicki
# SPDX-License-Identifier: GPL-3.0-or-later

"""Games — the party mode: hardware games on the pads, as independent
of the Hyprland machinery as Jam is.

The shell owns the frame: group buttons pick the game (one per slot,
quality over quantity — empty slots stay dark and inert rather than
filler), PLAY starts and resets, jog enters the player count with
jog-click/ENTER as confirm, left screen rules and right screen the
live phase. The games themselves are small state machines behind a
narrow interface (start/on_pad/tick/pad_color/phase) — adding one is
a new module plus one registry line, no shell surgery.
"""

import math
import time

from .. import lcd, robot, ui
from . import gopher, memory, tictactoe

try:                                # sound is a bonus, not a requirement:
    from .. import engine, synth    # no numpy -> silent games, not dead ones
except Exception:                   # pragma: no cover
    engine = synth = None

# slot A..H -> (game class, signature group color). Empty slots don't
# exist here at all — the shell treats them as unpopulated.
GAMES = {
    0: (memory.MemoryGame, (150, 0, 180)),     # A: memory — purple
    1: (gopher.GopherGame, (0, 60, 200)),      # B: gopher — dark blue
    2: (tictactoe.TicTacToeGame, (230, 90, 0)),  # C: tic-tac-toe — orange
}


class GamesMode:
    def __init__(self, dev, font_s, font):
        self.dev = dev
        self.font_s = font_s
        self.font = font
        self._slot = 0                    # selected group slot
        self._players = 2                 # jog-entered, remembered per session
        self._target = tictactoe.TARGET_DEFAULT  # knob-1, games that want it
        self._state = "setup"             # setup | running | over
        self._game = None                 # live instance while running/over
        self._press_flash = 0.0           # PLAY press feedback
        self._entered_at = 0.0
        self._engine = engine.Engine() if engine is not None else None

    # -- lifecycle ---------------------------------------------------------------

    def enter(self) -> None:
        self._entered_at = time.time()
        if self._engine is not None:
            self._engine.start()

    def exit(self) -> None:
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
        else:
            g.start(self._players)
        return g

    def _start(self) -> None:
        g = self._new_game()
        if g is None:
            return
        self._game = g
        self._state = "running"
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
                        vel, 0, 0, 0.0, when=now + delay)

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
        if not down or self._state != "running" or self._game is None:
            return
        self._game.on_pad(idx)
        self._drain_events()

    def on_button(self, name: str, down: bool) -> None:
        if not down:
            return
        if name.startswith("group_"):
            gi = ord(name[-1].lower()) - ord("a")
            if gi in GAMES:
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
        if name in ("play", "enter", "main"):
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
        if self._state not in ("setup", "over"):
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

    # -- frame -------------------------------------------------------------------

    def tick(self, now: float) -> None:
        if self._game is not None:
            self._game.tick(time.monotonic())
            self._drain_events()
            if self._state == "running" and self._game.over:
                self._state = "over"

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
        for i in range(16):
            if self._state in ("running", "over") and self._game:
                self.dev.set_pad_rgb(i, *self._game.pad_color(i, mono))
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
        for i in range(1, 9):
            self.dev.set_button_led(f"display{i}", 0)

    # -- screens ------------------------------------------------------------------

    def draw_left(self, c: lcd.Canvas, t: float) -> None:
        cls = self._game_cls()
        if cls is None:
            return
        f = self.font_s
        ui.header(c, f, f"{chr(65+self._slot)}  {cls.name}", "RULES")
        icon = getattr(cls, "ICON", ())
        width = 246
        if icon:
            scale = min(2, 50//max(len(icon), max(map(len, icon))))
            width = 198
            for y, row in enumerate(icon):
                for x, bit in enumerate(row):
                    if bit == "#":
                        c.fill_rect(230 - len(row)*scale//2 + x*scale,
                                    38 - len(icon)*scale//2 + y*scale, scale, scale)
        for i, line in enumerate(cls.rules):
            ui.label(c, 4, 14 + i*10, width, line, f)

    def draw_right(self, c: lcd.Canvas, t: float) -> None:
        cls = self._game_cls()
        f = self.font_s
        game = self._game
        if cls is None:
            return
        if self._state == "setup" or game is None:
            ui.header(c, f, "SETUP", "A-H  Pick game")
            # Leave the selected player count steady. Only the arrows pulse.
            c.text(4, 21, "JOG", f)
            c.text(4, 33, "Players", f)
            ui.label(c, 75, 23, 42, str(self._players), self.font, "center")
            pulse = int(t*2) % 2
            for side in (-1, 1):
                for k in range(-4, 5):
                    c.fill_rect(95+side*(17+pulse-abs(k)), 30+k, 2, 1)
            c.fill_rect(127, 17, 1, 26)
            if getattr(cls, "WANTS_TARGET", False):
                c.text(136, 21, "KNOB 1", f)
                c.text(136, 33, "Win at", f)
                ui.label(c, 202, 23, 48, str(self._target), self.font, "center")
            else:
                for i in range(4):
                    x = 145 + 27*i
                    if i < self._players:
                        c.fill_rect(x, 20, 10, 9)
                        for dx in (2, 6):
                            c.fill_rect(x+dx, 23, 2, 3, False)
                        c.fill_rect(x-3, 31, 16, 8)
                    else:
                        c.fill_rect(x-3, 38, 16, 1)
            ui.badge(c, 2, 50, 252, "PLAY / ENTER   Start", f)
            return

        head, lines = game.phase()
        flash = (not game.over and time.monotonic() - game.turn_at < 0.8
                 and int(t*6) % 2)
        if flash:
            ui.badge(c, 2, 0, 252, head, self.font)
        else:
            ui.label(c, 3, 1, 250, head, self.font, "center")
        if game.over:
            for x in (24, 224):
                robot.stamp(c, x, 4, robot.STAR)
            prompt = "PLAY   Back to setup"
        elif isinstance(game, gopher.GopherGame) and game.stage == "round":
            ui.meter(c, 6, 27, 244, 12, game.remaining()/gopher.ROUND_S)
            ui.label(c, 2, 46, 252, lines[1], self.font, "center")
            return
        elif isinstance(game, gopher.GopherGame) and game.stage == "countdown":
            ui.label(c, 2, 32, 252, "Ready...  " + lines[-1], self.font, "center")
            return
        elif isinstance(game, gopher.GopherGame):
            prompt = "Hit any pad when ready"
        elif isinstance(game, tictactoe.TicTacToeGame):
            prompt = "  ".join(lines[1:])
        else:
            prompt = lines[0]
        ui.label(c, 2, 23, 252, prompt, f, "center")
        width = 256//len(game.scores)
        for i, score in enumerate(game.scores):
            x = i*width
            marked = score == max(game.scores) if game.over else i == game.current
            if marked:
                ui.badge(c, x+3, 36, width-6, f"P{i+1}", f)
            else:
                ui.label(c, x, 38, width, f"P{i+1}", f, "center")
            ui.label(c, x, 48, width, str(score), self.font, "center")

    def draw_info(self, c: lcd.Canvas, half: int) -> None:
        """Controls only. Never expose a memory board through SHIFT."""
        ui.header(c, self.font_s, "GAMES", "CONTROLS" if half == 0 else "SETUP")
        rows = ([("PADS", "Play"), ("PLAY", "Start / reset"), ("ENTER", "Same as PLAY"),
                 ("CONTROL", "Next mode")] if half == 0 else
                [("A-H", "Pick a game"), ("JOG", "Players / start"),
                 ("KNOB 1", "4x4 win target"), ("KNOB 8", "Dim / lock")])
        ui.keys(c, self.font_s, rows)
