# Copyright (C) 2026 Krzysztof Suchcicki
# SPDX-License-Identifier: AGPL-3.0-or-later

"""Hypr Audio mode — media center on the Maschine MK2.

Deliberately self-contained (may split off one day): its own buttons
file (~/.config/quant_pads/audio_buttons.toml), its own transport and
rendering. In this mode:

    jog wheel      -> master volume · click = mute (Omarchy OSD path)
    knobs 1-7      -> 7-band parametric EQ (filter-chain, +-/12dB);
                      knob 8 stays the global dimmer/lock
    pads 4x4       -> realtime spectrum (bottom-up bars)
    PLAY button    -> play/pause (also in control mode; app.py)
    ERASE twice    -> flat EQ
    transport < >  -> seek -/+5s          browse < > -> prev/next track
    master   < >   -> seek -/+5s (arrows under the jog wheel)
    SWING          -> agent party on both screens (party.py)
    groups         -> disabled
    display1..8    -> audio_buttons.toml (music apps)

Left LCD: now-playing (player, artist, scrolling title).
Right LCD: walkman cassette with reels driven by audible playback.
"""

from __future__ import annotations

import functools
import math
import os
import sys
import threading
import time
import tomllib

from . import clock, console, eq, hypr, jobs, knobs, lcd, mpris, party, spectrum, ui

BUTTONS_PATH = os.path.expanduser(
    "~/.config/quant_pads/audio_buttons.toml")

# pad report index -> grid pos: index 0..15 is rows top->bottom, pads
# 13-16 / 9-12 / 5-8 / 1-4; spectrum fills bottom-up, column c = idx
# 12+c, 8+c, 4+c, 0+c. Pads are display-only — play/pause is the
# dedicated PLAY button.

# one color per column: sub burns red, bass orange, mid yellow,
# high a green-leaning cyan — the whole column is its own hue
COL_COLORS = [(127, 5, 8), (127, 55, 6), (100, 110, 0), (0, 100, 40)]
# pad column -> spectrum band: left->right sub kick / bass / mid /
# high, lows nearest the jog
_COL_BAND = (0, 1, 2, 3)
# per-band height bias: red belongs to the kick — mid needs a strong
# hit to reach the top row. High runs full gain: its ceiling is the
# air gate in spectrum.py — only real 8-16k shelf energy lets it
# climb to red, so no extra damping is needed here
_BAND_GAIN = (1.0, 1.0, 0.85, 1.0)

SEEK_SECS = 5.0
EQ_STEP_TICKS = 40          # knob ticks per 1 dB, the whole range in a turn
EQ_MAX_DB = 12.0
EQ_OVERLAY_S = 2.0          # bars stay up this long after last turn
SWING_LED = 14              # just enough to invite a press


def _pad_idx(col: int, row: int) -> int:
    """col 0-3 left->right, row 0-3 bottom->top -> pad report index."""
    return 12 + col - 4 * row


# -- cassette physics ------------------------------------------------------
# Real Compact Cassette mechanics: the capstan pulls tape at a
# CONSTANT LINEAR 47.625 mm/s (1 7/8 ips) and the reels are slaves to
# it — omega = v/r over each pack's own radius, so the two reels never
# share a speed: the supply reel accelerates 19->41 rpm as it empties
# while the take-up lazes down 41->19. That differential drift IS the
# natural cassette look — a single shared angle/velocity reads as
# fakery to anyone who has watched a real deck. Geometry is true C90
# millimetres (bare hub 11mm, full pack 24.7mm); the compressed pixel
# packs in draw_right() are only cosmetics, the rotation is physics.
TAPE_V = 47.625               # mm/s, the Compact Cassette standard
REEL_HUB = 11.0               # mm, bare hub radius
REEL_FULL = 24.7              # mm, fully wound pack radius
WIND_S = 150.0                # time constant of the visible tape transfer


def reel_omegas(t_pos: float) -> tuple[float, float]:
    """(omega_l, omega_r) rad/s at wind position t_pos (0=full supply
    on the left, 1=wound onto the right) — real cassette physics."""
    area = REEL_FULL * REEL_FULL - REEL_HUB * REEL_HUB
    r_l = math.sqrt(REEL_FULL * REEL_FULL - area * t_pos)
    r_r = math.sqrt(REEL_HUB * REEL_HUB + area * t_pos)
    return TAPE_V / r_l, TAPE_V / r_r


class Sound:
    """The EQ and the capture. All controllers in Audio mode use the same ones,
    and the last to leave switches them off."""

    def __init__(self):
        self.spectrum = spectrum.SpectrumAnalyzer()
        self.eq = eq.FilterEQ()
        self.gains = [0.0] * 8           # per-band dB, knob order
        self.synced = False
        self.users = set()
        self.lock = threading.Lock()     # entering and leaving, one at a time


