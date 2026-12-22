# Copyright (C) 2025 Krzysztof Suchcicki
# SPDX-License-Identifier: GPL-3.0-or-later

"""Jam — the drum machine mode.

Groups A-H select kits, the 16 pads are the canonical finger-drumming
layout (see kits.py), strikes are velocity-sensitive. Velocity comes
from the pressure SLOPE at the first milliseconds of a strike: a drum
hit is ballistic — hard hits rise fast — while leaning on a pad does
not, so slope captures what peak-pressure-at-threshold cannot, and it
fires at threshold crossing instead of a capture window later.
"""

from __future__ import annotations

import math
import os
import sys
import threading
import time
import tomllib

import numpy as np

from . import engine, hypr, kits, lcd

JAM_CONFIG = os.path.expanduser("~/.config/quant_pads/jam.toml")

# note sprites for the splash fountain — bold solid-head silhouettes;
# at 5px wide the head must be fat or it reads as noise
_NOTE8 = (
    "...##",
    "...##",
    "...#.",
    "...#.",
    "...#.",
    "...#.",
    "...#.",
    ".###.",
    "####.",
    "####.",
    ".##..",
)
_NOTE4 = (
    "..#..",
    "..#..",
    "..#..",
    "..#..",
    "..#..",
    "..#..",
    ".###.",
    "####.",
    "####.",
    ".##..",
)

# velocity capture
STRIKE_P = 0.055        # pressure (0-1) where a strike is declared
RESET_P = 0.025         # must fall below before the pad re-arms
RETRIG_S = 0.035        # bounce guard: minimum time between hits
VEL_FLOOR = 0.08        # below this a hit is inaudible anyway — and
                        # 92% of them are membrane-bounce phantoms
                        # (measured over 1700 real hits)
BOUNCE_S = 0.10         # after a strike, the membrane rings false
                        # triggers for ~70ms median; inside this window
BOUNCE_VEL = 0.16       # only the deep phantom zone is suppressed —
                        # ghost notes (real soft hits after accents)
                        # are core vocabulary and must always sound
SLOPE_REF = 230.0       # pressure/sec slope of a full-force hit
VEL_GAMMA = 0.6         # <1 lifts soft hits — floor is feel, not zero
HIST_MS = 30            # pressure history window for slope
GRAB_P = 0.28           # pressure a grab must reach to choke
GRAB_HOLD_S = 0.09      # held this long, it's a grab not a strike
FIXVEL_MIN_SLOPE = 20.0  # pressure/sec: the slowest rise that is still
                         # a strike. Measured on real playing (230-hit
                         # journal): echo hits from settling muscles
                         # cluster densely at 3-19/s, intentional
                         # presses — even light ones, a light touch is
                         # still fast contact — populate 40+. The gap
                         # is the floor's home
XTALK_MS = 12.0         # crosstalk correlation window: vibration hits
                        # land within milliseconds of the strike that
                        # shook the board; flams start at 15-20ms
XTALK_RATIO = 0.25      # weaker than this fraction of a simultaneous
                        # hit's slope = board-shake, not intention.
                        # Conservative: intentional simultaneous hits
                        # (kick+hat, snare+crash — groove constants)
                        # differ far less than 4x in force, and losing
                        # one is worse than a phantom

# knobs 1-6: which voice parameter each edits on the last-hit pad.
# Encoder indices: 0 is the jog wheel, knobs are 1-8 (knob 8 is the
# global dimmer, handled by the app before modes see input).
_KNOB_PARAMS = {1: "tune", 2: "decay", 3: "attack", 4: "snappy",
                5: "drive", 6: "pan"}

# idle pad guide: fraction of family color shown at rest
GUIDE_DIM = 0.5
FLASH_DECAY = 0.86      # per-tick hit flash fade (~40Hz ticks)


class _Strike:
    """One accepted DynVel strike. Only its first follow-up report counts."""

    def __init__(self, when, base, pressure, speed, gamma):
        self.deadline = when + 0.002
        self.base = base
        self.speed = speed
        self.gamma = gamma
        self.velocity = self._curve(pressure)
        self.ready = threading.Event()

    def _curve(self, pressure):
        # Use excursion above the resting finger. A quiet accepted tap
        # needs some headroom above silence through the v**1.5 mixer.
        force = 0.75 * max(0, pressure - self.base) + 0.25 * self.speed
        return 0.12 + 0.88 * min(1.0, force) ** self.gamma

    def observe(self, pressure, now):
        if now <= self.deadline:
            self.velocity = max(self.velocity, self._curve(pressure))
        self.ready.set()

    def resolve(self):
        # Render thread only. Simultaneous hits share the same deadline
        # budget, and a missing report never blocks the mixer or reader.
        remaining = self.deadline - time.monotonic()
        if remaining > 0:
            self.ready.wait(remaining)
        return self.velocity


