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

from .. import lcd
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

# invader sprite, two leg frames — the arcade coat of arms
_INVADER_A = (
    "..#.....#..",
    "...#...#...",
    "..#######..",
    ".##.###.##.",
    "###########",
    "#.#######.#",
    "#.#.....#.#",
    "...##.##...",
)
_INVADER_B = (
    "..#.....#..",
    "#..#...#..#",
    "#.#######.#",
    "###.###.###",
    "###########",
    ".#########.",
    "..#.....#..",
    ".#.......#.",
)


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
        """The rules card — static per game, so the right screen never
        has to carry both law and moment. Inverted title bar marquee,
        rules flush left, the game's icon standing right-center like
        cabinet side art."""
        cls = self._game_cls()
        if cls is None:
            return
        c.fill_rect(0, 0, lcd.WIDTH, 10)
        w = len(cls.name) * (self.font_s.width + 1)
        c.text((lcd.WIDTH - w) // 2, 1, cls.name, self.font_s, on=False)
        icon = getattr(cls, "ICON", None)
        text_right = lcd.WIDTH - 6
        if icon:
            iw = max(len(r) for r in icon)
            ix = lcd.WIDTH - 8 - iw
            iy = 10 + (lcd.HEIGHT - 10 - len(icon)) // 2
            for row, bits in enumerate(icon):
                for col, b in enumerate(bits):
                    if b == "#":
                        c.set(ix + col, iy + row, True)
            text_right = ix - 8
        advance = self.font_s.width + 1
        max_chars = max(8, (text_right - 6) // advance)
        for li, line in enumerate(cls.rules[:6]):
            c.text(6, 14 + li * 8, line[:max_chars], self.font_s)

    def draw_right(self, c: lcd.Canvas, t: float) -> None:
        """The live phase: setup editor while idle, the game's own
        phase lines in motion, the score sheet when it's over."""
        if self._game_cls() is None:
            c.text(6, 28, "No game in this slot", self.font_s)
            return
        if self._state == "setup":
            c.text(6, 4, "PLAYERS:", self.font_s)
            num = str(self._players)
            w = len(num) * (self.font.width + 1)
            c.text(lcd.WIDTH - w - 10, 0, num, self.font)
            # the number breathes — it's the thing the jog is holding
            if int(t * 1.6) % 2:
                c.frame_rect(lcd.WIDTH - w - 14, 0, w + 8, 17)
            c.text(6, 24, "Jog Wheel = players", self.font_s)
            y = 33
            cls = self._game_cls()
            if cls is not None and getattr(cls, "WANTS_TARGET", False):
                c.text(6, y, f"Winning points (knob1): {self._target}", self.font_s)
                y += 9
            c.text(6, y + 2, "PLAY / ENTER = start", self.font_s)
            c.text(6, 53, "A-H = pick a game", self.font_s)
            return
        head, lines = self._game.phase()
        hw = len(head) * (self.font.width + 1)
        flash = (self._state == "running"
                 and time.monotonic() - self._game.turn_at < 0.8)
        if flash and int(t * 6) % 2:
            # turn-change announcement: inverted, blinking — a pass of
            # the turn must be visible across the table
            c.fill_rect(0, 0, lcd.WIDTH, 18)
            c.text((lcd.WIDTH - hw) // 2, 1, head, self.font, on=False)
        else:
            c.text((lcd.WIDTH - hw) // 2, 1, head, self.font)
        # air scales with line count: few lines get generous gaps,
        # a full house falls back to dense. The budget: first line at
        # 24, last line's 8px must end by 64 — pitch <= 32/(n-1)
        shown = lines[:5]
        n = len(shown)
        pitch = min(13, 32 // (n - 1)) if n > 1 else 0
        for li, line in enumerate(shown):
            c.text(6, 24 + li * pitch, line, self.font_s)

    def draw_info(self, c: lcd.Canvas, half: int) -> None:
        """SHIFT peek — controls, never the board: showing pad colors
        in the peek would be cheating at memory. Docs only."""
        if half == 0:
            rows = ("Pads      = play the game",
                    "Jog Wheel = player count",
                    "Click     = enter/start",
                    "ENTER     = same as click")
        else:
            rows = ("PLAY   = start / reset",
                    "A-H    = pick a game",
                    "knob 8 = dimmer/lock",
                    "CONTROL = next mode")
        for li, row in enumerate(rows):
            c.text(6, 8 + li * 12, row, self.font_s)

    # -- splash ------------------------------------------------------------------

    def draw_splash_left(self, c: lcd.Canvas) -> None:
        """GAMES doing the cable-wave — every letter rides a phase-
        shifted sine, so the word dances a continuous arcade bounce.
        A static bounce reads as a typesetting error (measured in
        renders); only MOTION sells playfulness. Redrawn every frame
        like the right side — the splash is a pure function of time."""
        word = "GAMES"
        sx, sy = 8, 7
        pitch = 5 * sx + 8
        total = len(word) * pitch - 8
        x = (lcd.WIDTH - total) // 2
        t = time.time()
        for i, ch in enumerate(word):
            g = lcd.LOGO_FONT.get(ch)
            if g is None:
                x += pitch
                continue
            dy = int(math.sin(t * 5.0 - i * 1.1) * 6.0)
            y0 = (lcd.HEIGHT - 7 * sy) // 2 + dy
            for row, bits in enumerate(g):
                for col, b in enumerate(bits):
                    if b == "1":
                        c.fill_rect(x + col * sx, y0 + row * sy, sx, sy)
            x += pitch

    def draw_splash_anim(self, c: lcd.Canvas, t: float) -> None:
        """The invader squad on the march, triple scale — chunky pixels
        ARE the arcade soul, and at 64px tall the big sprites are the
        whole point. Sideways march, legs cycling, vertically centered:
        there is no room for the classic row-dip at this size, and no
        ground line — the squad owns the open dark. Deterministic in t:
        no state, the animation is a pure function of time."""
        sc = 3
        sp_w, sp_h, hgap, vgap = 11 * sc, 8 * sc, 8, 4
        cols, rows = 4, 2
        squad_w = cols * (sp_w + hgap) - hgap
        squad_h = rows * (sp_h + vgap) - vgap
        span = lcd.WIDTH - squad_w - 8
        period = 6.0
        ph = (t % (2 * period)) / period
        tri = ph if ph < 1 else 2 - ph
        xoff = 4 + int(tri * span)
        yoff = (lcd.HEIGHT - squad_h) // 2
        legs = int(t * 5) % 2
        for r in range(rows):
            for ci in range(cols):
                sprite = (_INVADER_A if legs == 0 else _INVADER_B) \
                    if (r + ci) % 2 == 0 else \
                    (_INVADER_B if legs == 0 else _INVADER_A)
                x0 = xoff + ci * (sp_w + hgap)
                y0 = yoff + r * (sp_h + vgap)
                for row, bits in enumerate(sprite):
                    for col, b in enumerate(bits):
                        if b == "#":
                            c.fill_rect(x0 + col * sc, y0 + row * sc,
                                        sc, sc)