class AudioMode:
    party = None                         # party.Party while SWING is on
    sound = functools.cached_property(lambda self: Sound())

    def __init__(self, dev, font_s, font, sound=None):
        if sound is not None:
            self.sound = sound
        self.dev = dev
        self.font_s = font_s
        self.font = font
        self.spectrum = self.sound.spectrum
        self.eq = self.sound.eq
        self._vol_steps = 0
        self._knobs = knobs.Knobs()
        self._meta: dict = {}
        self._meta_at = 0.0
        self._playing = False
        self._pos = 0.0                  # last polled position (s)
        self._pos_at = 0.0               # local time of that poll
        self._levels = [0.0] * 4         # latest spectrum bands
        self._reel_al = 0.0              # left reel angle (rad)
        self._reel_ar = 0.0              # right reel angle — the two
                                         # never share one speed:
                                         # omega = tape v / pack r
        self._reel_vl = 0.0
        self._reel_vr = 0.0
        self._reel_at = 0.0
        self._tape = 0.15                # tape position 0..1 (pack L->R)
        self._side = "A"
        self._track = None
        self._pending_track = None
        self._watch_track_until = 0.0    # fast-poll after our own next/prev
        self._flip_to: float | None = None  # animated tape target
        self.notify = lambda text: None  # App shows it on the right LCD
        self._erase_until = 0.0          # a second ERASE flattens the EQ
        self._eq_at = 0.0                # last EQ-knob tick (overlay)
        self._last_eq_band = -1          # band being turned right now
        self._play_flash_at = 0.0        # set by App's PLAY handler
        self._btn_flash: dict[str, float] = {}
        self._btn_specs: dict = {}
        self._buttons_mtime = 0.0
        self._scroll_at = 0.0
        self._skips: list[bool] = []
        self._seeks: list[float] = []

    # -- lifecycle --------------------------------------------------------------

    @property
    def _gains(self) -> list[float]:
        return self.sound.gains

    @_gains.setter
    def _gains(self, gains) -> None:
        self.sound.gains[:] = gains      # every controller holds this list

    def enter(self, wanted=None) -> None:
        with self.sound.lock:
            self.sound.users.add(self)
            self.spectrum.start()
            # App's mode worker already runs off the HID reader. Keep route
            # ordered with exit so a slow start cannot steal Jam's default.
            self.eq.route(wanted=wanted)
            self._sync_gains()

    def _sync_gains(self) -> None:
        """Agree with the EQ daemon, whichever of us restarted."""
        ours = list(self._gains)
        applied = self.eq.gains()
        if applied is None:
            return
        first, self.sound.synced = not self.sound.synced, True
        if applied == ours:
            return
        if first and not any(ours):
            self._gains = applied            # we are new, the daemon is not
        else:
            for band in range(7):            # the daemon came back flat
                self._send_gain(band)

    def exit(self) -> None:
        with self.sound.lock:
            self.sound.users.discard(self)
            if self.sound.users:
                return                   # another controller still listens
            self.spectrum.stop()
            self.eq.unroute()

    # -- SWING -------------------------------------------------------------------

    def _swing(self) -> None:
        guests = self.party
        if guests is None:
            guests = self.party = party.Party(self.font_s, clock.now())
            self.spectrum.listeners.append(guests.feed)
        else:
            guests.wanted = not guests.wanted   # the display loop acts on it

    def end_party(self) -> None:
        """Drop everything at once. A mode switch waits for nobody."""
        if self.party is not None:
            self.spectrum.drop(self.party.feed)
        self.party = None

    # -- input -------------------------------------------------------------------

    def on_button(self, name: str, down: bool) -> None:
        if not down:
            return
        if name != "erase":
            self._erase_until = 0.0
        try:
            if name == "erase":
                self._flatten()
            elif name == "main":                       # jog click -> mute
                print("audio: mute toggle", file=sys.stderr, flush=True)
                jobs.submit("volume", "mute", hypr.output_mute)
            elif name in ("transport_left", "transport_right",
                          "master_left", "master_right"):
                secs = -SEEK_SECS if name.endswith("left") else SEEK_SECS
                print(f"audio: seek {secs:+.0f}s",
                      file=sys.stderr, flush=True)
                # no optimistic playhead: it would fake a jump on
                # players that swallow Seek — the lane applies the
                # real position as soon as it lands
                self._seeks.append(secs)
                jobs.submit("seek", "seek", self._seek_all, self)
            elif name in ("browse_left", "browse_right"):
                prev = name == "browse_left"
                print(f"audio: {'prev' if prev else 'next'} track",
                      file=sys.stderr, flush=True)
                self._skips.append(prev)
                jobs.submit("transport", "skip", self._skip, self)
                # we know a track change is coming — poll fast for a
                # few seconds so the cassette flip lands promptly
                self._watch_track_until = clock.now() + 4.0
            elif name == "swing":
                self._swing()
            elif name.startswith("display"):
                self._display_button(name)
            # groups + browse + everything else: unbound in audio mode
        except Exception as e:
            print(f"audio button {name} failed: {e}",
                  file=sys.stderr, flush=True)

    def _flatten(self) -> None:
        """Two presses, the same gesture that resets a kit in Jam."""
        now = clock.now()
        self._eq_at, self._last_eq_band = now, -1     # show the curve
        if now < self._erase_until:
            self._erase_until = 0.0
            self._gains[:7] = [0.0] * 7
            for band in range(7):
                jobs.submit("eq", f"eq band {band + 1}",
                            lambda band=band: self._send_gain(band))
        elif any(self._gains[:7]):
            self._erase_until = now + EQ_OVERLAY_S

    def on_pad(self, idx: int, down: bool, pressure: float) -> None:
        """Pads only carry the spectrum — play/pause is the PLAY
        button, handled globally in app.py for both modes."""
        _ = idx, down, pressure

    def _skip(self) -> None:
        while self._skips:
            prev = self._skips.pop(0)
            if not hypr.track_stream(prev):
                (mpris.prev_track if prev else mpris.next_track)()

    def _seek_all(self) -> None:
        """Presses add up while a seek is being verified. Side by side they
        would take each other's jump for a player that ignores Seek."""
        total = 0.0
        while self._seeks:
            total += self._seeks.pop(0)
        if total:
            self._seek(total)

    def _seek(self, secs: float) -> None:
        """Seek with verify + fallbacks: relative Seek, then absolute
        SetPosition, then arrow keys into a focused YouTube window.
        Runs off the reader thread so it can sleep between checks."""
        p = mpris.pick_player()
        if p and p.startswith("stream:"):
            # no MPRIS — arrows to its window (mpv Left/Right = ±5s)
            delta = hypr.seek_stream(secs)
            if delta:
                mpris.adjust_stream(delta)
            else:
                print(f"audio: no window for {p}",
                      file=sys.stderr, flush=True)
                self.notify("Can't seek here")
            return
        pos0 = mpris.position()
        try:
            mpris.seek(secs)
        except Exception as e:
            print(f"audio seek failed: {e}",
                  file=sys.stderr, flush=True)
            return
        if pos0 is None:
            return
        time.sleep(0.7)
        pos1 = mpris.position()
        if pos1 is None:
            return
        # position drifts with playback; a real Seek lands ~secs away,
        # a swallowed one stays near pos0 (+playback time)
        if abs((pos1 - pos0) - secs) < 3.0:
            self._pos, self._pos_at = pos1, clock.now()
            return
        # stage 2: absolute SetPosition — some players (Flowtunes)
        # ignore relative Seek but honor it
        target = max(0.0, pos0 + secs)
        try:
            mpris.set_position(self._meta.get("trackid", ""), target)
        except Exception:
            pass
        time.sleep(0.6)
        pos2 = mpris.position()
        if pos2 is None:
            return
        if abs(pos2 - target) < 3.0:
            self._pos, self._pos_at = pos2, clock.now()
            return
        # stage 3: send_shortcut straight into a YouTube window — no
        # focus needed. YTM maps h/l to -/+10s (j is Next there!),
        # youtube.com maps j/l to -/+10s.
        self._pos, self._pos_at = pos2, clock.now()   # snap to truth
        try:
            st = hypr.poll()
            yts = [c for c in st.clients
                   if "youtube" in c.title.lower()
                   or "youtube" in c.klass.lower()]
            if not yts:
                print("audio: player ignored Seek, no YT window",
                      file=sys.stderr, flush=True)
                self.notify("Can't seek here")
                return
            # several YT windows may exist (PWA + chrome tab) — only
            # one backs MPRIS, so try each until the position moves;
            # the focused window goes first (user intent follows focus)
            yts.sort(key=lambda c: c.address != st.active_win)
            for yt in yts:
                music = "music.youtube" in yt.klass.lower() or \
                    "youtube music" in yt.title.lower()
                key = "l" if secs > 0 else ("h" if music else "j")
                if not hypr.send_shortcut(key, "address:" + yt.address):
                    continue
                time.sleep(0.5)
                pos3 = mpris.position()
                if pos3 is None:
                    return
                if abs((pos3 - pos2) - secs) < 3.0 or \
                        abs(pos3 - pos2) >= 5.0:
                    # native step is +-10s; accept a clear move either way
                    self._pos, self._pos_at = pos3, clock.now()
                    print(f"audio: seek via send_shortcut '{key}' "
                          f"-> {yt.title[:40]}", file=sys.stderr,
                          flush=True)
                    return
                print(f"audio: '{key}' ignored by {yt.title[:30]}",
                      file=sys.stderr, flush=True)
            print("audio: send_shortcut found no responsive YT window",
                  file=sys.stderr, flush=True)
            self.notify("Can't seek here")
        except Exception as e:
            print(f"audio seek fallback failed: {e}",
                  file=sys.stderr, flush=True)

    def on_encoder(self, idx: int, delta: int) -> None:
        if idx == 0:                                 # jog -> volume
            self._vol_steps += delta      # 1% per click
            return
        if not 1 <= idx <= 7:                        # knob 8 is brightness
            return
        self._erase_until = 0.0
        self._eq_at = clock.now()        # pop the EQ overlay instantly
        self._last_eq_band = idx - 1
        steps = self._knobs.value(idx, delta, EQ_STEP_TICKS, clock.now())
        if not steps:
            return
        band = idx - 1
        self._gains[band] = max(
            -EQ_MAX_DB, min(EQ_MAX_DB,
                            self._gains[band] + steps))
        jobs.submit("eq", f"eq band {band + 1}", lambda: self._send_gain(band))

    def _send_gain(self, band: int) -> None:
        if self.eq.set_band(band, self._gains[band]):
            print(f"eq band {band + 1} "
                  f"({eq.BANDS[band][1]:.0f}Hz) {self._gains[band]:+.0f}dB",
                  file=sys.stderr, flush=True)

    # -- per-tick housekeeping (called by App.run) --------------------------------

    def _observe_track(self, source: str | None, meta: dict) -> None:
        """Confirm audible changes twice. A missing title never erases a known one."""
        if not source or not self._playing:
            self._pending_track = None
            return
        title = " ".join(meta.get("title", "").casefold().split())
        if source.startswith("stream:") and title == source[7:].casefold():
            title = ""  # media.name fallback while the stream is opening
        # Chromium reuses track IDs and publishes title and artist separately.
        # Neither artist edits nor album, duration or position identify a skip.
        candidate = (source, title)
        if candidate == self._track:
            self._pending_track = None
            return
        if candidate != self._pending_track:
            self._pending_track = candidate
            return
        self._pending_track = None
        if self._track:
            old_source, old_title = self._track
            if source == old_source and not title:
                return
            if source != old_source or old_title:
                self._side = "B" if self._side == "A" else "A"
                self._flip_to = 1.0 - self._tape
        self._track = candidate
        self._watch_track_until = 0.0

    def _refresh(self, now: float) -> None:
        try:
            # Pick once. A source change between independent selections
            # could otherwise attach one player's title to another's audio.
            source = mpris.pick_player()
            meta = mpris.metadata(source) if source else {}
            self._playing = bool(source and mpris.audible(source))
            self._observe_track(source, meta)
            if meta != self._meta:
                self._scroll_at = now
            self._meta = meta
            asked = clock.now()
            pos = mpris.position(source) if source else None
            if pos is not None:
                self._pos, self._pos_at = pos, asked
        except Exception:
            self._pending_track = None
        self.eq.recover_default()
        self.eq.enforce_volume()

    def tick(self, now: float) -> None:
        if self._vol_steps:
            steps, self._vol_steps = self._vol_steps, 0
            hypr.nudge_volume(steps)
        # our own next/prev arms a fast-poll window so the deck
        # flips ~0.4s after the skip, instead of waiting for two regular polls
        poll_iv = 0.2 if now < self._watch_track_until else 0.5
        if now - self._meta_at > poll_iv:
            self._meta_at = now
            # About twenty D-Bus and pactl calls. On the display loop they
            # held back the spectrum for 100 ms, twice a second.
            jobs.submit("audio", "now playing", lambda: self._refresh(now), self)
        # the tape is a cassette PLAYING A SONG, not a VU meter: it
        # rolls steadily whenever music progresses and pauses with the
        # player — quiet passages, tape hiss and silent intros are
        # still playback. _playing is the cork-aware verdict (claim
        # PLUS uncorked stream), so muted/backgrounded tabs stay
        # stopped without loudness ever entering the question.
        # A side flip spins them like a fast rewind.
        dt = min(0.5, now - self._reel_at) if self._reel_at else 0.0
        self._reel_at = now
        if self._flip_to is not None:
            wl = wr = 14.0               # rewind whir: both race
        elif self._playing:
            wl, wr = reel_omegas(self._tape)
        else:
            wl = wr = 0.0
        # belt inertia: spin up/down over a fraction of a second,
        # per reel — real decks don't start or stop instantly
        ease = min(1.0, dt * 4.0)
        self._reel_vl += (wl - self._reel_vl) * ease
        self._reel_vr += (wr - self._reel_vr) * ease
        self._reel_al += self._reel_vl * dt
        self._reel_ar += self._reel_vr * dt
        # Ease toward a full take-up reel even on hours-long streams.
        # Only a confirmed playback change can turn the cassette over.
        if self._flip_to is None:
            if self._playing:
                self._tape += (1.0 - self._tape) * dt / WIND_S
        else:
            # animated flip: packs ease across ~0.7s while the reels
            # whir — a rewind between sides, not an instant swap
            self._tape += (self._flip_to - self._tape) * min(1.0, dt * 7.0)
            if abs(self._flip_to - self._tape) < 0.01:
                self._tape = self._flip_to
                self._flip_to = None

    # -- pads & leds ---------------------------------------------------------------

    def update_pads(self) -> None:
        levels, _ = self.spectrum.levels()
        self._levels = levels
        for c in range(4):
            # columns left->right: sub kick / bass / mid / high,
            # lows on the jog side
            band = _COL_BAND[c]
            # Retain the four row thresholds. Vary only the leading
            # pad's brightness to show motion between full-row changes.
            h = levels[band] * 4.4 * _BAND_GAIN[band]
            for r in range(4):
                if r < h:
                    # the column's own hue, a touch brighter toward
                    # the lit edge
                    fill = min(1.0, h - r)
                    f = (0.55 + 0.45 * (r / 3.0)) * (0.42 + 0.58 * fill)
                    rgb = tuple(min(127, int(v * f))
                                for v in COL_COLORS[c])
                else:
                    rgb = (0, 0, 0)
                self.dev.set_pad_rgb(_pad_idx(c, r), *rgb)

    def update_groups(self) -> None:
        for gi in range(8):
            self.dev.set_group_rgb(gi, 0, 0, 0)

    def update_buttons(self) -> None:
        now = clock.now()
        for i in range(1, 9):
            name = f"display{i}"
            lit = now < self._btn_flash.get(name, 0.0)
            self.dev.set_button_led(name, 60 if lit else 0)
        # PLAY LED: breathing pulse while playing, solid dim when a
        # player exists but is paused/stopped
        if now < self._play_flash_at:
            led = 127
        elif self._playing:
            led = int(90 * (0.4 + 0.6 * (0.5 + 0.5 * math.sin(now * 3.0))))
        elif self._meta:
            led = 30
        else:
            led = 0
        self.dev.set_button_led("play", led)
        self.dev.set_button_led("erase", 35 if now < self._erase_until else 0)
        # A glimmer says SWING does something here. Full while they dance.
        guests = self.party
        on = guests is not None and guests.wanted
        self.dev.set_button_led("swing", 127 if on else SWING_LED)

    # -- display buttons (audio_buttons.toml: run/open/label) ---------------------

    def _buttons(self) -> dict:
        try:
            mt = os.path.getmtime(BUTTONS_PATH)
        except OSError:
            return self._btn_specs
        if mt != self._buttons_mtime:
            try:
                with open(BUTTONS_PATH, "rb") as fh:
                    self._btn_specs = tomllib.load(fh)
            except (OSError, tomllib.TOMLDecodeError) as e:
                print(f"audio_buttons.toml: {e}",
                      file=sys.stderr, flush=True)
            self._buttons_mtime = mt
        return self._btn_specs

    def _button_caption(self, name: str) -> str:
        spec = self._buttons().get(name)
        if not isinstance(spec, dict):
            return ""
        if spec.get("label"):
            return str(spec["label"]).upper()[:7]
        src = " ".join(str(spec.get(k, "")) for k in ("run", "open"))
        bases = [os.path.basename(t)
                 for t in src.replace('"', " ").split()]
        l = next((b for b in bases
                  if b.startswith("omarchy-launch-")), None)
        if l:
            return l[15:].upper()[:7]
        return bases[0].upper()[:7] if bases else ""

    def _display_button(self, name: str) -> None:
        spec = self._buttons().get(name)
        cmd = (spec.get("run") or spec.get("open")) \
            if isinstance(spec, dict) else None
        if not cmd:
            print(f"audio button {name}: unbound",
                  file=sys.stderr, flush=True)
            self.notify(f"Button {name[-1]} not set")
            return
        self._btn_flash[name] = clock.now() + 0.4
        try:
            print(f"audio button {name}: {cmd}",
                  file=sys.stderr, flush=True)
            hypr.exec_cmd(cmd)
        except Exception as e:
            print(f"audio button {name} failed: {e}",
                  file=sys.stderr, flush=True)

    # -- screens -------------------------------------------------------------------

    def _marquee(self, c: lcd.Canvas, x: int, y: int, w: int,
                 text: str, font, now: float) -> None:
        """Paged display: smooth scrolling is unreadable at ~20Hz,
        so long text is shown word-wrapped a screen at a time
        (~2s per page)."""
        text = lcd.display_text(text)
        maxw = w // (font.width + 1)
        if len(text) <= maxw:
            c.text(x, y, text, font)
            return
        pages, cur = [], ""
        for word in text.split(" "):
            cand = word if not cur else cur + " " + word
            if len(cand) <= maxw:
                cur = cand
            else:
                if cur:
                    pages.append(cur)
                while len(word) > maxw:        # a word longer than a
                    pages.append(word[:maxw])  # page continues on the
                    word = word[maxw:]         # next one
                cur = word
        pages.append(cur or text[:maxw])
        c.text(x, y, pages[int(now / 2.0) % len(pages)], font)

    @staticmethod
    def _mmss(secs: float) -> str:
        s = max(0, int(secs))
        if s >= 3600:
            return f"{s // 3600}:{s % 3600 // 60:02d}:{s % 60:02d}"
        return f"{s // 60}:{s % 60:02d}"

    def draw_left(self, c: lcd.Canvas, t: float) -> None:
        if t - self._eq_at < EQ_OVERLAY_S:
            self._draw_eq(c, 0)
        elif not self._draw_party(c, t, 0):
            self._draw_playing(c, t)

    def _draw_party(self, c: lcd.Canvas, t: float, half: int) -> bool:
        guests = self.party         # a mode switch can clear it any time
        if guests is None:
            return False
        guests.frame(t, self._levels)
        if guests.done:
            if self.party is guests:
                self.end_party()
            return False
        ui_screen = (self._draw_playing, self._draw_tape)[half]
        c.buf[:] = guests.screen(half, t, lambda under: ui_screen(under, t))
        return True

    def _draw_playing(self, c: lcd.Canvas, t: float) -> None:
        """Now playing: title marquee, artist/album, progress bar."""
        f = self.font_s
        meta = self._meta
        if not meta:
            console.draw(c, "idle", t, "standby")
            ui.label(c, 104, 13, 150, "NO PLAYER", self.font)
            ui.label(c, 104, 39, 150, "Start a track", f)
            return
        elapsed = max(0, t - getattr(self, "_scroll_at", 0))
        self._marquee(c, 4, 4, lcd.WIDTH - 8,
                      meta.get("title", "") or "-", self.font, elapsed)
        artist = meta.get("artist", "")
        album = meta.get("album", "")
        sub = " - ".join(s for s in (artist, album) if s)
        self._marquee(c, 4, 25, 248, sub or "-", f, elapsed)
        c.fill_rect(4, 37, 248, 1)
        # -- transport row: state glyph + times + a bar that flexes ---
        # the row is zoned, not fixed: the glyph owns the left corner,
        # elapsed sits right of it, total hugs the right edge, and the
        # bar claims whatever is left — a long podcast just buys itself
        # a shorter bar instead of crawling under the glyph or offscreen
        y = 44
        if self._playing:
            for i in range(6):                       # play triangle
                c.fill_rect(8 + i, y + 1 + i, 1, 11 - 2 * i)
        else:
            c.fill_rect(6, y + 2, 3, 9)              # pause bars
            c.fill_rect(11, y + 2, 3, 9)
        pos = self._pos + (t - self._pos_at if self._playing else 0.0)
        dur = float(meta.get("length") or 0.0)
        cw = f.width + 1
        et = self._mmss(pos)
        tt = self._mmss(dur) if dur > 0 else "--:--"   # stream: no length
        tx = lcd.WIDTH - 4 - len(tt) * cw
        bx0, bx1 = 18 + len(et) * cw + 8, tx - 8
        c.text(18, y + 1, et, f)
        c.text(tx, y + 1, tt, f)
        if bx1 - bx0 >= 20:                          # bar needs room
            if dur > 0:
                c.fill_rect(bx0, y+5, bx1-bx0, 1)
                frac = max(0.0, min(1.0, pos / dur))
                c.hbar(bx0, y + 3, bx1 - bx0, 5, frac)
                hx = bx0 + 1 + int((bx1 - bx0 - 2) * frac)
                c.fill_rect(hx - 1, y, 3, 11)
                c.fill_rect(hx - 2, y+1, 5, 9)
            else:
                # Unknown length is common for both local files and streams.
                c.fill_rect(bx0, y+5, bx1-bx0, 1)
                marker = int(t*24) % (bx1-bx0-6) if self._playing else 0
                c.fill_rect(bx0+marker, y+3, 6, 5)

    @staticmethod
    def _circle(c: lcd.Canvas, cx: float, cy: float, r: float) -> None:
        n = max(24, int(r * 7))
        for k in range(n):
            a = 2 * math.pi * k / n
            c.set(round(cx + r * math.cos(a)), round(cy + r * math.sin(a)))

    @staticmethod
    def _line(c: lcd.Canvas, x0: float, y0: float,
              x1: float, y1: float) -> None:
        dx, dy = x1 - x0, y1 - y0
        n = int(max(abs(dx), abs(dy), 1))
        for i in range(n + 1):
            c.set(round(x0 + dx * i / n), round(y0 + dy * i / n))

    @staticmethod
    def _tape_pack(c: lcd.Canvas, cx: int, cy: int, radius: float) -> None:
        """Dense wound ribbon with a narrow hub clearance and winding grooves."""
        edge = int((radius + 0.4)**2)
        r = math.isqrt(edge)
        for y in range(-r, r + 1):
            outer = math.isqrt(edge - y*y)
            inner = math.isqrt(11*11 - y*y) + 1 if abs(y) <= 11 else 0
            for x in range(inner, outer + 1):
                # Break the fine grooves in two opposing wedges of reflected light.
                ring = math.isqrt(x*x + y*y)
                if ring in (14, 17) and ring + 2 <= radius and abs(x - y) > 5:
                    continue
                c.set(cx+x, cy+y)
                c.set(cx-x, cy-y)

    def draw_right(self, c: lcd.Canvas, t: float) -> None:
        if t - self._eq_at < EQ_OVERLAY_S:
            self._draw_eq(c, 1)
        elif not self._draw_party(c, t, 1):
            self._draw_tape(c, t)

    def _draw_tape(self, c: lcd.Canvas, t: float) -> None:
        """The screen is the deck's window: a cassette fills it."""
        # A compact cassette with a paper label and a striped shell.
        c.frame_rect(1, 1, 254, 62)
        for x in (1, 254):
            for y in (1, 62):
                c.set(x, y, False)
        ui.badge(c, 6, 4, 22, self._side, self.font_s)
        for x in (8, 225):
            for row in range(5):
                c.fill_rect(x, 23 + row*4, 23, 2)
            for y in (18, 54):
                self._circle(c, x+11, y, 2)
        ui.label(c, 99, 5, 58, "STEREO", self.font_s, "center")
        for x in (34, 160):
            c.fill_rect(x, 7, 62, 2)
            c.fill_rect(x, 11, 62, 1)
        for i in range(3):
            for y in range(9):
                c.fill_rect(228 + i*6 - y//2, 5+y, 4, 1)
        # -- reels: pack radius follows tape position -----------------
        cy = 33
        cx_l, cx_r = 74, 182
        t_pos = self._tape
        r_min, r_max = 14.0, 19.0
        hub = 10.0
        area = r_max * r_max - r_min * r_min
        pack_l = math.sqrt(r_max * r_max - area * t_pos)
        pack_r = math.sqrt(r_min * r_min + area * t_pos)
        for cx, pack, phase, ang in (
                (cx_l, pack_l, 0.0, self._reel_al),
                (cx_r, pack_r, 1.1, self._reel_ar)):
            self._tape_pack(c, cx, cy, pack)
            self._circle(c, cx, cy, hub)
            self._circle(c, cx, cy, 4)
            # toothed hub: 6 ticks inside the ring, rotating
            for k in range(6):
                a = ang + phase + k * math.pi / 3
                self._line(c, cx + 5 * math.cos(a), cy + 5 * math.sin(a),
                           cx + (hub - 1) * math.cos(a),
                           cy + (hub - 1) * math.sin(a))
            # 3 clutch splines, thicker
            for s in range(3):
                a = ang + phase + s * 2 * math.pi / 3
                nx, ny = -math.sin(a), math.cos(a)
                for d in range(5, int(hub)):
                    c.set(round(cx + d * math.cos(a)),
                          round(cy + d * math.sin(a)))
                    c.set(round(cx + d * math.cos(a) + nx),
                          round(cy + d * math.sin(a) + ny))
        # Four live spectrum bands in the cassette window, matching the pads.
        for i, band in enumerate(_COL_BAND):
            x = 106 + i*12
            for k in range(7):
                lit = self._levels[band] * 7 > k
                c.fill_rect(x if lit else x+3, 42-3*k, 9 if lit else 3, 2 if lit else 1)
        for x in (39, 216):
            c.fill_rect(x, 14, 2, 32)
        # -- tape path: off the packs, round the rollers, past heads --
        tape_y = 53
        for cx, pack, sgn in ((cx_l, pack_l, -1), (cx_r, pack_r, 1)):
            roll_x = cx + sgn * 34
            # Outer common tangent of pack and guide roller.
            dy = tape_y - 1 - cy
            angle = math.atan2(dy, 34) - math.acos((pack - 2.5) / math.hypot(34, dy))
            nx, ny = sgn * math.cos(angle), math.sin(angle)
            self._line(c, cx + nx * pack, cy + ny * pack,
                       roll_x + nx * 2.5, tape_y - 1 + ny * 2.5)
            self._circle(c, roll_x, tape_y - 1, 2.5)
        c.fill_rect(cx_l - 34, tape_y + 1, cx_r - cx_l + 69, 1)
        # head + pinch-roller openings cut into the bottom edge
        for x0, x1 in ((90, 112), (144, 166)):
            c.frame_rect(x0, 56, x1 - x0, 4)
        self._line(c, 114, 59, 120, 50)
        self._line(c, 120, 50, 136, 50)
        self._line(c, 136, 50, 142, 59)

    def _draw_eq(self, c: lcd.Canvas, half: int) -> None:
        """EQ overlay while a knob is being turned (~1s). Every bar
        sits centered under its physical knob — 64px columns: bands
        1-4 on the left screen, 5-7 + knob 8's dimmer on the right."""
        f = self.font_s
        colw = lcd.WIDTH // 4
        base_y = 33                              # 0dB dashed line
        seg_h, pitch, segs = 2, 3, 6             # 6x(2px+1px) = 18px
        for x in range(2, lcd.WIDTH - 2, 4):     # dashed 0dB baseline
            c.fill_rect(x, base_y, 2, 1)
        for i in range(4):
            band = half * 4 + i
            cx = i * colw + colw // 2
            x0 = cx - 13
            if i:
                c.fill_rect(i*colw, 15, 1, 35)
            hot = band == self._last_eq_band
            if band < 7:
                gain = self._gains[band]
                cap = eq.BANDS[band][3]
                n = int(abs(gain) / EQ_MAX_DB * segs + 0.5)
                for k in range(n):
                    yy = (base_y - seg_h - k * pitch if gain > 0
                          else base_y + 2 + k * pitch)
                    c.fill_rect(x0, yy, 26, seg_h)
                db = f"{gain:+.0f}dB"
            else:                                # knob 8: dimmer bar
                gain, cap = 0.0, "DIM/LK"
                n = int(self.dev.brightness * segs + 0.5)
                for k in range(n):
                    c.fill_rect(x0, base_y - seg_h - k * pitch,
                                26, seg_h)
                db = f"{round(self.dev.brightness * 100)}%"
            ui.label(c, cx-31, 2, 62, db, f, "center")
            if hot:
                ui.badge(c, cx-30, 51, 60, cap, f)
                for x in (cx-21, cx+19):
                    c.fill_rect(x, 29, 2, 9)
            else:
                ui.label(c, cx-31, 53, 62, cap, f, "center")
        if half == 0 and clock.now() < self._erase_until:
            c.fill_rect(24, 25, 208, 18, False)
            ui.badge(c, 28, 28, 200, "ERASE again: flat EQ", f)

    def draw_info(self, c: lcd.Canvas, half: int) -> None:
        buttons = [self._button_caption(f"display{half*4+i+1}") for i in range(4)]
        knobs = [band[3] for band in eq.BANDS[:7]] + ["DIM/LK"]
        ui.rails(c, self.font_s, buttons, knobs[half*4:half*4+4])
        rows = ([("JOG", "Vol / push mute"), ("1-7", "EQ, ERASE x2 flat"),
                 ("SWING", "Agent party"), ("STEP", "Next, SHIFT: back")]
                if half == 0 else
                [("BROWSE", "Prev / next track"), ("SEEK", "-5s / +5s"), ("PLAY", "Play / pause"),
                 ("CONTROL", "Hypr Control")])
        ui.keys(c, self.font_s, rows, y=12, height=36, split=73)
