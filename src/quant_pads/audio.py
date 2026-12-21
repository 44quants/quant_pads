# Copyright (C) 2025 Krzysztof Suchcicki
# SPDX-License-Identifier: GPL-3.0-or-later

"""Hypr Audio mode — media center on the Maschine MK2.

Deliberately self-contained (may split off one day): its own buttons
file (~/.config/quant_pads/audio_buttons.toml), its own transport and
rendering. In this mode:

    jog wheel      -> master volume · click = mute (Omarchy OSD path)
    knobs 1-7      -> 7-band parametric EQ (filter-chain, +-/12dB);
                      knob 8 stays the global dimmer/lock
    pads 4x4       -> realtime spectrum (bottom-up bars)
    PLAY button    -> play/pause (also in control mode; app.py)
    transport < >  -> seek -/+5s          browse < > -> prev/next track
    master   < >   -> seek -/+5s (arrows under the jog wheel)
    groups         -> disabled
    display1..8    -> audio_buttons.toml (music apps)

Left LCD: now-playing (player, artist, scrolling title).
Right LCD: walkman cassette; reels spin while MPRIS reports Playing.
"""

from __future__ import annotations

import math
import os
import sys
import threading
import time
import tomllib

from . import eq, hypr, lcd, mpris, spectrum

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
EQ_STEP_TICKS = 24          # encoder ticks per 1dB step
EQ_MAX_DB = 12.0
EQ_OVERLAY_S = 2.0          # bars stay up this long after last turn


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
SIDE_S = 150.0                # compressed side length for the pack
                              # drift — real is 45min, nobody watches
                              # that long; rotation speeds stay real


def reel_omegas(t_pos: float) -> tuple[float, float]:
    """(omega_l, omega_r) rad/s at wind position t_pos (0=full supply
    on the left, 1=wound onto the right) — real cassette physics."""
    area = REEL_FULL * REEL_FULL - REEL_HUB * REEL_HUB
    r_l = math.sqrt(REEL_FULL * REEL_FULL - area * t_pos)
    r_r = math.sqrt(REEL_HUB * REEL_HUB + area * t_pos)
    return TAPE_V / r_l, TAPE_V / r_r


