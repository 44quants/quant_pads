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

from . import engine, hypr, kits, lcd, maschine, ui

JAM_CONFIG = os.path.expanduser("~/.config/quant_pads/jam.toml")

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

# A single MK2 report can move a knob by up to four ticks.
KNOB_TICKS = 8
KNOB_IDLE = 0.18

# idle pad guide: fraction of family color shown at rest
GUIDE_DIM = 0.5
FLASH_FADE = 0.166      # seconds for a hit flash to fall to 1/e
SPARK_FADE = 0.035      # its white core, so a repeated hit always pops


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
    __slots__ = ("hist", "armed", "fired_at", "pressure",
                 "peak", "baseline",
                 "stable_ref", "stable_since", "smooth", "smooth_at",
                 "pending", "strike")

    def __init__(self):
        self.hist: list[tuple[float, float]] = []
        self.armed = True
        self.fired_at = 0.0
        self.pressure = 0.0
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
        self._switch_interval = None
        self.engine = engine.Engine(lookahead=0.0)
        self._kit = kits.DEFAULT_KIT
        self._pst = [_PadState() for _ in range(16)]
        # (velocity, strike time) per pad. The glow is derived when painting:
        # fading it in place could overwrite a strike landing meanwhile.
        self._flash = [(0.0, 0.0)] * 16
        self._last_vel = 0.0
        self.on_hit = lambda: None   # wakes the display loop
        self._vol_acc = 0.0
        self._turns = {}
        self._phos = np.zeros((lcd.HEIGHT, 224),
                              dtype=np.float32)   # scope phosphor
        self._cfg = self._load_cfg()
        # Start each session with continuous dynamics. PAD MODE toggles
        # fixed velocity and keeps the choice across mode changes.
        self._padmode = "dyn"
        self._prev_p = [0.0] * 16
        self._recent: list[tuple[float, int, float]] = []  # xtalk feed
        self._drive = 1.0            # knob-7 master drive, session-only
        self._last_hit_pad = -1
        self._pinned = -1
        self._gain_mode = False
        self._erase_until = 0.0
        # Mirrored pads share presets. Cache absolute gains separately so
        # the HID strike path only needs a lookup, even for edited pads.
        self._gain_db = [[0.0] * 16 for _ in kits.KITS]
        self._gains = [[p["gain"] for p in kit["pads"]] for kit in kits.KITS]
        # per-(kit, pad) knob-edit offsets — session-only sound design
        self._edits = [[{} for _ in range(16)] for _ in kits.KITS]
        self._edit_flash = 0.0
        self._edit_text = ""
        self._meters = [0.0, 0.0]

    def _load_cfg(self) -> dict:
        cfg = {"velocity_mode": "slope", "slope_ref": SLOPE_REF,
               "vel_gamma": VEL_GAMMA, "master": engine.MASTER_GAIN,
               "fixed_velocity": 1.0, "fixvel_min_slope": FIXVEL_MIN_SLOPE}
        try:
            with open(JAM_CONFIG, "rb") as fh:
                loaded = tomllib.load(fh)
            for key, value in loaded.items():
                # A zero or quoted slope_ref would raise on every single hit.
                if key != "velocity_mode" and isinstance(cfg.get(key), (str, float)) \
                        and not (type(value) in (int, float) and 0 < value < math.inf):
                    print(f"jam.toml: ignoring {key} = {value!r}", flush=True)
                    continue
                cfg[key] = value
        except FileNotFoundError:
            pass
        except (OSError, ValueError) as e:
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
        self._turns.clear()
        self._erase_until = 0.0
        try:
            self.engine.stop()
        finally:
            self._restore_interval()

    # -- input -------------------------------------------------------------------

    def _xtalk_limit(self, idx, hit, confirmed):
        # An open hat played under a kick can be much quieter. Only
        # relax the ratio after a second rise beyond the noise band.
        pads = kits.KITS[self._kit]["pads"]
        if confirmed and pads[idx]["kw"].get("open_hat") and pads[hit[1]]["label"] == "KICK":
            return hit[2] * 0.16
        return hit[2] * XTALK_RATIO

    def _xtalk(self, idx: int, slope: float, now: float, confirmed=False):
        """Board-shake crosstalk: a hard strike vibrates the whole
        unit, and shaken neighbors edge within milliseconds of the
        real hit. The discriminator is simultaneity PLUS weakness —
        an intentional double (the kick+crash accent) is comparable
        force on both pads, membrane shake is a fraction of it.
        Returns the suppressing hit (t, pad, slope) or None."""
        cutoff = now - XTALK_MS / 1000
        self._recent = [h for h in self._recent if h[0] >= cutoff]
        for h in self._recent:
            if h[1] != idx and slope < self._xtalk_limit(idx, h, confirmed):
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
                self._last_vel = st.strike.velocity
                self._flash[idx] = self._last_vel, self._flash[idx][1]
            st.strike = None
        st.pressure = p
        prev_p = self._prev_p[idx]
        self._prev_p[idx] = p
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
            st.peak = 0.0 if p <= RESET_P else p
            return
        # resting IS stability: pressure sitting inside a narrow band
        # for 120ms is a finger at rest whatever its level — the
        # strike/re-arm arithmetic can never prove it (a sustained
        # rest above the re-arm level is indistinguishable from a
        # strike's peak otherwise, and the pad dies after one hit).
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
            st.peak = p
            # snap the baseline to the proven rest level. The EMA
            # would take ~130ms to converge here on its own, and
            # until it did the strike edge would sit inside the
            # resting pressure — the first strike after a deep lean
            # eaten, exactly what must never happen
            st.baseline = st.smooth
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
            xt = self._xtalk(idx, slope, now, confirmed=continuation > 0)
            if xt is not None:
                st.pending = (now, p, max(minimum, self._xtalk_limit(idx, xt, confirmed=True)))
                if self._cfg.get("debug_velocity"):
                    print(f"jam xtalk: pad{idx} slope={slope:.0f}/s "
                          f"suppressed by pad{xt[1]} slope={xt[2]:.0f}/s "
                          f"dt={1000 * (now - xt[0]):.1f}ms", flush=True)
                return
            st.fired_at = now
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
            xt = self._xtalk(idx, slope, now, confirmed=continuation > 0)
            if xt is not None:
                fired = False
                st.pending = (now, p, max(FIXVEL_MIN_SLOPE, self._xtalk_limit(idx, xt, confirmed=True)))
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
            self._recent.append((now, idx, slope))
            self._fire(idx, vel, now)

    def on_pad(self, idx: int, down: bool, pressure: float) -> None:
        """Threshold events exist too — but the strike already fired
        from the pressure stream; nothing to do here in v1."""

    def reset_input(self) -> None:
        """Forget held pads. Without a release report, the first strike
        afterwards would be measured against a finger that has long gone."""
        self._pst = [_PadState() for _ in range(16)]
        self._prev_p = [0.0] * 16
        self._recent = []

    def _target(self):
        return self._pinned if self._pinned >= 0 else self._last_hit_pad

    def _feedback(self, text):
        self._edit_text = text
        self._edit_flash = time.monotonic()

    def _gain_text(self, pad):
        if pad < 0:
            return "Gain: hit a pad"
        return f"P{maschine.PAD_LABELS[pad]}  GAIN  {self._gain_db[self._kit][pad]:+.1f} dB"

    def _erase_kit(self):
        now = time.monotonic()
        if now >= self._erase_until:
            self._erase_until = now + 2.0
            return
        self._erase_until = 0.0
        kit = self._kit
        pads = kits.KITS[kit]["pads"]
        self._edits[kit] = [{} for _ in pads]
        self._gain_db[kit] = [0.0] * len(pads)
        self._gains[kit] = [p["gain"] for p in pads]
        self._feedback(f"Kit {chr(65+kit)} restored")

    def on_button(self, name: str, down: bool) -> None:
        if not down:
            return
        if name == "erase":
            self._turns.clear()
            self._erase_kit()
            return
        if name != "shift":
            self._erase_until = 0.0
        if name.startswith("group_"):
            gi = ord(name[-1].lower()) - ord("a")
            if 0 <= gi < len(kits.KITS):
                self._turns.clear()
                self._kit = gi
                self._edit_text = ""
                print(f"jam: kit {kits.KITS[gi]['name']}",
                      flush=True)
        elif name.startswith("display"):
            self._turns.clear()
            pad = self._target()
            if name == "display7":
                self._gain_mode = not self._gain_mode
                self._feedback(self._gain_text(pad) if self._gain_mode
                               else f"Master drive  {self._drive:.2f}x")
            elif pad < 0:
                self._feedback("Hit a pad first")
            elif name == "display8":
                self._pinned = -1 if self._pinned >= 0 else pad
                self._feedback(f"Pinned P{maschine.PAD_LABELS[pad]}"
                               if self._pinned >= 0 else "Follow last hit")
            elif name[-1] in "123456":
                param = _KNOB_PARAMS[int(name[-1])]
                self._edits[self._kit][pad].pop(param, None)
                self._feedback(f"P{maschine.PAD_LABELS[pad]}  {param.upper()}  RESET")
        elif name == "pad_mode":
            self._padmode = "dyn" if self._padmode == "fix" else "fix"
            print(f"jam: pad mode {self._padmode.upper()}VEL",
                  flush=True)

    def knob_steps(self, idx: int, delta: int) -> int:
        """Count net travel, retaining overshoot only within the same turn."""
        now = time.monotonic()
        # Master drive and brightness stay global while pads are changing.
        target = self._target() if idx <= 6 or (idx == 7 and self._gain_mode) else None
        last, previous, ticks = self._turns.get(idx, (0.0, None, 0))
        if now - last >= KNOB_IDLE or previous != target:
            ticks = 0
        ticks += delta
        steps = ticks // KNOB_TICKS if ticks >= 0 else -(-ticks // KNOB_TICKS)
        self._turns[idx] = (now, target, ticks - steps * KNOB_TICKS)
        return steps

    def on_encoder(self, idx: int, delta: int) -> None:
        if idx == 0:
            # jog: master volume — the same gesture as Hypr Audio, so
            # the hand never has to relearn. Resolved through the
            # omarchy script -> OSD, like the keyboard's keys
            self._vol_acc += delta * 0.6
            return
        delta = self.knob_steps(idx, delta)
        if not delta:
            return
        self._erase_until = 0.0
        pad = self._target()
        if idx == 7 and self._gain_mode:
            if pad >= 0:
                levels = self._gain_db[self._kit]
                levels[pad] = min(12.0, max(-60.0, levels[pad] + delta * 0.5))
                base = kits.KITS[self._kit]["pads"][pad]["gain"]
                self._gains[self._kit][pad] = base * 10 ** (levels[pad] / 20)
            self._feedback(self._gain_text(pad))
            return
        if idx == 7:
            # knob 7: master bus drive into the soft clipper — the
            # glue control, 0.4..1.6 around the configured center
            self._drive = min(1.6, max(0.4, self._drive + delta * 0.02))
            self.engine.master = self._cfg["master"] * self._drive
            self._feedback(f"Master drive  {self._drive:.2f}x")
            return
        if 1 <= idx <= 6 and pad >= 0:
            # Maschine-style: knobs edit the last-hit pad's voice.
            # Endless encoders => accumulated offsets per (kit, pad);
            # multiplicative for tune/decay, additive for the rest.
            # Voices ignore kwargs they don't know (**_), so one map
            # serves every voice: attack, snappy, drive, pan as exists.
            param = _KNOB_PARAMS.get(idx)
            if param is None:
                return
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
            value = (f"{edit[param]:.2f}x" if param in ("tune", "decay")
                     else f"{edit[param]:+.2f}")
            self._feedback(f"P{maschine.PAD_LABELS[pad]}  {param.upper()}  {value}")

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
                            self._gains[self._kit][idx], when)
        self._last_vel = vel
        self._flash[idx] = vel, time.monotonic()
        self._last_hit_pad = idx
        self.on_hit()

    # -- per-tick (main loop) -------------------------------------------------

    def tick(self, now: float) -> None:
        if self._vol_acc:
            steps = round(self._vol_acc)
            self._vol_acc -= steps  # keep the fraction for slow turns
            hypr.nudge_volume(steps)

    # -- LEDs -------------------------------------------------------------------

    def _glow(self, pad: int, fade: float = FLASH_FADE) -> float:
        vel, struck = self._flash[pad]
        return max(0.25, vel) * math.exp((struck - time.monotonic()) / fade) if vel else 0.0

    def update_pads(self) -> None:
        """A strike starts white hot and cools through the kit color."""
        color = kits.KITS[self._kit]["color"]
        full = maschine.LED_MAX / max(color)
        for i in range(16):
            rest = kits.FAMILY_COLOR[kits.FAMILY[i]]
            glow, spark = self._glow(i), 90 * self._glow(i, SPARK_FADE)
            self.dev.set_pad_rgb(i, *(
                r * GUIDE_DIM * (1 - glow) + k * full * glow + spark
                for r, k in zip(rest, color)))

    def update_groups(self) -> None:
        for gi in range(8):
            if gi < len(kits.KITS):
                c = kits.KITS[gi]["color"]
                dim = 1.0 if gi == self._kit else 0.18
                self.dev.set_group_rgb(gi, *(x * dim for x in c))
            else:
                self.dev.set_group_rgb(gi, 0, 0, 0)

    def update_buttons(self) -> None:
        # PAD MODE lit = FixVel active. The LED is single-color
        # hardware — white is the only cyan it knows. Values are raw
        # LED counts (CONTROL idles at 30): half of that is a clear
        # but unobtrusive indicator.
        self.dev.set_button_led("pad_mode",
                                35 if self._padmode == "fix" else 0)
        # App shares the active player's PLAY LED with Control.
        self.dev.set_button_led("erase", 35 if time.monotonic() < self._erase_until else 0)
        for name in ("rec", "restart", "grid"):
            self.dev.set_button_led(name, 0)
        for i in range(1, 7):
            self.dev.set_button_led(f"display{i}", 0)
        self.dev.set_button_led("display7", 35 if self._gain_mode else 0)
        self.dev.set_button_led("display8", 35 if self._pinned >= 0 else 0)

    # -- screens ------------------------------------------------------------------

    def draw_left(self, c: lcd.Canvas, t: float) -> None:
        f = self.font_s
        # The little pad map tracks both hands, including simultaneous hits.
        # Squares burst to the size of the strike and shrink as it fades.
        for i in range(16):
            x, y = 3 + i%4*15, 3 + i//4*15
            c.frame_rect(x, y, 12, 12)
            size = 2 * round(6 * min(1, self._glow(i) * 1.1))
            if i == self._target():
                size = max(4, size)
            if size:
                c.fill_rect(x + 6 - size//2, y + 6 - size//2, size, size)
        mode = "DYN" if self._padmode == "dyn" else "FIX"
        ui.badge(c, 68, 3, 54, f"KIT {chr(65+self._kit)}", f)
        bus = "PAD GAIN" if self._gain_mode else f"DRV {self._drive:.2f}x"
        ui.label(c, 125, 5, 128, f"{mode}  {bus}", f, "right")
        ui.label(c, 69, 20, 183, kits.KITS[self._kit]["name"], self.font)
        c.fill_rect(69, 40, 184, 1)
        pad = self._target()
        if time.monotonic() < self._erase_until:
            ui.badge(c, 68, 47, 186, f"ERASE again resets {chr(65+self._kit)}", f)
        elif self._edit_text and time.monotonic() - self._edit_flash < 2:
            ui.badge(c, 68, 47, 186, self._edit_text, f)
        elif pad >= 0:
            target = "PIN" if self._pinned >= 0 else "P"
            db = self._gain_db[self._kit][pad]
            ui.label(c, 69, 45, 116, f"{target}{maschine.PAD_LABELS[pad]} "
                     f"{kits.pad_label(self._kit, pad)}", f)
            ui.label(c, 187, 45, 66, f"{db:+.1f}dB", f, "right")
            ui.meter(c, 69, 57, 184, 5, self._last_vel)
        else:
            c.text(69, 49, "Hold SHIFT for help", f)

    def draw_right(self, c: lcd.Canvas, t: float) -> None:
        """Scope with persistent peaks. Pack whole rows in NumPy so dense
        waveforms cost the same as silence on the display thread."""
        wave = self.engine.scope_wave()
        pos = self.engine._scope_pos
        ordered = np.concatenate((wave[pos:], wave[:pos]))
        h, w = self._phos.shape
        cuts = np.arange(w)*len(ordered)//w
        scale = (h//2-4) / max(1/2.2, float(np.max(np.abs(ordered))))
        top = h//2 - (np.maximum.reduceat(ordered, cuts)*scale).astype(int)
        bottom = h//2 - (np.minimum.reduceat(ordered, cuts)*scale).astype(int)
        rows = np.arange(h)[:, None]
        self._phos *= 0.72
        self._phos[(rows >= top) & (rows <= bottom)] = 1
        pixels = self._phos > 0.5
        pixels[8::8, 16::32] = True
        pixels[1:4, 16::32] = pixels[-4:-1, 16::32] = True
        if not np.any(ordered):
            pixels[h//2, 1::2] = False
        frame = np.frombuffer(c.buf, dtype=np.uint8).reshape(h, lcd.ROW_BYTES)
        frame[:, :w//8] = np.packbits(pixels, axis=1)
        c.fill_rect(226, 2, 1, 60)
        for i, peak in enumerate(self.engine.peaks()):
            x = 231 + i*13
            self._meters[i] = max(peak, self._meters[i]*0.89)
            for k in range(12):
                lit = self._meters[i] >= 10**((-36 + 3*k)/20)
                c.fill_rect(x if lit else x+3, 47-k*4, 9 if lit else 3, 3 if lit else 1)
            c.text(x+1, 54, "LR"[i], self.font_s)

    def draw_info(self, c: lcd.Canvas, half: int) -> None:
        f = self.font_s
        pad = self._target()
        kit = chr(65+self._kit)
        now = time.monotonic()
        if half == 0:
            buttons = ["Reset"] * 4
            knobs = ["Tune", "Decay", "Attack", "Snappy"]
            reset = f"ERASE twice resets kit {kit}"
            if now < self._erase_until:
                reset = f"Press ERASE to reset kit {kit}"
            lines = [
                "A-H pick a kit. Hit a pad." if self._pinned < 0
                else f"Pad {maschine.PAD_LABELS[pad]} stays selected",
                "Shape sound with knobs 1-6",
                "Button above resets its knob",
                reset,
            ]
        else:
            buttons = ["Reset", "Reset", "Master" if self._gain_mode else "Gain",
                       "Unpin" if self._pinned >= 0 else "Pin"]
            knobs = ["Drive", "Pan", "Gain" if self._gain_mode else "Master", "Dim/Lk"]
            lines = [
                "Turn 7 for pad volume" if self._gain_mode else "Press 7 for pad volume",
                "Press 7 for master drive" if self._gain_mode else "Then turn knob 7 to adjust",
                "8 lets you edit other pads" if self._pinned >= 0
                else "Press 8 to keep pad selected",
                "Jog volume  CONTROL mode",
            ]
            if self._edit_text and now - self._edit_flash < 2 and now >= self._erase_until:
                lines[-1] = self._edit_text
        ui.rails(c, f, buttons, knobs)
        for i, line in enumerate(lines):
            ui.label(c, 2, 13 + 9*i, 252, line, f, "center")