class _PadState:
    __slots__ = ("hist", "armed", "fired_at", "pressure", "held_since",
                 "grabbed", "peak", "tail_clear", "baseline",
                 "stable_ref", "stable_since", "smooth", "smooth_at",
                 "pending", "strike")

    def __init__(self):
        self.hist: list[tuple[float, float]] = []
        self.armed = True
        self.fired_at = 0.0
        self.pressure = 0.0
        self.held_since: float | None = None
        self.grabbed = False
        self.tail_clear = True
        self.baseline = 0.0
        self.stable_ref = 0.0
        self.stable_since = 0.0
        self.smooth = 0.0
        self.smooth_at = 0.0
        self.strike: _Strike | None = None
        self.pending: tuple[float, float, float] | None = None
        self.peak = 0.0          # strike peak, for the dynamic re-arm


class JamMode:
    def __init__(self, dev, font_s, font):
        self.dev = dev
        self.font_s = font_s
        self.font = font
        # Build the static splash before playback. Rasterizing it on every
        # frame holds the GIL longer than the mixer’s entire prefill.
        logo = lcd.Canvas()
        self._paint_logo(logo)
        self._logo = bytes(logo.buf)
        self._switch_interval = None
        self.engine = engine.Engine()
        self._kit = kits.DEFAULT_KIT
        self._chokable = self._chokable_table(self._kit)
        self._pst = [_PadState() for _ in range(16)]
        self._flash = [0.0] * 16
        self._hits: list[tuple[int, float, float]] = []  # grid feed
        self._vol_acc = 0.0
        self._phos = np.zeros((lcd.HEIGHT, lcd.WIDTH),
                              dtype=np.float32)   # scope phosphor
        self._cfg = self._load_cfg()
        # FixVel is the default mode: edge-triggered full-level pads —
        # fast finger drumming where nothing may be eaten. DynVel is
        # the expressive mode: continuous pressure response. The
        # PAD MODE button toggles; session-only, always starts fixed.
        self._padmode = "fix"
        self._prev_p = [0.0] * 16
        self._recent: list[tuple[float, int, float]] = []  # xtalk feed
        self._drive = 1.0            # knob-7 master drive, session-only
        self._last_hit_pad = -1
        # per-(kit, pad) knob-edit offsets — session-only sound design
        self._edits = [[{} for _ in range(16)] for _ in kits.KITS]
        self._edit_flash = 0.0

    def _load_cfg(self) -> dict:
        cfg = {"velocity_mode": "slope", "slope_ref": SLOPE_REF,
               "vel_gamma": VEL_GAMMA, "master": engine.MASTER_GAIN,
               "fixed_velocity": 1.0, "fixvel_min_slope": FIXVEL_MIN_SLOPE}
        try:
            with open(JAM_CONFIG, "rb") as fh:
                cfg.update(tomllib.load(fh))
        except FileNotFoundError:
            pass
        except (OSError, tomllib.TOMLDecodeError) as e:
            print(f"jam.toml: {e}", flush=True)
        return cfg

    # -- lifecycle ---------------------------------------------------------------

    def enter(self) -> None:
        # drive is a sound-design choice like the pad edits — it
        # survives mode trips within the session
        self.engine.master = self._cfg["master"] * self._drive
        # CPython's 5 ms default can hold the mixer off longer than the
        # 4 ms prefill when drawing screens. Only change it while jamming.
        if self._switch_interval is None:
            self._switch_interval = sys.getswitchinterval()
            sys.setswitchinterval(min(self._switch_interval, 0.0005))
        try:
            if not self.engine.start():
                self._restore_interval()
        except Exception:
            self._restore_interval()
            raise

    def _restore_interval(self):
        if self._switch_interval is not None:
            sys.setswitchinterval(self._switch_interval)
            self._switch_interval = None

    def exit(self) -> None:
        try:
            self.engine.stop()
        finally:
            self._restore_interval()

    # -- input -------------------------------------------------------------------

    @staticmethod
    def _chokable_table(kit_idx: int) -> list[bool]:
        # which pads may grab-choke: cymbals ring over each other, hats also share a pedal
        # (cymbals, hats) — grabbing a kick or snare means nothing
        pads = kits.KITS[kit_idx]["pads"]
        return [0 <= i < len(pads) and pads[i]["grab"]
                for i in range(16)]

    def _xtalk(self, idx: int, slope: float, now: float):
        """Board-shake crosstalk: a hard strike vibrates the whole
        unit, and shaken neighbors edge within milliseconds of the
        real hit. The discriminator is simultaneity PLUS weakness —
        an intentional double (the kick+crash accent) is comparable
        force on both pads, membrane shake is a fraction of it.
        Returns the suppressing hit (t, pad, slope) or None."""
        cutoff = now - XTALK_MS / 1000
        self._recent = [h for h in self._recent if h[0] >= cutoff]
        for h in self._recent:
            if h[1] != idx and slope < h[2] * XTALK_RATIO:
                return h
        return None

    def on_pressure(self, idx: int, p: float) -> None:
        """Detect the edge immediately. DynVel refines the accepted
        strike from one further pressure report without firing again."""
        now = time.monotonic()
        st = self._pst[idx]
        if st.strike is not None:
            st.strike.observe(p, now)
            if now <= st.strike.deadline:
                self._flash[idx] = max(0.25, st.strike.velocity)
            st.strike = None
        st.pressure = p
        prev_p = self._prev_p[idx]
        self._prev_p[idx] = p
        if p < GRAB_P:
            # the tail is clear — a hold from here is a fresh gesture.
            # This must run before the re-arm early-return below, or
            # low pressure never reaches it and no grab ever fires
            st.tail_clear = True
            st.held_since = None
        # the smoothed pressure feeds both the strike edge and the
        # stability detector, and it is RATE-LIMITED, not a plain EMA:
        # muscle-speed rest-level changes (settling, leaning — 1-2/s)
        # it follows within tens of ms, but a strike's ballistic rise
        # (100+/s) it can never chase — the edge stays anchored at the
        # pre-strike rest level and every real press crosses it, while
        # noise pops and settling meanders never rise +STRIKE_P above
        # their own mean. An un-capped EMA chases small presses just
        # enough to eat them; a slow one machine-guns the whole
        # convergence window. Both bugs were measured, not theorized.
        # Updates happen here at entry: anywhere later the re-arm
        # early-return skips them exactly when pressure is low.
        # The MK2 sends a single zero on release, then no idle samples.
        # A long lean must not leave the next touch below a frozen edge.
        # A gap alone (without that zero) is not evidence of release.
        if prev_p == 0 and now - st.smooth_at > HIST_MS / 1000:
            st.smooth = st.baseline = st.stable_ref = st.stable_since = 0.0
        elif st.smooth_at:
            cap = 5.0 * min(0.05, now - st.smooth_at)
            step = (p - st.smooth) * 0.05
            st.smooth += max(-cap, min(cap, step))
        st.smooth_at = now

        st.hist.append((now, p))
        cutoff = now - HIST_MS / 1000
        while len(st.hist) > 1 and st.hist[0][0] < cutoff:
            st.hist.pop(0)
        # re-arming is dynamic: drummers rest fingers on pads, and a
        # finger's dead weight can read above RESET_P indefinitely —
        # requiring zero would kill every strike after the first. The
        # pad re-arms once pressure falls to a third of the strike it
        # just made: membrane bounce stays under that, a lift-or-rest
        # crosses it. The peak resets on re-arm, so each strike gets
        # its own threshold.
        if p > st.peak:
            st.peak = p
        # the baseline TRACKS resting pressure (tau ~300ms — a strike's
        # few ms barely move it, a resting finger owns it). Re-arming
        # is relative to it: pressure must fall most of the way back
        # toward wherever the finger actually rests. This is what makes
        # lean-then-strike work at ANY resting pressure — a fixed or
        # peak-only threshold dies the first time a finger is placed
        # firmly, because the fall never reaches it.
        st.baseline += (p - st.baseline) * 0.01
        rearm = st.baseline + 0.35 * max(0.0, st.peak - st.baseline)
        if p <= max(RESET_P, rearm):
            st.pending = None
            st.armed = True
            st.grabbed = False
            st.held_since = None
            st.peak = 0.0 if p <= RESET_P else p
            return
        # resting IS stability: pressure sitting inside a narrow band
        # for 120ms is a finger at rest whatever its level — the
        # strike/re-arm arithmetic can never prove it (a sustained
        # rest above the re-arm level is indistinguishable from a
        # strike's peak otherwise, and the pad dies after one hit).
        # No GRAB_P gate: firing requires an edge (FixVel) or rise
        # evidence (DynVel) either way, and a steady hold has neither
        # — the gate only managed to kill the first strike after a
        # deep lean, which is exactly what must never happen. A
        # cymbal grab still chokes through the grab path; re-arming
        # under the hold is harmless because the hold makes no edges.
        # stability must be measured on SMOOTHED pressure: raw ±0.02
        # sensor noise spans 0.04 peak-to-peak — wider than any useful
        # band — so comparing raw samples never proves stability in
        # real noise, the baseline snap never happens, and the strike
        # edge sits inside the noise for the EMA's whole convergence
        # time (the machine-gun window, journal-verified). The fast
        # EMA shrinks the noise spread ~6x; a 0.02 band on it is real
        # movement, not noise.
        if abs(st.smooth - st.stable_ref) > 0.02:
            st.stable_ref = st.smooth
            st.stable_since = now
        elif now - st.stable_since > 0.12 and st.stable_since:
            st.armed = True
            st.grabbed = False
            st.peak = p
            # snap the baseline to the proven rest level. The EMA
            # would take ~130ms to converge here on its own, and
            # until it did the strike edge would sit inside the
            # resting pressure — the first strike after a deep lean
            # eaten, exactly what must never happen
            st.baseline = st.smooth
        # the cymbal grab: a strike's pressure is gone in milliseconds,
        # a grab is pressure HELD — firm press sustained past
        # GRAB_HOLD_S mutes whatever this pad has ringing, tick and all.
        # Two discriminations that are NOT optional: only chokable pads
        # (cymbals/hats — group >= 0) can grab, since grabbing a kick
        # or snare means nothing; and a hold that never left GRAB_P
        # since the strike is the strike's own tail, not a grab —
        # otherwise every firm hit chokes itself 90ms in. A real grab
        # is a second gesture: the finger must come off first.
        # grab-choke is a DynVel feature only. In FixVel every press
        # is a hit by design — a grab-press would retrigger the cymbal
        # at full level, and the hit/tail evidence collapses; the
        # user's prime directive for the mode is that hits always
        # ring. Purity over cleverness: no choke in FixVel.
        if self._padmode == "dyn" and p >= GRAB_P and st.tail_clear \
                and self._chokable[idx]:
            if st.held_since is None:
                st.held_since = now
            elif (not st.grabbed
                  and now - st.held_since > GRAB_HOLD_S):
                if self.engine.choke_pad(idx):
                    st.grabbed = True
                    self._flash[idx] = 0.35
        else:
            st.held_since = None
        # A weak first report can be the beginning of a real strike.
        # Only reconsider rejected onsets, for at most 4 ms and only on
        # a further ballistic rise beyond the full noise band. Keep the
        # original crosstalk requirement even if its window expires.
        continuation = 0.0
        if st.pending is not None:
            start, initial, required = st.pending
            if now - start > 0.004 or p < prev_p:
                st.pending = None
            else:
                rise = p - initial
                speed = rise / max(0.0015, now - start)
                if rise < 0.045 or speed < required:
                    return
                st.pending = None
                continuation = speed
                st.armed = True

        if self._padmode == "fix":
            # the edge references the fast-smoothed pressure — the
            # noise mean at whatever level the finger actually rests.
            # Two rejected alternatives, both journal-verified bugs:
            # the running MINIMUM tracks noise dips downward, leaving
            # the edge ~0.03 above rest so every noise pop re-fires;
            # the slow baseline EMA needs 130ms+ to converge after
            # any rest-level change — exactly when the user presses —
            # and noise machine-guns the whole window. smooth's tau
            # (~27ms) converges to a new rest within ~30ms of it
            # forming, yet lags far behind any real strike's ballistic
            # rise, so strikes cross while noise and drift never can:
            # noise can't rise +STRIKE_P above its own mean, and slow
            # drift is chased upward by the edge itself.
            edge = st.smooth + STRIKE_P
            if not st.armed or p < edge or (prev_p >= edge and not continuation):
                return
            # the edge alone is not enough: resting pressure is not a
            # constant — muscles settle and correct, the running
            # minimum tracks the downward half of every slow
            # adjustment, and the upward half eventually crosses
            # +STRIKE_P and machine-guns extra hits out of one rest.
            # What drift can never do is rise FAST — even the laziest
            # intentional tap is ballistic. Measure the rise out of
            # its dip (the same walk DynVel uses) and reject anything
            # slower than a fraction of the slowest real strike.
            # slope over a fixed short window — the measurement must
            # be STATELESS. Every stateful variant failed measurably:
            # the dip-walk overextends into the noise floor and
            # measures presses-from-rest attenuated enough to die to
            # the gate; a tracked breakout time goes stale exactly in
            # the convergence windows and eats real strikes. Over 4ms
            # the truth is simple: a real press — even a feather, a
            # light touch is still fast contact — rises far; ±0.02
            # sensor noise can never sustain more than ~10/s of
            # apparent slope (its whole amplitude is 0.04); settling
            # meanders are slow by definition.
            dt, base_p, seen = 0.004, p, 0
            for t, hp in reversed(st.hist):
                if now - t > 0.004:
                    break
                if hp != p or seen:
                    base_p, dt = hp, max(0.0015, now - t)
                seen += 1
            slope = max(0.0, p - base_p) / dt
            if seen < 2:
                # nothing but the strike's own sample inside the
                # window: the rise vanished into a report gap, and
                # such a strike is fast by construction — benefit of
                # the doubt, same as DynVel. (Hist LENGTH proves
                # nothing — samples can be dense yet older than the
                # window, which is exactly how a fast first strike
                # after idle presents.)
                # Even across a gap, a held finger's existing pressure
                # is not part of the new impact.
                slope = max(0.0, p - prev_p) / 0.0015
            slope = max(slope, continuation)
            minimum = float(self._cfg.get("fixvel_min_slope", FIXVEL_MIN_SLOPE))
            if slope < minimum:
                if now - st.fired_at >= RETRIG_S:
                    st.pending = (now, p, minimum)
                # slow drift/settle — never a strike. Not consuming
                # anything: the pad stays armed, the retrigger
                # guard unspent, so the real hit is never eaten.
                if self._cfg.get("debug_velocity"):
                    print(f"jam slow: pad{idx} slope={slope:.0f}/s "
                          f"rejected", flush=True)
                return
            if now - st.fired_at < RETRIG_S:
                st.armed = False
                return
            st.armed = False
            vel = min(1.0, float(self._cfg.get("fixed_velocity", 1.0)))
            xt = self._xtalk(idx, slope, now)
            if xt is not None:
                st.pending = (now, p, max(minimum, xt[2] * XTALK_RATIO))
                if self._cfg.get("debug_velocity"):
                    print(f"jam xtalk: pad{idx} slope={slope:.0f}/s "
                          f"suppressed by pad{xt[1]} slope={xt[2]:.0f}/s "
                          f"dt={1000 * (now - xt[0]):.1f}ms", flush=True)
                return
            st.fired_at = now
            st.tail_clear = False
            if self._cfg.get("debug_velocity"):
                print(f"jam hit: pad{idx} FIXVEL slope={slope:.0f}/s "
                      f"vel={vel:.2f}", flush=True)
            self._recent.append((now, idx, slope))
            self._fire(idx, vel, now)
            return
        if not st.armed or p < STRIKE_P:
            return
        # slope from the dip this rise grew out of — NOT necessarily
        # zero: a resting finger baselines the pad at its dead weight,
        # and only the strike's own rise says how hard it was. Walk
        # back while pressure keeps falling; where it turns up is the
        # dip (or the start of the history, whichever comes first).
        # This runs BEFORE the strike is consumed: a non-rise must not
        # spend the retrigger guard.
        base_p, t0 = p, now
        for t, hp in reversed(st.hist):
            if hp < base_p:
                base_p, t0 = hp, t
            elif hp > base_p + 0.02:
                # clearly rising further back: the dip is behind us.
                # Small bumps don't break the walk — sensor jitter on
                # a fast rise mustn't truncate the measurement
                break
        if base_p >= p:
            # no rise in evidence. With a dense stream that's a falling
            # tail or noise wobble — NOT a strike (the dynamic re-arm
            # can trigger inside the fall, and without this gate the
            # tail would re-fire all the way down). Only a stream so
            # sparse it can't prove anything — a strike whose rise
            # vanished into a report gap — gets the benefit of the
            # doubt, as a fast strike over one report period.
            if len(st.hist) >= 2:
                return
            # If the last report was nonzero, a gap may be a stalled
            # reader under a resting finger. Require fresh displacement.
            base_p, t0 = prev_p, now - 0.0015
        if p - base_p < 0.045:
            # noise floor: sensor jitter on a resting finger produces
            # 1-2-report rises of 0.01-0.03 total displacement — a
            # real strike, even the softest ghost note, displaces far
            # more. Without this the stability re-arm turns resting
            # noise into random phantom taps. Not consuming the
            # retrigger guard — this was never a strike at all.
            return
        if now - st.fired_at < RETRIG_S:
            st.armed = False
            return
        st.armed = False
        since_last = now - st.fired_at
        if self._cfg["velocity_mode"] == "peak":
            st.fired_at = now
            st.tail_clear = False
            self._fire(idx, min(1.0, p / 0.5) ** 0.7, now)
            return
        dt = max(0.0008, now - t0)
        slope = max(continuation, (p - base_p) / dt)
        # Keep the calibrated slope-only bounce test independent of
        # the musical response. The pressure curve never admits a hit.
        speed = min(1.0, slope / self._cfg["slope_ref"])
        vel = speed ** self._cfg["vel_gamma"]
        floor = VEL_FLOOR
        if since_last < BOUNCE_S:
            # the membrane's own ring re-crosses the re-arm for tens of
            # ms after a strike — those phantoms are quiet (71-92% of
            # vel<0.2 hits inside this window, measured) while a real
            # double-tap lands firmer or later
            floor = max(floor, BOUNCE_VEL)
        fired = vel >= floor
        if not fired:
            st.pending = (now, p, FIXVEL_MIN_SLOPE)
        if fired:
            xt = self._xtalk(idx, slope, now)
            if xt is not None:
                fired = False
                st.pending = (now, p, max(FIXVEL_MIN_SLOPE, xt[2] * XTALK_RATIO))
                if self._cfg.get("debug_velocity"):
                    print(f"jam xtalk: pad{idx} slope={slope:.0f}/s "
                          f"suppressed by pad{xt[1]} slope={xt[2]:.0f}/s "
                          f"dt={1000 * (now - xt[0]):.1f}ms", flush=True)
        if fired:
            st.strike = _Strike(now, base_p, p, speed, self._cfg["vel_gamma"])
            vel = st.strike.velocity
        if self._cfg.get("debug_velocity"):
            print(f"jam hit: pad{idx} p={p:.3f} rise={dt*1000:.1f}ms "
                  f"slope={slope:.0f}/s onset={vel:.2f}"
                  f"{'' if fired else ' (phantom)'}", flush=True)
        if fired:
            st.fired_at = now
            st.tail_clear = False
            self._recent.append((now, idx, slope))
            self._fire(idx, vel, now)

    def on_pad(self, idx: int, down: bool, pressure: float) -> None:
        """Threshold events exist too — but the strike already fired
        from the pressure stream; nothing to do here in v1."""

    def on_button(self, name: str, down: bool) -> None:
        if not down:
            return
        if name.startswith("group_"):
            gi = ord(name[-1].lower()) - ord("a")
            if 0 <= gi < len(kits.KITS):
                self._kit = gi
                self._chokable = self._chokable_table(gi)
                print(f"jam: kit {kits.KITS[gi]['name']}",
                      flush=True)
        elif name == "pad_mode":
            self._padmode = "dyn" if self._padmode == "fix" else "fix"
            print(f"jam: pad mode {self._padmode.upper()}VEL",
                  flush=True)
        elif name == "play":
            # reserved: sequencer transport (phase 3) — flash for now
            self._flash = [0.5] * 16

    def on_encoder(self, idx: int, delta: int) -> None:
        if idx == 0:
            # jog: master volume — the same gesture as Hypr Audio, so
            # the hand never has to relearn. Resolved through the
            # omarchy script -> OSD, like the keyboard's keys
            self._vol_acc += delta * 0.6
            return
        if idx == 7:
            # knob 7: master bus drive into the soft clipper — the
            # glue control, 0.4..1.6 around the configured center
            self._drive = min(1.6, max(0.4, self._drive + delta * 0.02))
            self.engine.master = self._cfg["master"] * self._drive
            self._edit_flash = time.monotonic()
            return
        if 1 <= idx <= 6 and self._last_hit_pad >= 0:
            # Maschine-style: knobs edit the last-hit pad's voice.
            # Endless encoders => accumulated offsets per (kit, pad);
            # multiplicative for tune/decay, additive for the rest.
            # Voices ignore kwargs they don't know (**_), so one map
            # serves every voice: attack, snappy, drive, pan as exists.
            param = _KNOB_PARAMS.get(idx)
            if param is None:
                return
            pad = self._last_hit_pad
            edit = self._edits[self._kit][pad]
            if param in ("tune", "decay"):
                edit[param] = min(3.0, max(0.25,
                                           edit.get(param, 1.0)
                                           * (1.0 + delta * 0.02)))
            elif param == "pan":
                # pan is bipolar around the kit default — the other
                # additives are positive-only intensities. Clamping at
                # zero made left turns impossible: the edit starts at
                # 0.0 and a floor of 0.0 eats every negative step
                edit[param] = min(1.0, max(-1.0,
                                           edit.get(param, 0.0)
                                           + delta * 0.02))
            else:
                edit[param] = min(2.0, max(0.0,
                                           edit.get(param, 0.0)
                                           + delta * 0.02))
            self._edit_flash = time.monotonic()

    def _voice_kwargs(self, kit_idx: int, pad: int) -> dict:
        spec = kits.KITS[kit_idx]["pads"][pad]
        kw = dict(spec["kw"])
        for param, off in self._edits[kit_idx][pad].items():
            if param in ("tune", "decay"):
                kw[param] = kw.get(param, 1.0) * off
            elif param == "pan":
                pass                          # pan lives on the voice
            else:
                kw[param] = kw.get(param, 0.5) + off
        return kw

    def _fire(self, idx: int, vel: float, when: float) -> None:
        kit = kits.KITS[self._kit]
        spec = kit["pads"][idx]
        fn = spec["fn"]
        kw = self._voice_kwargs(self._kit, idx)
        pan = min(1.0, max(0.0, spec["pan"]
                           + self._edits[self._kit][idx].get("pan", 0.0)))
        strike = self._pst[idx].strike
        self.engine.trigger(lambda v, f=fn, k=kw: f(v, **k),
                            strike.resolve if strike else vel, idx, spec["group"], pan,
                            spec["gain"], when)
        self._flash[idx] = max(0.25, vel)
        self._hits.append((idx, vel, when))
        self._last_hit_pad = idx

    # -- per-tick (main loop) -------------------------------------------------

    def tick(self, now: float) -> None:
        if self._vol_acc:
            acc, self._vol_acc = self._vol_acc, 0.0
            try:
                hypr.output_volume(int(round(acc)))
            except Exception as e:
                print(f"jam volume failed: {e}", flush=True)
        for i in range(16):
            self._flash[i] *= FLASH_DECAY
        # _hits carries monotonic strike times — the `now` param is
        # the main loop's epoch clock, a different timeline
        mono = time.monotonic()
        while self._hits and mono - self._hits[0][2] > 1.2:
            self._hits.pop(0)

    # -- LEDs -------------------------------------------------------------------

    def update_pads(self) -> None:
        for i in range(16):
            fam = kits.FAMILY_COLOR[kits.FAMILY[i]]
            r, g, b = (c * GUIDE_DIM for c in fam)
            if self._flash[i] > 0.02:
                kc = kits.KITS[self._kit]["color"]
                f = self._flash[i]
                r = r * (1 - f) + kc[0] * f
                g = g * (1 - f) + kc[1] * f
                b = b * (1 - f) + kc[2] * f
            self.dev.set_pad_rgb(i, r, g, b)

    def update_groups(self) -> None:
        for gi in range(8):
            if gi < len(kits.KITS):
                c = kits.KITS[gi]["color"]
                dim = 1.0 if gi == self._kit else 0.18
                self.dev.set_group_rgb(gi, *(x * dim for x in c))
            else:
                self.dev.set_group_rgb(gi, 0, 0, 0)

    def update_buttons(self) -> None:
        # PAD MODE lit = DynVel active. The LED is single-color
        # hardware — white is the only cyan it knows. Values are raw
        # LED counts (CONTROL idles at 30): half of that is a clear
        # but unobtrusive indicator.
        self.dev.set_button_led("pad_mode",
                                35 if self._padmode == "dyn" else 0)
        # transport/display LEDs belong to the control and audio
        # modes — whatever they last lit would otherwise stay frozen
        # on the unit for the whole jam session (the green PLAY glow
        # was exactly that). Jam doesn't use them: dark.
        for name in ("play", "rec", "erase", "restart", "grid"):
            self.dev.set_button_led(name, 0)
        for i in range(1, 9):
            self.dev.set_button_led(f"display{i}", 0)

    # -- screens ------------------------------------------------------------------

    def draw_left(self, c: lcd.Canvas, t: float) -> None:
        """The kit name, big and centered — the one thing you actually
        glance at mid-groove. The transient knob-edit readout appears
        at the bottom only while sound-designing."""
        name = kits.KITS[self._kit]["name"]
        w = len(name) * (self.font.width + 1)
        c.text((lcd.WIDTH - w) // 2,
               (lcd.HEIGHT - self.font.height) // 2 - 4,
               name, self.font)
        # last-edit readout: what the knobs are doing, so sound
        # design isn't flying blind — transient, never clutters idle
        if time.monotonic() - self._edit_flash < 2.0 \
                and self._last_hit_pad >= 0:
            edits = self._edits[self._kit][self._last_hit_pad]
            if edits:
                txt = " ".join(f"{k[:3]}{v:.1f}" if k in ("tune", "decay")
                               else f"{k[:3]}{v:+.1f}"
                               for k, v in sorted(edits.items()))
                c.text(4, lcd.HEIGHT - self.font_s.height - 3,
                       txt[:26], self.font_s)

    def draw_right(self, c: lcd.Canvas, t: float) -> None:
        """Oscilloscope of the master bus with phosphor persistence —
        you see the waveform of what you just struck — plus a stereo
        peak strip down the right edge."""
        wave = self.engine.scope_wave()
        pos = self.engine._scope_pos
        # reassemble circular buffer, decimate to columns
        ordered = np.concatenate((wave[pos:], wave[:pos]))
        h, pw = self._phos.shape
        step = len(ordered) / pw
        self._phos *= 0.72                       # phosphor fade
        mid = lcd.HEIGHT // 2
        # auto-gain: drums decay fast — scale the trace to whatever
        # is on screen so even ghost notes draw a shape, capped so
        # silence doesn't blow up noise
        peak = float(np.max(np.abs(ordered))) if len(ordered) else 0.0
        agc = 1.0 / max(0.25, peak)
        span = (mid - 4) * min(agc, 2.2)
        for x in range(pw):
            a, b = int(x * step), max(int(x * step) + 1,
                                      int((x + 1) * step))
            seg = ordered[a:b]
            if len(seg) == 0:
                continue
            lo = mid - int(float(seg.min()) * span)
            hi = mid - int(float(seg.max()) * span)
            lo = max(1, min(lcd.HEIGHT - 2, lo))
            hi = max(1, min(lcd.HEIGHT - 2, hi))
            for yy in range(min(hi, lo), max(hi, lo) + 1):
                self._phos[yy, x] = 1.0
        for yy in range(h):
            row = self._phos[yy]
            for x in range(pw):
                if row[x] > 0.5:
                    c.set(x, yy)
        # center line — the only furniture; the scope is the star
        for x in range(0, pw, 4):
            c.set(x, mid)

    def draw_info(self, c: lcd.Canvas, half: int) -> None:
        if half == 0:
            # the pad map: 16 rectangles in the physical layout, each
            # naming its sound — full screen, because this is what
            # the peek is FOR. A pad flashing under a hit inverts.
            cw, ch = lcd.WIDTH // 4, lcd.HEIGHT // 4
            for i in range(16):
                col, row = i % 4, i // 4
                x, y = col * cw, row * ch
                hot = self._flash[i] > 0.15
                if hot:
                    c.fill_rect(x + 1, y + 1, cw - 2, ch - 2)
                else:
                    c.frame_rect(x + 1, y + 1, cw - 2, ch - 2)
                label = kits.pad_label(self._kit, i)
                tw = len(label) * (self.font_s.width + 1)
                c.text(x + (cw - tw) // 2,
                       y + (ch - self.font_s.height) // 2,
                       label, self.font_s, on=not hot)
        else:
            mode = "DYNVEL" if self._padmode == "dyn" else "FIXVEL"
            c.text(4, 4, f"kit: {kits.KITS[self._kit]['name']}",
                   self.font_s)
            c.text(4, 16, f"PAD MODE btn = {mode}", self.font_s)
            c.text(4, 28, "A-H = kits", self.font_s)
            c.text(4, 40, "jog = vol, knob7 = drive", self.font_s)
            c.text(4, 52, "knobs 1-6 edit last hit", self.font_s)

    def draw_splash_left(self, c: lcd.Canvas) -> None:
        c.buf[:] = self._logo

    @staticmethod
    def _paint_logo(c: lcd.Canvas) -> None:
        """Graffiti JAM filling the whole screen: chunky italic block
        letters with a hard 3D extrusion — at 1bpp depth reads only
        through a separating dark gap, so the word is composed as a
        pixel SET: extrusion = shape shifted minus the dilated shape
        (the 1px ring stays dark), face painted over it. Baseline
        bounce, aerosol mist around the letters. Jam is not part of
        the HYPR branding — it gets its own wall."""
        letters, lean_k, gap = "JAM", 6, 13
        sx, sy = 12, 8
        bounces = (-3, 3, -1)
        pitch = 5 * sx + gap
        total = 3 * pitch - gap
        x0 = (lcd.WIDTH - total) // 2 - 2
        y0 = (lcd.HEIGHT - 7 * sy) // 2 - 1
        shape = set()
        x = x0
        for i, ch in enumerate(letters):
            g = lcd.LOGO_FONT[ch]
            bounce = bounces[i]
            for row, bits in enumerate(g):
                lean = int((6 - row) * lean_k / 6)
                for col, b in enumerate(bits):
                    if b == "1":
                        for ddx in range(sx):
                            for ddy in range(sy):
                                shape.add((x + col * sx + lean + ddx,
                                           y0 + row * sy + bounce + ddy))
            x += pitch
        dil = shape | {(x + dx, y + dy) for x, y in shape
                       for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1))}
        for x, y in {(x + 4, y + 4) for x, y in shape} - dil:
            c.set(x, y, True)                       # extrusion fringe
        for x, y in shape:
            c.set(x, y, True)                       # the face
        # spray mist: sparse deterministic aerosol around the word
        xs = [p[0] for p in shape]
        ys = [p[1] for p in shape]
        left, right = min(xs) - 30, max(xs) + 30
        top, bottom = min(ys) - 16, max(ys) + 22
        for yy in range(lcd.HEIGHT):
            for xx in range(lcd.WIDTH):
                if (xx * 31 + yy * 17 + xx * yy) % 211 < 2 \
                        and (xx, yy) not in dil \
                        and left < xx < right \
                        and top < yy < bottom:
                    c.set(xx, yy, True)

    def draw_splash_anim(self, c: lcd.Canvas, t: float) -> None:
        """The 4x4 pad grid rippling in the middle, notes flying off
        the pads in every direction — the machine making music. The
        physics is dictated by the 4:1 screen: vertical flight exits
        in milliseconds, so the fan is elliptical — directions read
        as all-around but speeds sideways outlive speeds up. Notes
        are a stateless deterministic cadence (no per-frame state):
        even pad coverage by construction — tying spawns to the
        ripple wavefront clusters them on single pads, measured."""
        s, gap = 11, 3
        gw = 4 * (s + gap) - gap
        gx = (lcd.WIDTH - gw) // 2
        gy = (lcd.HEIGHT - gw) // 2
        for i in range(16):
            col, row = i % 4, i // 4
            x, y = gx + col * (s + gap), gy + row * (s + gap)
            phase = (t * 2.2 - (col + row) * 0.18) % 1.6
            if phase < 0.28:
                c.fill_rect(x, y, s, s)
            elif phase < 0.55:
                c.frame_rect(x, y, s, s)
                c.fill_rect(x + 4, y + 4, s - 8, s - 8)
            else:
                c.frame_rect(x, y, s, s)
        cxg, cyg = gx + gw // 2, gy + gw // 2
        cadence = 0.15
        n0 = int(t / cadence)
        for n in range(n0 - 24, n0 + 1):
            born = n * cadence
            age = t - born
            if age < 0.02 or age > 3.0:
                continue
            pad = (n * 5 + 3) % 16
            col, row = pad % 4, pad // 4
            px = gx + col * (s + gap) + s // 2
            py = gy + row * (s + gap) + s // 2
            h = (n * 73 + 17) % 100 / 100.0
            h2 = (n * 37 + 5) % 100 / 100.0
            h3 = (n * 53 + 29) % 100 / 100.0
            px += int((h3 - 0.5) * 9)
            py += int((h2 - 0.5) * 9)
            dx, dy = px - cxg, py - cyg
            base = math.atan2(dy, dx) if (dx or dy) else -math.pi / 2
            ang = base + (h - 0.5) * 2.0
            spd = 30 + h2 * 26
            vx = math.cos(ang) * spd
            vy = math.sin(ang) * spd * 0.28 - 3
            x = px + vx * age + math.sin(age * 5 + n) * 2.4
            y = py + vy * age - 5
            if not (-8 < x < lcd.WIDTH + 4
                    and -12 < y < lcd.HEIGHT + 4):
                continue                    # flown off — never pop
            for nrow, bits in enumerate(
                    _NOTE8 if n % 3 else _NOTE4):
                for ncol, b in enumerate(bits):
                    if b == "#":
                        c.set(int(x) + ncol, int(y) + nrow, True)