class AudioMode:
    def __init__(self, dev, font_s, font):
        self.dev = dev
        self.font_s = font_s
        self.font = font
        self.spectrum = spectrum.SpectrumAnalyzer()
        self.eq = eq.FilterEQ()
        self._gains = [0.0] * 8          # per-band dB, knob order
        self._vol_acc = 0.0
        self._enc_accum: dict[int, float] = {}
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
        self._side = "A"                 # flips each time tape wraps
        self._last_trackid = ""          # track change -> flip side
        self._pending_tid = ""           # title-less tid, unconfirmed
        self._watch_track_until = 0.0    # fast-poll after our own next/prev
        self._flip_to: float | None = None  # animated tape target
        self._eq_at = 0.0                # last EQ-knob tick (overlay)
        self._last_eq_band = -1          # band being turned right now
        self._play_flash_at = 0.0        # set by App's PLAY handler
        self._btn_flash: dict[str, float] = {}
        self._btn_specs: dict = {}
        self._buttons_mtime = 0.0
        self._scroll_at = 0.0

    # -- lifecycle --------------------------------------------------------------

    def enter(self) -> None:
        self.spectrum.start()
        # route() runs ensure() first, which can block seconds while
        # the fc daemon comes up — keep it off the HID reader thread
        threading.Thread(target=self.eq.route, daemon=True).start()

    def exit(self) -> None:
        self.spectrum.stop()
        self.eq.unroute()

    # -- input -------------------------------------------------------------------

    def on_button(self, name: str, down: bool) -> None:
        if not down:
            return
        try:
            if name == "main":                       # jog click -> mute
                print("audio: mute toggle", file=sys.stderr, flush=True)
                hypr.output_mute()
            elif name in ("transport_left", "transport_right",
                          "master_left", "master_right"):
                secs = -SEEK_SECS if name.endswith("left") else SEEK_SECS
                print(f"audio: seek {secs:+.0f}s",
                      file=sys.stderr, flush=True)
                # no optimistic playhead: it would fake a jump on
                # players that swallow Seek — the thread applies the
                # real position as soon as it lands
                threading.Thread(target=self._seek, args=(secs,),
                                 daemon=True).start()
            elif name in ("browse_left", "browse_right"):
                prev = name == "browse_left"
                print(f"audio: {'prev' if prev else 'next'} track",
                      file=sys.stderr, flush=True)
                if not hypr.track_stream(prev):
                    (mpris.prev_track if prev else mpris.next_track)()
                # we know a track change is coming — poll fast for a
                # few seconds so the cassette flip lands promptly
                self._watch_track_until = time.time() + 4.0
            elif name.startswith("display"):
                self._display_button(name)
            # groups + browse + everything else: unbound in audio mode
        except Exception as e:
            print(f"audio button {name} failed: {e}",
                  file=sys.stderr, flush=True)

    def on_pad(self, idx: int, down: bool, pressure: float) -> None:
        """Pads only carry the spectrum — play/pause is the PLAY
        button, handled globally in app.py for both modes."""
        _ = idx, down, pressure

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
            self._pos, self._pos_at = pos1, time.time()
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
            self._pos, self._pos_at = pos2, time.time()
            return
        # stage 3: send_shortcut straight into a YouTube window — no
        # focus needed. YTM maps h/l to -/+10s (j is Next there!),
        # youtube.com maps j/l to -/+10s.
        self._pos, self._pos_at = pos2, time.time()   # snap to truth
        try:
            st = hypr.poll()
            yts = [c for c in st.clients
                   if "youtube" in c.title.lower()
                   or "youtube" in c.klass.lower()]
            if not yts:
                print("audio: player ignored Seek, no YT window",
                      file=sys.stderr, flush=True)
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
                    self._pos, self._pos_at = pos3, time.time()
                    print(f"audio: seek via send_shortcut '{key}' "
                          f"-> {yt.title[:40]}", file=sys.stderr,
                          flush=True)
                    return
                print(f"audio: '{key}' ignored by {yt.title[:30]}",
                      file=sys.stderr, flush=True)
            print("audio: send_shortcut found no responsive YT window",
                  file=sys.stderr, flush=True)
        except Exception as e:
            print(f"audio seek fallback failed: {e}",
                  file=sys.stderr, flush=True)

    def on_encoder(self, idx: int, delta: int) -> None:
        if idx == 0:                                 # jog -> volume
            self._vol_acc += delta * 0.6
            return
        if not 1 <= idx <= 7:                        # knob 8 is brightness
            return
        self._eq_at = time.time()        # pop the EQ overlay instantly
        self._last_eq_band = idx - 1
        acc = self._enc_accum.get(idx, 0.0) + delta
        if abs(acc) < EQ_STEP_TICKS:
            self._enc_accum[idx] = acc
            return
        self._enc_accum[idx] = 0.0
        band = idx - 1
        self._gains[band] = max(
            -EQ_MAX_DB, min(EQ_MAX_DB,
                            self._gains[band] + (1.0 if acc > 0 else -1.0)))
        try:
            if self.eq.set_band(band, self._gains[band]):
                print(f"eq band {band + 1} "
                      f"({eq.BANDS[band][1]:.0f}Hz) {self._gains[band]:+.0f}dB",
                      file=sys.stderr, flush=True)
        except Exception as e:
            print(f"eq failed: {e}", file=sys.stderr, flush=True)

    # -- per-tick housekeeping (called by App.run) --------------------------------

    def tick(self, now: float) -> None:
        if self._vol_acc:
            acc, self._vol_acc = self._vol_acc, 0.0
            try:
                hypr.output_volume(int(round(acc)))
            except Exception as e:
                print(f"audio volume failed: {e}",
                      file=sys.stderr, flush=True)
        # our own next/prev arms a fast-poll window so the deck
        # flips ~0.4s after the skip, not on the 1s schedule
        poll_iv = 0.2 if now < self._watch_track_until else 0.5
        if now - self._meta_at > poll_iv:
            self._meta_at = now
            try:
                meta = mpris.metadata()
                # chromium mints one trackid per SESSION and updates
                # the fields PIECEMEAL on a skip (title lands before
                # length/album) — the song's identity is
                # title|artist (album|length fallback), confirmed by
                # two consecutive identical polls; single-poll
                # snapshots flip-flop the deck.
                # album/length also change mid-song (stream-variant
                # swap, late album fill) — those are NOT new songs,
                # so they only count when title+artist are absent.
                # A snapshot with BOTH title+artist is settled ->
                # confirm instantly; anything partial (mid-skip)
                # must repeat before it can flip the deck.
                if meta.get("title") or meta.get("artist"):
                    tid = "|".join((meta.get("title", ""),
                                    meta.get("artist", "")))
                else:
                    tid = "|".join(str(meta.get(k, "")) for k in
                                   ("album", "length"))
                if not (meta.get("title") or meta.get("artist")
                        or meta.get("album") or meta.get("length")):
                    self._pending_tid = ""
                elif tid == self._last_trackid:
                    self._pending_tid = tid
                elif (meta.get("title") and meta.get("artist")) \
                        or tid == self._pending_tid:
                    # confirmed new track -> flip the cassette;
                    # packs swap sides as an animated rewind
                    # (tick() eases _tape and spins the reels)
                    if self._last_trackid:
                        self._side = "B" if self._side == "A" else "A"
                        self._flip_to = 1.0 - self._tape
                    self._last_trackid = tid
                    self._pending_tid = ""
                    self._watch_track_until = 0.0
                else:
                    self._pending_tid = tid
                self._meta = meta
                self._playing = mpris.playing()
                pos = mpris.position()
                if pos is not None:
                    self._pos, self._pos_at = pos, now
            except Exception:
                pass
            self.eq.recover_default()
            self.eq.enforce_volume()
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
        # the wind position drifts L->R at constant linear rate while
        # playing (constant tape speed IS the physics); a wrap flips
        # the cassette to the other side
        if self._playing:
            self._tape += dt / SIDE_S
        if self._flip_to is not None:
            # animated flip: packs ease across ~0.7s while the reels
            # whir — a rewind between sides, not an instant swap
            self._tape += (self._flip_to - self._tape) * min(1.0, dt * 7.0)
            if abs(self._flip_to - self._tape) < 0.01:
                self._tape = self._flip_to
                self._flip_to = None
        if self._tape >= 1.0:
            self._tape -= 1.0
            self._side = "B" if self._side == "A" else "A"

    # -- pads & leds ---------------------------------------------------------------

    def update_pads(self) -> None:
        levels, _ = self.spectrum.levels()
        self._levels = levels
        for c in range(4):
            # columns left->right: sub kick / bass / mid / high,
            # lows on the jog side
            band = _COL_BAND[c]
            # levels are AGC-normalized (0..1 over the song's own
            # range); a touch of overdrive lets a hard hit slam all 4
            h = levels[band] * 4.4 * _BAND_GAIN[band]
            for r in range(4):
                if r < h:
                    # the column's own hue, a touch brighter toward
                    # the lit edge
                    f = 0.55 + 0.45 * (r / 3.0)
                    rgb = tuple(min(127, int(v * f))
                                for v in COL_COLORS[c])
                else:
                    rgb = (0, 0, 0)
                self.dev.set_pad_rgb(_pad_idx(c, r), *rgb)

    def update_groups(self) -> None:
        for gi in range(8):
            self.dev.set_group_rgb(gi, 0, 0, 0)

    def update_buttons(self) -> None:
        now = time.time()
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
            return str(spec["label"]).upper()[:6]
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
            return
        self._btn_flash[name] = time.time() + 0.4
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
        """Now playing: title marquee, artist/album, progress bar."""
        if t - self._eq_at < EQ_OVERLAY_S:
            self._draw_eq(c, 0)
            return
        f = self.font_s
        meta = self._meta
        if not meta:
            c.text(4, 28, "NO PLAYER", self.font)
            return
        self._marquee(c, 4, 4, lcd.WIDTH - 8,
                      meta.get("title", "") or "-", self.font, t)
        artist = meta.get("artist", "")
        album = meta.get("album", "")
        sub = " - ".join(s for s in (artist, album) if s)
        c.text(4, 24, sub[:34] or "-", f)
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
            c.frame_rect(bx0, y + 2, bx1 - bx0, 7)
            if dur > 0:
                frac = max(0.0, min(1.0, pos / dur))
                c.hbar(bx0 + 1, y + 3, bx1 - bx0 - 2, 5, frac)
                hx = bx0 + 1 + int((bx1 - bx0 - 2) * frac)
                c.fill_rect(hx - 1, y, 3, 11)        # playhead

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

    def draw_right(self, c: lcd.Canvas, t: float) -> None:
        """The screen is the deck's window: a cassette fills it."""
        if t - self._eq_at < EQ_OVERLAY_S:
            self._draw_eq(c, 1)
            return
        # -- deck glass: double bezel, corner screws ------------------
        c.frame_rect(1, 1, 254, 62)
        c.frame_rect(5, 5, 246, 54)
        for px, py in ((1, 1), (254, 1), (1, 62), (254, 62),
                       (5, 5), (250, 5), (5, 58), (250, 58)):
            c.set(px, py, False)
        # -- cassette label strip: ruled lines + boxed side letter ----
        c.frame_rect(8, 5, 15, 13)
        c.text(11, 7, self._side, self.font_s,
               on=self._flip_to is None or int(t * 10) % 2 == 0)
        c.fill_rect(28, 7, 207, 1)
        c.fill_rect(28, 11, 207, 1)
        self._circle(c, 243, 9, 2); c.set(243, 9)
        for sx, sy in ((12, 53), (243, 53)):
            self._circle(c, sx, sy, 2)
            c.set(sx, sy)
        # -- reels: pack radius follows tape position -----------------
        cy = 33
        cx_l, cx_r = 74, 182
        t_pos = self._tape
        r_min, r_max = 15.0, 22.0
        hub = 10.0
        area = r_max * r_max - r_min * r_min
        pack_l = math.sqrt(r_max * r_max - area * t_pos)
        pack_r = math.sqrt(r_min * r_min + area * t_pos)
        for cx, pack, phase, ang in (
                (cx_l, pack_l, 0.0, self._reel_al),
                (cx_r, pack_r, 1.1, self._reel_ar)):
            self._circle(c, cx, cy, pack)
            self._circle(c, cx, cy, pack - 2)
            self._circle(c, cx, cy, pack - 5)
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
        # -- window ribs: three 1px verticals between the packs ------
        mid = (cx_l + cx_r) // 2
        for dx in (-10, 0, 10):
            self._line(c, mid + dx, cy - 10, mid + dx, cy + 10)
        # -- the cassette's own window around the reels ---------------
        self._line(c, 44, 17, 48, 51)
        self._line(c, 44, 17, 212, 17)
        self._line(c, 212, 17, 208, 51)
        # -- tape path: off the packs, round the rollers, past heads --
        tape_y = 53
        for cx, pack, sgn in ((cx_l, pack_l, -1), (cx_r, pack_r, 1)):
            roll_x = cx + sgn * 34
            # tangent from the pack's bottom edge to the guide roller
            self._line(c, cx + sgn * pack * 0.45, cy + pack * 0.9,
                       roll_x, tape_y - 3)
            self._circle(c, roll_x, tape_y - 1, 2.5)
        c.fill_rect(cx_l - 30, tape_y, cx_r - cx_l + 60, 1)
        # head + pinch-roller openings cut into the bottom edge
        for x0, x1 in ((90, 112), (144, 166)):
            c.frame_rect(x0, 55, x1 - x0, 4)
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
            if band < 7:
                gain = self._gains[band]
                cap = eq.BANDS[band][3]
                n = int(abs(gain) / EQ_MAX_DB * segs + 0.5)
                for k in range(n):
                    yy = (base_y - seg_h - k * pitch if gain > 0
                          else base_y + 2 + k * pitch)
                    c.fill_rect(x0, yy, 26, seg_h)
                db = f"{gain:+.0f}"
            else:                                # knob 8: dimmer bar
                gain, cap = 0.0, "DIM/LK"
                n = int(self.dev.brightness * segs + 0.5)
                for k in range(n):
                    c.fill_rect(x0, base_y - seg_h - k * pitch,
                                26, seg_h)
                db = f"{round(self.dev.brightness * 100)}%"
            tw = len(db) * (f.width + 1)
            c.text(cx - tw // 2, 3, db, f)
            tw = len(cap) * (f.width + 1)
            hot = band == self._last_eq_band
            if hot:
                c.fill_rect(cx - tw // 2 - 3, 54, tw + 6, f.height + 2)
            c.text(cx - tw // 2, 55, cap, f, on=not hot)

    # -- peek screens ---------------------------------------------------------------

    def draw_info(self, c: lcd.Canvas, half: int) -> None:
        f = self.font_s
        colw = lcd.WIDTH // 4
        for i in range(4):
            cap = self._button_caption(f"display{half * 4 + i + 1}")
            if not cap:
                continue
            x0 = i * colw
            tw = len(cap) * (f.width + 1)
            c.fill_rect(x0 + 2, 0, colw - 4, f.height + 2)
            c.text(x0 + (colw - tw) // 2, 1, cap, f, on=False)
        y1 = f.height + 3
        c.fill_rect(0, y1, lcd.WIDTH, 1)
        rows = ("WHEEL = VOL, CLICK = MUTE",
                "KNOBS 1-7 = EQ +-12dB",
                "KNOB 8 = DIM/LOCK") \
            if half == 0 else \
               ("BRW ARROWS = NEXT/PREV TRACK",
                "SEEK ARROWS = -/+5s")
        y2 = lcd.HEIGHT - f.height - 4
        step = (y2 - y1 - 2) // len(rows)
        for i, s in enumerate(rows):
            c.text(10, y1 + 3 + i * step, s, f)
        c.fill_rect(0, y2, lcd.WIDTH, 1)
        # knobs 1-7 = EQ bands; knob 8 is always the dimmer/lock
        caps = ([eq.BANDS[i][3] for i in range(4)] if half == 0
                else [eq.BANDS[i][3] for i in range(4, 7)] + ["DIM/LK"])
        for i, cap in enumerate(caps):
            x0 = i * colw
            tw = len(cap) * (f.width + 1)
            c.text(x0 + (colw - tw) // 2, y2 + 2, cap, f)

    def draw_splash_anim(self, c: lcd.Canvas, t: float) -> None:
        """Segmented EQ bars rising — the audio side of the splash."""
        for col in range(4):
            h = 12 + 36 * abs(math.sin(t * 2.2 + col * 0.9))
            x = 41 + col * 48                 # 174px span, centered
            top = 58 - int(min(44, h))
            for y in range(56, top, -4):       # 3px segments, 1px gaps
                c.fill_rect(x, y - 2, 30, 3)
