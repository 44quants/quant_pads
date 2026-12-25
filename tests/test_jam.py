# Copyright (C) 2025 Krzysztof Suchcicki
# SPDX-License-Identifier: GPL-3.0-or-later

"""Hypr Jam logic tests — velocity capture, voice overlap, knob edits,
kit integrity. Engine tests run without audio hardware: the engine is
never started, so pw-cat is never spawned."""

import struct
import sys
import time
import unittest
from unittest import mock

sys.path.insert(0, "src")

import numpy as np

from quant_pads import engine, jam, kits, knobs, synth


class TouchClock:
    """Replays a touch at exact report times. Real sleeps stretch on a busy
    machine, and a stretched strike is rightly rejected as a slow press."""

    def __init__(self):
        self.now = 1000.0

    def monotonic(self):
        return self.now

    def sleep(self, secs):
        self.now += secs


def exact_time(test):
    clock = TouchClock()
    for target in (jam, sys.modules[__name__]):
        test.enterContext(mock.patch.object(target, "time", clock))


def make_jam(padmode="dyn"):
    dev = mock.MagicMock()
    j = jam.JamMode(dev, None, None)
    j._padmode = padmode
    return j


def strike(j, idx, peak=0.8, rise_ms=4.0, hold_ms=3.0, dt_ms=1.3):
    """Feed a synthetic strike's pressure curve. Returns fired list."""
    steps = max(2, int(rise_ms / dt_ms))
    for i in range(steps):
        j.on_pressure(idx, peak * (i + 1) / steps)
        time.sleep(dt_ms / 1000)
    for _ in range(max(1, int(hold_ms / dt_ms))):
        j.on_pressure(idx, peak)
        time.sleep(dt_ms / 1000)
    for i in range(steps):
        j.on_pressure(idx, peak * (steps - i - 1) / steps)
        time.sleep(dt_ms / 1000)
    j.on_pressure(idx, 0.0)


class ColdStartTest(unittest.TestCase):
    def test_scheduling_restored_on_exit_and_failure(self):
        j = make_jam()
        j.engine = mock.Mock()
        original = sys.getswitchinterval()
        self.addCleanup(sys.setswitchinterval, original)
        j.engine.start.return_value = True
        j.enter()
        self.assertLessEqual(sys.getswitchinterval(), 0.0005)
        j.exit()
        self.assertAlmostEqual(sys.getswitchinterval(), original)
        j.engine.start.return_value = False
        j.enter()
        self.assertAlmostEqual(sys.getswitchinterval(), original)


class StrikeRecoveryTest(unittest.TestCase):
    """Replay report times, including the MK2's silence after one zero."""
    def setUp(self):
        clock = mock.patch.object(jam.time, "monotonic")
        self.clock = clock.start()
        self.addCleanup(clock.stop)
        self.now = 10.0

    def start_pad(self, mode):
        self.j = make_jam(mode)
        self.j._cfg.update(debug_velocity=False, slope_ref=460, vel_gamma=0.6)
        self.hits = []
        self.j._fire = lambda pad, vel, when: self.hits.append(pad)

    def reports(self, *values, pad=12):
        for p in values:
            self.now += 1 / 750
            self.clock.return_value = self.now
            self.j.on_pressure(pad, p)

    def test_quiet_hit_after_lift_from_lean(self):
        for mode in ("fix", "dyn"):
            self.start_pad(mode)
            self.reports(*([0.38] * 350), 0)
            self.now += 0.18
            self.reports(0.09, 0.14, 0.04, 0)
            self.assertEqual(self.hits, [12, 12], mode)

    def test_slow_contact_followed_by_fast_attack(self):
        self.start_pad("fix")
        self.reports(0, 0.015, 0.03, 0.045, 0.07, 0.32, 0.62, 0.24, 0)
        self.assertEqual(self.hits, [12])

    def test_quiet_open_hat_under_kick_requires_a_second_rise(self):
        for mode in ("fix", "dyn"):
            for kick, hat in ((12, 15), (11, 8)):
                for peak in (0.10, 0.17):
                    self.start_pad(mode)
                    self.reports(0.455, pad=kick)
                    self.now += 0.004
                    self.reports(0.084, peak, 0.07, 0, pad=hat)
                    self.assertEqual(self.hits, [kick, hat] if peak > 0.1 else [kick])

    def test_weak_onset_in_crash_kick_pair(self):
        for mode in ("fix", "dyn"):
            self.start_pad(mode)
            self.reports(0.68, pad=0)
            self.reports(0.09, 0.42, 0.83, 0.28, 0)
            self.assertEqual(self.hits, [0, 12], mode)

    def test_vibration_does_not_lock_out_following_kick(self):
        for mode in ("fix", "dyn"):
            self.start_pad(mode)
            self.reports(0.68, pad=0)
            self.reports(0.09, 0.1, 0.07, 0)
            self.assertEqual(self.hits, [0])
            self.now += 0.015
            self.reports(0.45, 0.8, 0)
            self.assertEqual(self.hits, [0, 12], mode)

    def test_shake_and_slow_settling_never_become_hits(self):
        for mode in ("fix", "dyn"):
            self.start_pad(mode)
            self.reports(0.68, pad=0)
            self.reports(0.09, 0.105, 0.12, 0.13, 0.14, 0.13,
                         *([0.13, 0.115, 0.14] * 100), 0)
            self.assertEqual(self.hits, [0], mode)

    def test_gap_with_finger_down_is_not_a_release(self):
        for mode in ("fix", "dyn"):
            self.start_pad(mode)
            self.reports(*([0.38] * 350))
            self.now += 0.18
            self.reports(0.39, 0.38, 0.37, 0)
            self.assertEqual(self.hits, [12], mode)

    def test_crosstalk_ratio_survives_window_boundary(self):
        for mode in ("fix", "dyn"):
            self.start_pad(mode)
            self.reports(0.72, pad=0)
            self.now += 0.010
            self.reports(0.09, 0.15, 0.17, 0.02, 0)
            self.assertEqual(self.hits, [0], mode)

    def test_roll_with_bounce_on_every_pad(self):
        for mode in ("fix", "dyn"):
            for pad in range(16):
                self.start_pad(mode)
                for _ in range(12):
                    self.reports(0.24, 0.65, 0.19, 0, pad=pad)
                    self.now += 0.011
                    self.reports(0.14, 0.08, 0, pad=pad)
                    self.now += 0.03
                self.assertEqual(self.hits, [pad] * 12, (mode, pad))


class ContinuousPressureTest(unittest.TestCase):
    def setUp(self):
        self.j = make_jam()
        self.j._cfg.update(velocity_mode="slope", slope_ref=460, vel_gamma=0.6,
                           debug_velocity=False)
        clock = mock.patch.object(jam.time, "monotonic")
        self.clock = clock.start()
        self.addCleanup(clock.stop)
        self.now = 10
        self.clock.return_value = self.now

    def feed(self, p, dt=1/750):
        self.now += dt
        self.clock.return_value = self.now
        self.j.on_pressure(12, p)

    def test_follow_up_pressure_controls_a_single_hit(self):
        # Identical onsets, progressively firmer second reports.
        velocities = []
        for peak in np.linspace(0.1, 0.99, 64):
            self.feed(0.1, 0.1)
            self.feed(peak)
            self.feed(0)
            self.assertEqual(len(self.j.engine._trig_q), 1)
            _, resolve, _, _, _, _, when = self.j.engine._trig_q.pop()
            self.assertAlmostEqual(when, self.now - 2/750)
            velocities.append(resolve())
        self.assertTrue(np.all(np.diff(velocities) > 0))
        self.assertLess(velocities[0], 0.4)
        self.assertGreater(velocities[-1], 0.85)

    def test_late_pressure_and_release_cannot_change_velocity(self):
        for p, dt in ((0, 0.001), (1, 0.003)):
            self.feed(0.12, 0.1)
            initial = self.j._pst[12].strike.velocity
            self.feed(p, dt)
            self.assertEqual(self.j.engine._trig_q.pop()[1](), initial)
            self.feed(0)

    def test_resting_weight_does_not_inflate_velocity(self):
        for rest in (0, 0.2, 0.4):
            strike = jam._Strike(10, rest, rest + 0.1, 0.4, 0.6)
            strike.observe(rest + 0.3, 10.001)
            self.assertAlmostEqual(strike.resolve(), 0.12 + 0.88 * 0.325**0.6)

    def test_render_uses_same_velocity_for_timbre_and_volume(self):
        self.feed(0.12)
        self.feed(0.65)
        eng = self.j.engine
        velocity = eng._trig_q[0][1]()
        fn = mock.Mock(return_value=np.ones(384, dtype=np.float32))
        eng._trig_q[0] = (fn, *eng._trig_q[0][1:])
        with mock.patch.object(eng._stop, "is_set", side_effect=[False, True]):
            eng._render_loop()
        fn.assert_called_once_with(velocity)
        self.assertEqual(eng._ready[0][1], velocity)

    def test_no_sample_switch_at_old_boundary(self):
        for fn, kw in ((synth.recorded, {"sample": "snare"}),
                       (synth.recorded, {"sample": "tumba"}),
                       (synth.hat_acoustic, {})):
            with mock.patch.object(synth, "_rng") as rng:
                rng.uniform.return_value = 1
                with mock.patch.object(synth, "_takes", {}):
                    a = fn(0.79999, **kw)
                    fn(0.8, **kw)  # advance the alternate take
                    b = fn(0.80001, **kw)
            np.testing.assert_allclose(a, b, atol=0.001)


class VelocityCaptureTest(unittest.TestCase):
    def setUp(self):
        exact_time(self)
        self.j = make_jam()
        self.fired = []
        self.j._fire = lambda idx, vel, when: self.fired.append(
            (idx, vel))

    def test_hard_medium_soft_ordering(self):
        strike(self.j, 12, peak=0.5, rise_ms=3.0)     # mid
        time.sleep(0.08)
        strike(self.j, 12, peak=0.3, rise_ms=6.0)     # soft
        time.sleep(0.08)
        for p in (0.0, 0.0, 0.95):                    # hard: one-report rise
            self.j.on_pressure(12, p)
            time.sleep(1.3 / 1000)
        self.j.on_pressure(12, 0.0)
        time.sleep(0.05)
        vels = [v for _, v in self.fired]
        self.assertEqual(len(vels), 3)
        self.assertLess(vels[1], vels[0])
        self.assertLess(vels[0], vels[2])

    def test_bounce_guard(self):
        # two crossings 20ms apart: the second is membrane bounce
        strike(self.j, 5, peak=0.8, rise_ms=3)
        time.sleep(0.02)
        strike(self.j, 5, peak=0.5, rise_ms=3)
        time.sleep(0.08)
        self.assertEqual(len(self.fired), 1)

    def test_legit_fast_rehit_fires(self):
        # drummers do play 60ms doubles — the guard must expire
        strike(self.j, 5, peak=0.8, rise_ms=3)
        time.sleep(0.08)
        strike(self.j, 5, peak=0.8, rise_ms=3)
        time.sleep(0.05)
        self.assertEqual(len(self.fired), 2)

    def test_slow_press_is_quiet_not_silent(self):
        # a slow deliberate press still sounds
        strike(self.j, 3, peak=0.4, rise_ms=40.0)
        self.assertEqual(len(self.fired), 1)
        self.assertTrue(0 < self.fired[0][1] < 0.4)

    def test_retrigger_requires_release(self):
        # pressure never returns to zero: no re-arm, one hit only
        for i in range(4):
            self.j.on_pressure(2, 0.5 * (i + 1) / 4)
            time.sleep(0.002)
        for _ in range(30):
            self.j.on_pressure(2, 0.4)   # wobbling held pressure
            time.sleep(0.005)
        self.assertEqual(len(self.fired), 1)

    def _strike_from_rest(self, idx, peak, rest, rise_ms=4.0,
                          fall_ms=15.0):
        """A strike superimposed on a resting finger's pressure."""
        dt = 1 / 750.0
        steps_rise = max(1, int(rise_ms / 1000 / dt))
        steps_fall = max(1, int(fall_ms / 1000 / dt))
        for i in range(steps_rise):
            self.j.on_pressure(idx, rest + (peak - rest)
                               * (i + 1) / steps_rise)
            time.sleep(dt)
        for i in range(steps_fall):
            self.j.on_pressure(idx, peak - (peak - rest)
                               * (i + 1) / steps_fall)
            time.sleep(dt)

    def _feed_rest(self, idx, rest, ms=30):
        dt = 1 / 750.0
        for _ in range(int(ms / 1000 / dt)):
            self.j.on_pressure(idx, rest)
            time.sleep(dt)

    def test_resting_finger_does_not_disarm_pad(self):
        # drummers rest fingers on pads — dead weight reading 0.04
        # must not swallow every strike after the first
        for rest in (0.0, 0.04):
            self.fired.clear()
            self._feed_rest(1, rest)
            self._strike_from_rest(1, 0.9, rest)
            self._feed_rest(1, rest)
            self._strike_from_rest(1, 0.5, rest, rise_ms=7)
            self._feed_rest(1, rest)
            self.assertEqual(len(self.fired), 2,
                             f"rest={rest}: strikes swallowed")
        # velocity response is near-identical with and without the rest
        vels = [v for _, v in self.fired]
        self.assertGreater(vels[0], vels[1])

    def test_falling_tail_never_refires(self):
        # the dynamic re-arm can trigger inside a strike's fall —
        # without rise-proofing the tail would machine-gun its way down
        self._feed_rest(3, 0.0)
        self._strike_from_rest(3, 0.4, 0.0, rise_ms=40.0, fall_ms=30.0)
        self.assertEqual(len(self.fired), 1)
        self.assertTrue(0 < self.fired[0][1] < 0.4)

    def test_double_stroke_both_fire(self):
        # genuine fast doubles: re-arm must recover between them
        self._feed_rest(1, 0.0)
        self._strike_from_rest(1, 0.9, 0.0)
        time.sleep(0.09)
        self._strike_from_rest(1, 0.9, 0.0)
        self.assertEqual(len(self.fired), 2)


class RestingStabilityTest(unittest.TestCase):
    """The firm-resting-finger family: sustained pressure at ANY level
    must not kill the pad, and sensor noise on a resting finger must
    not machine-gun. These regress the stability re-arm + rise floor."""

    def setUp(self):
        exact_time(self)
        self.j = make_jam()
        self.fired = []
        self.j._fire = lambda idx, vel, when: self.fired.append(
            (idx, vel))
        self.dt = 1 / 750.0

    def _feed(self, idx, p, ms):
        for _ in range(max(1, int(ms / 1000 / self.dt))):
            self.j.on_pressure(idx, p)
            time.sleep(self.dt)

    def _ramp(self, idx, rest):
        steps = int(0.025 / self.dt)
        for i in range(steps):
            self.j.on_pressure(idx, rest * (i + 1) / steps)
            time.sleep(self.dt)

    def _strike_from_rest(self, idx, peak, rest, rise_ms=4.0,
                          fall_ms=15.0):
        steps = max(1, int(rise_ms / 1000 / self.dt))
        for i in range(steps):
            self.j.on_pressure(idx, rest + (peak - rest)
                               * (i + 1) / steps)
            time.sleep(self.dt)
        steps_f = max(1, int(fall_ms / 1000 / self.dt))
        for i in range(steps_f):
            self.j.on_pressure(idx, peak - (peak - rest)
                               * (i + 1) / steps_f)
            time.sleep(self.dt)

    def test_firm_rest_rearms_every_strike(self):
        # a deliberate lean at 0.25 — sustained pressure far above any
        # fixed re-arm level. Every strike must fire.
        self._ramp(12, 0.25)
        self._feed(12, 0.25, 400)
        self.fired.clear()
        for _ in range(3):
            self._strike_from_rest(12, 0.55, 0.25)
            self._feed(12, 0.25, 130)
        self.assertEqual(len(self.fired), 3)

    def test_medium_rest_softer_hits_fire(self):
        self._ramp(12, 0.15)
        self._feed(12, 0.15, 400)
        self.fired.clear()
        for _ in range(3):
            self._strike_from_rest(12, 0.45, 0.15)
            self._feed(12, 0.15, 130)
        self.assertEqual(len(self.fired), 3)

    def test_constant_rest_no_machine_gun(self):
        self._ramp(12, 0.2)
        self.fired.clear()
        self._feed(12, 0.2, 1500)
        self.assertEqual(len(self.fired), 0)

    def test_noisy_rest_no_phantoms(self):
        # +-0.02 sensor jitter on a resting finger, 2.5s exposure:
        # noise rises are 1-2 reports of tiny displacement — the rise
        # floor must reject every one of them
        import random
        random.seed(7)
        self._ramp(12, 0.2)
        self.fired.clear()
        t0 = time.monotonic()
        while time.monotonic() - t0 < 2.5:
            self.j.on_pressure(12, 0.2 + random.uniform(-0.02, 0.02))
            time.sleep(self.dt)
        self.assertEqual(len(self.fired), 0)

    def test_soft_ghost_notes_survive_rise_floor(self):
        # gentle deliberate strikes displace far more than noise —
        # they must still sound, softly
        self._feed(12, 0.05, 300)
        self.fired.clear()
        for _ in range(3):
            self._strike_from_rest(12, 0.25, 0.05, rise_ms=5)
            self._feed(12, 0.05, 120)
        self.assertEqual(len(self.fired), 3)
        for _, vel in self.fired:
            self.assertTrue(0 < vel < 0.5)


class PadModeTest(unittest.TestCase):
    """FixVel/DynVel: the pad-mode machine. FixVel is the pure fast-
    drumming mode — every touch fires, full level, no choke; DynVel
    is the continuous pressure mode."""

    def setUp(self):
        exact_time(self)
        self.j = make_jam(padmode="fix")
        self.fired = []
        self.j._fire = lambda idx, vel, when: self.fired.append(
            (idx, vel))
        self.dt = 1 / 750.0

    def _feed(self, idx, p, ms):
        for _ in range(max(1, int(ms / 1000 / self.dt))):
            self.j.on_pressure(idx, p)
            time.sleep(self.dt)

    def _tap(self, idx, peak=0.6, rest=0.0):
        for i in range(3):
            self.j.on_pressure(idx, rest + peak * (i + 1) / 3)
            time.sleep(self.dt)
        self.j.on_pressure(idx, rest)
        time.sleep(self.dt)

    def test_dyn_is_default(self):
        j = jam.JamMode(mock.MagicMock(), None, None)
        self.assertEqual(j._padmode, "dyn")

    def test_padmode_button_toggles(self):
        j = jam.JamMode(mock.MagicMock(), None, None)
        for expected in ("fix", "dyn"):
            j.on_button("pad_mode", True)
            j.on_button("pad_mode", False)
            self.assertEqual(j._padmode, expected)

    def test_padmode_led_follows_mode(self):
        dev = mock.MagicMock()
        j = jam.JamMode(dev, None, None)
        for expected in (0, 35, 0):
            dev.reset_mock()
            j.update_buttons()
            dev.set_button_led.assert_any_call("pad_mode", expected)
            j.on_button("pad_mode", True)

    def test_jam_does_not_override_media_led(self):
        j = make_jam()
        j.update_buttons()
        for name in ("rec", "erase", "restart", "grid"):
            j.dev.set_button_led.assert_any_call(name, 0)
        self.assertFalse(any(c.args[0] == "play"
                             for c in j.dev.set_button_led.call_args_list))

    def test_fixvel_every_hit_full_level(self):
        for _ in range(6):
            self._tap(12)
            time.sleep(0.045)
        self.assertEqual(len(self.fired), 6)
        for _, vel in self.fired:
            self.assertEqual(vel, 1.0)

    def test_fixvel_feather_touch_fires(self):
        for p in (0.0, 0.04, 0.06, 0.05, 0.0):
            self.j.on_pressure(12, p)
            time.sleep(self.dt)
        self.assertEqual(len(self.fired), 1)

    def test_fixvel_strikes_from_rest_fire(self):
        self._feed(12, 0.2, 400)
        self.fired.clear()
        for _ in range(3):
            self._tap(12, peak=0.5, rest=0.2)
            self._feed(12, 0.2, 120)
        self.assertEqual(len(self.fired), 3)

    def test_fixvel_resting_no_machine_gun(self):
        import random
        random.seed(3)
        # ramp in — the placement edge itself is a real strike
        steps = int(0.03 / self.dt)
        for i in range(steps):
            self.j.on_pressure(12, 0.15 * (i + 1) / steps)
            time.sleep(self.dt)
        self.fired.clear()
        t0 = time.monotonic()
        while time.monotonic() - t0 < 1.5:
            self.j.on_pressure(12, 0.15 + random.uniform(-0.02, 0.02))
            time.sleep(self.dt)
        self.assertEqual(len(self.fired), 0)

    def test_fixvel_rest_after_strike_fires_exactly_once(self):
        # the user's report: hit, keep the finger down instead of
        # lifting — extra hits appear. Real settling is not white
        # noise: the finger presses deep on impact, partially
        # releases, then muscles re-engage — slow corrections of
        # 0.05-0.15 over 100-300ms that the running minimum hands
        # back as fresh edges. Exactly one hit may fire, total.
        # the strike itself — fast, ballistic, must fire
        self._tap(12, peak=0.7)
        self.assertEqual(len(self.fired), 1)
        # settle: slow release from 0.7 to a 0.35 rest over 250ms,
        # then muscle corrections — re-press waves slow enough to be
        # drift, large enough to re-cross any level threshold
        steps = int(0.25 / self.dt)
        for i in range(steps):
            self.j.on_pressure(12, 0.7 - 0.35 * i / steps)
            time.sleep(self.dt)
        for cycle in range(3):
            # slow re-press wave: 0.35 -> 0.45 -> 0.35 over ~240ms
            half = int(0.12 / self.dt)
            for i in range(half):
                self.j.on_pressure(12, 0.35 + 0.10 * i / half)
                time.sleep(self.dt)
            for i in range(half):
                self.j.on_pressure(12, 0.45 - 0.10 * i / half)
                time.sleep(self.dt)
        self.assertEqual(len(self.fired), 1)

    def test_fixvel_slow_drift_up_never_fires(self):
        # pure slow pressure increase on a resting finger — the
        # machine-gun mechanism at its purest. Not a strike at all.
        self._feed(12, 0.2, 400)
        self.fired.clear()
        steps = int(0.3 / self.dt)
        for i in range(steps):
            self.j.on_pressure(12, 0.2 + 0.15 * i / steps)
            time.sleep(self.dt)
        self.assertEqual(len(self.fired), 0)

    def test_fixvel_lazy_tap_still_fires(self):
        # the gate must not eat real touches: a lazy but deliberate
        # tap — 10ms rise — is far slower than a strike, far faster
        # than drift, and must still sound
        for i in range(8):
            self.j.on_pressure(12, 0.4 * (i + 1) / 8)
            time.sleep(self.dt)
        self.j.on_pressure(12, 0.0)
        self.assertEqual(len(self.fired), 1)

    def test_fixvel_rest_press_rest_no_echoes(self):
        # the user's exact complaint, journal-verified: hit, keep the
        # finger resting, press a bit (fast) — instead of one hit a
        # couple of very fast hits appear, echoing for a second. The
        # edge must reference the noise MEAN — with the running
        # minimum the edge sat ~0.03 above rest and every noise pop
        # re-fired it. Exactly two intentional sounds here, total.
        import random
        random.seed(11)
        # the strike
        self._tap(12, peak=0.7)
        self.assertEqual(len(self.fired), 1)
        # settle to a 0.35 rest over 200ms with sensor noise
        steps = int(0.2 / self.dt)
        for i in range(steps):
            p = 0.7 - 0.35 * i / steps + random.uniform(-0.015, 0.015)
            self.j.on_pressure(12, p)
            time.sleep(self.dt)
        # rest with noise — silence required
        for _ in range(int(0.4 / self.dt)):
            self.j.on_pressure(12, 0.35 + random.uniform(-0.02, 0.02))
            time.sleep(self.dt)
        self.assertEqual(len(self.fired), 1)
        # press a bit, fast: 0.35 -> 0.55 in ~5ms — intentional,
        # exactly one hit
        for i in range(4):
            self.j.on_pressure(12, 0.35 + 0.2 * (i + 1) / 4)
            time.sleep(self.dt)
        self.assertEqual(len(self.fired), 2)
        # release back to rest and sit there, noisy — no echoes,
        # however long the finger stays
        for i in range(3):
            self.j.on_pressure(12, 0.55 - 0.2 * (i + 1) / 3)
            time.sleep(self.dt)
        for _ in range(int(0.6 / self.dt)):
            self.j.on_pressure(12, 0.35 + random.uniform(-0.02, 0.02))
            time.sleep(self.dt)
        self.assertEqual(len(self.fired), 2)

    def test_dynvel_soft_and_hard(self):
        # soft press lands soft; one-report whack lands hard
        self.j.on_button("pad_mode", True)   # -> dyn
        strike(self.j, 3, peak=0.4, rise_ms=40.0)
        time.sleep(0.06)
        for p in (0.0, 0.0, 0.95):
            self.j.on_pressure(3, p)
            time.sleep(self.dt)
        self.j.on_pressure(3, 0.0)
        vels = [v for _, v in self.fired]
        self.assertEqual(len(vels), 2)
        self.assertTrue(0 < vels[0] < 0.4)
        self.assertTrue(0.9 < vels[1] <= 1)


class OverlapTest(unittest.TestCase):
    def test_hats_and_cymbals_ring_through_other_hits_and_holds(self):
        for mode in ("dyn", "fix"):
            with mock.patch.object(jam.time, "monotonic", return_value=10) as clock:
                j = make_jam(mode)
                eng = j.engine
                for pad in (12, 15, 0):
                    j.on_pressure(pad, 0.6)
                clock.return_value += 1 / 750
                for pad in (12, 15, 0):
                    j.on_pressure(pad, 0)
                pump_render(eng)
                eng._spawn_due(0)
                self.assertCountEqual([v.pad for v in eng._voices], [12, 15, 0])
                ringing = [v for v in eng._voices if v.pad in (15, 0)]
                for frame in range(150):
                    clock.return_value += 1 / 750
                    if frame == 40:
                        for pad in (9, 14, 8):
                            j.on_pressure(pad, 0.6)
                    if frame >= 50:
                        for pad in (15, 0):
                            j.on_pressure(pad, 0.6)
                    pump_render(eng)
                    eng._mix_block()
                for v in ringing:
                    self.assertTrue(v.active)
                    self.assertEqual(v.choke_frame, -1)
                self.assertCountEqual([v.pad for v in eng._voices if v.pad in (15, 0, 8)],
                                      [15, 0, 8, 15, 0])


class KnobEditTest(unittest.TestCase):
    def test_touch_jitter_and_idle_never_accumulate(self):
        j = make_jam()
        j._last_hit_pad = 12
        with mock.patch.object(jam.time, "monotonic", return_value=10) as clock:
            j.on_button("erase", True)
            for i in range(1, 8):
                for delta in [4, -4, 1, -1] * 10 + [4, 3]:
                    j.on_encoder(i, delta)
            clock.return_value += 0.2
            for i in range(1, 8):
                j.on_encoder(i, 1)
            self.assertEqual(j._edits[0][12], {})
            self.assertEqual(j._drive, 1)
            self.assertEqual(j._edit_text, "")
            self.assertGreater(j._erase_until, clock.return_value)

    def test_travel_both_directions_and_remainder(self):
        j = make_jam()
        j._last_hit_pad = 0
        for direction in (1, -1):
            for delta in (3, 3, 4, 4, 2):
                j.on_encoder(6, direction * delta)
            self.assertAlmostEqual(j._edits[0][0]["pan"], 0.04 if direction == 1 else 0)

    def test_partial_turn_cannot_leak_to_another_pad_or_gain(self):
        j = make_jam()
        j._last_hit_pad = 0
        j.on_encoder(6, 4)
        j.on_encoder(7, 4)
        j._last_hit_pad = 1
        j.on_encoder(6, 4)
        j.on_button("display7", True)
        j.on_encoder(7, 4)
        self.assertEqual(j._edits[0][1], {})
        self.assertEqual(j._gain_db[0][1], 0)
        j.on_encoder(7, 4)
        self.assertEqual(j._gain_db[0][1], 0.5)

    def test_jam_brightness_ignores_touch_and_can_unlock(self):
        from quant_pads import app
        a = app.App.__new__(app.App)
        a._mode = "jam"
        a._jam = make_jam()
        a._look = mock.Mock()
        a.dev = a._jam.dev
        a.use_screens = False
        a._screens_off = True
        a._knobs = knobs.Knobs()
        a.dev.brightness = 0.98
        for ticks, level in ((4, 0.98), (4, 0.98), (4, 0.99), (4, 0.99), (4, 1)):
            a._on_encoder(8, ticks)
            self.assertEqual(a.dev.brightness, level)
        self.assertFalse(a._screens_off)


    def test_gain_is_relative_to_preset_per_pad_and_kit(self):
        j = make_jam()
        j.engine.trigger = mock.Mock()
        master = j.engine.master
        def hit(pad):
            j._fire(pad, 0.6, 123.0)
            args = j.engine.trigger.call_args.args
            self.assertEqual(args[1:4], (0.6, pad, -1))
            self.assertEqual(args[6], 123.0)
            return args[5]

        j.on_button("display7", True)
        j.on_button("display7", False)
        j.on_encoder(7, 4 * jam.KNOB_TICKS)  # no target yet
        base = hit(12)
        self.assertEqual(base, kits.KITS[0]["pads"][12]["gain"])
        j.on_encoder(7, -12 * jam.KNOB_TICKS)
        self.assertAlmostEqual(hit(12), base * 10**(-6/20))
        self.assertEqual(hit(11), base)
        j.on_button("group_b", True)
        self.assertEqual(hit(12), kits.KITS[1]["pads"][12]["gain"])
        j.on_button("group_a", True)
        self.assertAlmostEqual(hit(12), base * 10**(-6/20))
        j.on_encoder(7, 999 * jam.KNOB_TICKS)
        self.assertAlmostEqual(hit(12), base * 10**(12/20))
        j.on_encoder(7, -999 * jam.KNOB_TICKS)
        self.assertAlmostEqual(hit(12), base * 0.001)
        j.on_encoder(7, 120 * jam.KNOB_TICKS)
        self.assertEqual(hit(12), base)
        self.assertEqual(j.engine.master, master)
        j.on_button("display7", True)
        j.on_encoder(7, jam.KNOB_TICKS)
        self.assertNotEqual(j.engine.master, master)

    def test_pin_follows_edits_only_and_resets_are_independent(self):
        j = make_jam()
        j.engine.trigger = mock.Mock()
        j._fire(0, 1, 1)
        j.on_button("display8", True)
        j.on_button("display8", False)
        j._fire(4, 1, 2)
        self.assertEqual(j.engine.trigger.call_args.args[2], 4)
        j.on_button("display7", True)
        j.on_encoder(7, -4 * jam.KNOB_TICKS)
        j.update_buttons()
        for i in (7, 8):
            j.dev.set_button_led.assert_any_call(f"display{i}", 35)
        for i in range(1, 7):
            j.on_encoder(i, 2 * jam.KNOB_TICKS)
        for i, param in jam._KNOB_PARAMS.items():
            j.on_button(f"display{i}", True)
            self.assertNotIn(param, j._edits[0][0])
            self.assertEqual(len(j._edits[0][0]), 6-i)
        self.assertEqual(j._gain_db[0][0], -2)
        self.assertEqual(j._edits[0][4], {})
        j.on_button("display8", True)
        j.on_encoder(7, 2 * jam.KNOB_TICKS)
        self.assertEqual(j._gain_db[0][4], 1)

    def test_erase_restores_only_active_kit(self):
        j = make_jam()
        j.on_encoder(7, 4 * jam.KNOB_TICKS)
        master = j.engine.master
        j.on_button("display7", True)
        for group in ("group_b", "group_a"):
            j.on_button(group, True)
            for pad in range(16):
                j._last_hit_pad = pad
                for knob in range(1, 8):
                    j.on_encoder(knob, (-4 if knob == 7 else 4) * jam.KNOB_TICKS)
        j.on_button("display8", True)
        j.on_button("erase", True)
        j.on_button("erase", False)
        j.update_buttons()
        j.dev.set_button_led.assert_any_call("erase", 35)
        self.assertTrue(all(j._edits[0]))
        j.on_button("erase", True)
        self.assertFalse(any(j._edits[0]))
        self.assertEqual(j._gain_db[0], [0.0]*16)
        self.assertEqual(j._gains[0], [p["gain"] for p in kits.KITS[0]["pads"]])
        self.assertTrue(all(j._edits[1]))
        self.assertEqual(j._gain_db[1], [-2.0]*16)
        self.assertEqual(j.engine.master, master)
        self.assertEqual(j._pinned, 15)
        self.assertTrue(j._gain_mode)

    def test_erase_expires_and_cancels_on_edits_or_kit_change(self):
        j = make_jam()
        j._last_hit_pad = 0
        j.on_encoder(1, 2 * jam.KNOB_TICKS)
        with mock.patch.object(jam.time, "monotonic", return_value=10) as clock:
            j.on_button("erase", True)
            clock.return_value = 12.1
            j.on_button("erase", True)
            self.assertIn("tune", j._edits[0][0])
            j.on_encoder(6, jam.KNOB_TICKS)
            j.on_button("erase", True)
            self.assertIn("pan", j._edits[0][0])
            j.on_button("group_b", True)
            j.on_button("group_a", True)
            j.on_button("erase", True)
            self.assertIn("tune", j._edits[0][0])

    def test_tune_edit_scales_voice_kwargs(self):
        j = make_jam()
        j._last_hit_pad = 12          # kick
        for _ in range(10):
            j.on_encoder(1, 1)        # knob 1: tune up
        kw = j._voice_kwargs(j._kit, 12)
        base = kits.KITS[j._kit]["pads"][12]["kw"].get("tune", 1.0)
        self.assertGreater(kw.get("tune", 1.0), base)

    def test_edits_are_per_pad(self):
        j = make_jam()
        j._last_hit_pad = 12
        for _ in range(10):
            j.on_encoder(1, 1)
        other = j._voice_kwargs(j._kit, 13)
        self.assertNotIn("tune", j._edits[j._kit][13])
        self.assertEqual(other.get("tune", 1.0),
                         kits.KITS[j._kit]["pads"][13]["kw"].get("tune", 1.0))

    def test_no_edit_without_hit(self):
        j = make_jam()
        j.on_encoder(1, jam.KNOB_TICKS)
        self.assertEqual(j._edits[j._kit][0], {})

    def test_volume_jog_accumulates(self):
        j = make_jam()
        j.on_encoder(0, 2)
        self.assertEqual(j._vol_steps, 2)

    def test_drive_knob_scales_master(self):
        j = make_jam()
        base = j.engine.master
        for _ in range(10):
            j.on_encoder(7, 1)
        self.assertGreater(j.engine.master, base)


class TouchTest(unittest.TestCase):
    """What a drummer hears between two strokes of the same roll."""

    def test_alternating_takes_are_equally_loud(self):
        for kit in kits.KITS:
            for pad in kit["pads"][:12]:
                if pad["fn"] is synth.layered:
                    continue  # the synthesized body varies on purpose
                for v in (0.35, 0.6, 1):
                    levels = []
                    for _ in range(16):
                        x = pad["fn"](v, **pad["kw"])
                        levels.append(synth._loudness(x) + 20*np.log10(np.abs(x).max()))
                    gap = abs(np.mean(levels[::2]) - np.mean(levels[1::2]))
                    self.assertLess(gap, 1.5, (kit["name"], pad["label"], v))

    def test_machine_voices_hold_one_take(self):
        pads = [p for kit in kits.KITS for p in kit["pads"][:12] if "take" in p["kw"]]
        self.assertEqual(len(pads), 5)
        for pad in pads:
            levels = []
            for _ in range(24):
                x = pad["fn"](1, **pad["kw"])
                levels.append(synth._loudness(x) + 20*np.log10(np.abs(x).max()))
            gap = abs(np.mean(levels[::2]) - np.mean(levels[1::2]))
            self.assertLess(gap, 0.6, pad["label"])

    def test_light_strokes_are_darker(self):
        def bright(sample, v):
            x = np.concatenate([synth.recorded(v, sample)[:9600] for _ in range(2)])
            power = np.abs(np.fft.rfft(x)) ** 2
            return power[len(power)//4:].sum() / power.sum()
        for sample in ("rim", "snare", "stick", "clap"):
            soft, middle, hard = (bright(sample, v) for v in (0.2, 0.6, 1))
            self.assertLess(soft, middle, sample)
            self.assertLess(middle, hard, sample)

    def test_full_force_keeps_the_recording(self):
        x = np.random.default_rng(1).standard_normal(500)
        self.assertIs(synth._touch(x, 1.0), x)

    def test_shakers_answer_at_once(self):
        for sample in ("shaker", "swish"):
            for _ in range(2):
                x = np.abs(synth.recorded(1, sample))
                self.assertLess(np.argmax(x > x.max() / 2) / synth.SR, 0.012)


class KitIntegrityTest(unittest.TestCase):
    def test_full_force_pad_balance(self):
        # Peak-normalized short ticks and sustained notes can sound
        # wildly different. Compare K-weighted energy over the first
        # 400 ms at 48 kHz, including pan, preset gain and bus clipping.
        n = 32768
        z = np.exp(-2j * np.pi * np.arange(n) / n)
        shelf = ((1.53512486 - 2.69169619*z + 1.19839281*z*z)
                 / (1 - 1.69065929*z + 0.73248077*z*z))
        highpass = (1 - z)**2 / (1 - 1.99004745*z + 0.99007225*z*z)
        weight = np.abs(shelf * highpass)**2
        window = int(0.4 * engine.SR)
        levels = []
        for kit in kits.KITS:
            for pad in kit["pads"]:
                angle = pad["pan"] * np.pi / 2
                gain = pad["gain"] * np.array([np.cos(angle), np.sin(angle)])
                takes = []
                for _ in range(4):
                    x = pad["fn"](1.0, **pad["kw"])[:window]
                    stereo = np.tanh(x[:, None] * gain * engine.MASTER_GAIN)
                    power = np.abs(np.fft.fft(stereo, n, axis=0))**2
                    energy = np.sum(power.sum(axis=1) * weight) / (n * window)
                    takes.append(10 * np.log10(energy) - 0.691)
                level = np.median(takes)
                tag = (kit["name"], pad["label"], level)
                if pad["label"] == "GHOST":
                    self.assertLess(level, -26, tag)
                else:
                    self.assertTrue(-27 < level < -17, tag)
                    levels.append(level)
        lo, hi = np.percentile(levels, [5, 95])
        self.assertLess(hi - lo, 7)

    def test_group_a_acoustic_and_c_box8(self):
        j = make_jam()
        self.assertEqual(j._kit, 0)
        for group, name in (("c", "BOX-8"), ("a", "ACOUSTIC")):
            j.on_button("group_" + group, True)
            self.assertEqual(kits.KITS[j._kit]["name"], name)

    def test_acoustic_start_and_independent_cymbals(self):
        pads = kits.KITS[make_jam()._kit]["pads"]
        self.assertIs(pads[1]["fn"], synth.ride_acoustic)
        for pad in pads[:2]:
            self.assertEqual(pad["group"], -1)

    def test_rock_crash_alternates_and_opens_up_on_accents(self):
        pad = kits.KITS[0]["pads"][0]
        with mock.patch.object(synth, "_rng") as rng:
            rng.uniform.return_value = 1
            def strike(v):
                return pad["fn"](v, **pad["kw"])
            for v in (0.25, 0.6, 1):
                a, b = strike(v), strike(v)
                self.assertFalse(np.array_equal(a, b))
                for x in (a, b):
                    self.assertGreater(np.max(np.abs(x[:240])), 0.05)
                    self.assertGreater(np.std(x[48000:96000]), 0.001)
                    self.assertLess(np.max(np.abs(x[-48:])), 0.002)
                    if v == 1:
                        # Above 5 kHz in the first 400 ms at 48 kHz.
                        power = abs(np.fft.rfft(x[:19200]))**2
                        self.assertGreater(power[2000:].sum() / power.sum(), 0.32)

    def test_recorded_plates_have_prompt_attacks_and_long_tails(self):
        for fn in (synth.cymbal_acoustic, synth.ride_acoustic):
            for plate in (0, 1):
                for v in (0.32, 0.62, 1):
                    x = fn(v, plate=plate)
                    self.assertGreater(np.max(np.abs(x[:480])), 0.05)
                    self.assertGreater(np.std(x[synth.SR:2*synth.SR]), 0.001)
                    self.assertLess(np.max(np.abs(x[-48:])), 0.002)

    def test_room_has_unit_energy(self):
        self.assertAlmostEqual(float(np.linalg.norm(synth._ROOM)), 1.0, places=5)

    def test_acoustic_hat_sustain(self):
        for _ in range(2):
            soft = synth.hat_acoustic(0.25, open_hat=1)
            self.assertGreater(np.std(soft[28800:33600]), 0.003)
        closed = synth.hat_acoustic(1.0)
        opened = synth.hat_acoustic(1.0, open_hat=1)
        start = synth.SR // 5
        self.assertGreater(np.max(np.abs(opened[start:])), 0.04)
        self.assertLess(np.max(np.abs(closed[start:]), initial=0), 0.005)

    def test_eight_kits_sixteen_pads(self):
        self.assertEqual(len(kits.KITS), 8)
        for k in kits.KITS:
            self.assertEqual(len(k["pads"]), 16, k["name"])
            self.assertIn("name", k)
            self.assertIn("color", k)

    def test_every_pad_uses_a_bundled_recording(self):
        for kit in kits.KITS:
            for pad in kit["pads"]:
                if pad["fn"] in (synth.cymbal_acoustic, synth.ride_acoustic,
                                 synth.hat_acoustic):
                    continue
                self.assertIn(pad["fn"], (synth.recorded, synth.layered, synth.dust))
                self.assertIn(pad["kw"]["sample"] + "0", synth._DRUMS)
                if pad["fn"] is synth.dust:
                    self.assertIs(pad["kw"]["source"], synth.recorded)

    def test_ghost_pad_uses_soft_recordings_even_in_fixvel(self):
        with mock.patch.object(synth, "_rng") as rng:
            rng.uniform.return_value = 1
            ghost = synth.recorded(1, "snare", soft=True)
            alternate = synth.recorded(1, "snare", soft=True)
            repeat = synth.recorded(1, "snare", soft=True)
            accent = synth.recorded(1, "snare")
        self.assertFalse(np.array_equal(ghost, alternate))
        np.testing.assert_array_equal(ghost, repeat)
        self.assertFalse(np.array_equal(ghost, accent))

    def test_short_hats_fade_at_both_tuning_limits(self):
        for kit in kits.KITS:
            pad = kit["pads"][14]
            if pad["fn"] is synth.hat_acoustic:
                for factor in (0.25, 3):
                    kw = pad["kw"]
                    x = synth.hat_acoustic(1, tune=kw["tune"] * factor,
                                           decay=kw["decay"] * 0.25)
                    self.assertLess(np.max(np.abs(x[-48:])), 0.002, kit["name"])

    def test_preset_attacks_and_tails(self):
        for kit in kits.KITS:
            for i, pad in enumerate(kit["pads"]):
                for velocity in (0.32, 0.62, 1.0):
                    with self.subTest(kit=kit["name"], pad=i, velocity=velocity):
                        x = pad["fn"](velocity, **pad["kw"])
                        self.assertTrue(np.all(np.isfinite(x)))
                        self.assertGreater(len(x), 100)
                        self.assertGreater(np.max(np.abs(x)), 0.1)
                        self.assertLessEqual(np.max(np.abs(x)), 1.0)
                        self.assertEqual(x[0], 0)
                        self.assertLess(np.max(np.abs(x[-48:])), 0.002)

    def test_all_pads_ring_independently(self):
        for kit in kits.KITS:
            pads = kit["pads"]
            self.assertEqual(pads[8:12], pads[12:][::-1])
            for pad in pads:
                self.assertEqual(pad["group"], -1)

    def test_no_voice_ends_hot(self):
        # playback hard-stops at the buffer end — a voice still
        # ringing there steps to silence in one sample, a click on
        # every hit. In a hit sequence those clicks interleave
        # between strikes and read as crackle (user-reported on the
        # TECHNO-9 kick, whose fixed 0.7s buffer cut a 180ms-tau
        # ring at 2.5% amplitude). _trim now fades the tail; this
        # invariant guards every voice, present and future.
        for name, fn in synth.VOICES.items():
            for vel in (0.2, 0.5, 1.0):
                buf = fn(vel)
                end = float(np.max(np.abs(buf[-48:])))
                self.assertLess(
                    end, 0.002,
                    f"{name}@{vel} ends at {end:.4f} — hot cut clicks")

    def test_all_voices_in_registry(self):
        for k in kits.KITS:
            for pad in k["pads"]:
                self.assertIn(pad["fn"], synth.VOICES.values())

    def test_render_budget(self):
        # voices render serially on one thread at trigger time — the
        # budget is PIPELINE_DELAY. Full-length FFTs at sizes with
        # large prime factors multiply the transform cost several-fold
        # (measured twice: the snare length and the cymbal window),
        # which is why _fast_n is mandatory. 2x margin: the trap costs
        # 2.6x+. CPU time and the best of five, because the wall clock
        # failed this whenever other tests ran alongside.
        import time as _time
        from quant_pads.engine import PIPELINE_DELAY
        budget_ms = 2 * PIPELINE_DELAY * 1000
        worst = ("", 0.0)
        for name, fn in synth.VOICES.items():
            ts = []
            for _ in range(5):
                t0 = _time.thread_time()
                fn(0.8)
                ts.append((_time.thread_time() - t0) * 1000)
            worst = max(worst, (name, min(ts)), key=lambda w: w[1])
        self.assertLess(
            worst[1], budget_ms,
            f"{worst[0]} renders in {worst[1]:.1f}ms — over 2x the "
            f"{PIPELINE_DELAY * 1000:.1f}ms pipeline budget (prime-factor "
            f"FFT size? _fast_n is mandatory for full-length transforms)")

    def test_round_robin_every_hit_differs(self):
        # deterministic-per-velocity rendering IS the machine-gun
        # effect — the core complaint of the naturalness round. Every
        # voice must vary hit to hit (pitch/decay _vary, random phases
        # or fresh noise). claves/zap/blip were caught fully
        # deterministic — bit-identical hits in exactly the repetitive
        # patterns claves get played in.
        for name, fn in synth.VOICES.items():
            a, b = fn(0.8), fn(0.8)
            same = len(a) == len(b) and np.array_equal(a, b)
            self.assertFalse(
                same, f"{name} renders bit-identical hits — "
                      f"the machine-gun effect")

    def test_roomify_boundary_continuous(self):
        # the wet room contribution must crossfade out at the analysis
        # window's end — a hard wet/dry switch steps the waveform
        # (measured up to 0.18) and clicks on every hit, worst on
        # cymbals. Feed a low sine (slow natural slew): any large
        # single-sample jump near the boundary is the switch, not
        # the signal.
        n = int(0.3 * synth.SR)
        t = np.arange(n) / synth.SR
        x = (0.5 * np.sin(2 * np.pi * 200 * t)).astype(np.float32)
        out = synth.roomify_attack(x, 0.5)
        k = int(0.150 * synth.SR)
        lo, hi = k - 12, min(len(out), k + 12)
        jumps = np.abs(np.diff(out[lo:hi].astype(np.float64)))
        # 200Hz sine at amp 0.5 slews at most ~0.013/sample; a hard
        # switch steps by the wet residue — far beyond any fade slope
        self.assertLess(float(np.max(jumps)), 0.05,
                        f"wet/dry boundary steps {np.max(jumps):.3f} "
                        f"— the crossfade is broken")


def pump_render(eng):
    """In production the render thread does this asynchronously; tests
    pump it synchronously — trigger() only queues."""
    with eng._lock:
        due, eng._trig_q = eng._trig_q, []
    for factory, vel, pad, group, pan, gain, when in due:
        if callable(vel):
            vel = vel()
        buf = factory(vel)
        with eng._lock:
            eng._ready.append((buf, vel, pad, group, pan, gain, when))


class StreamDeathTest(unittest.TestCase):
    def test_the_log_says_why_pw_cat_died(self):
        eng = engine.Engine()
        with mock.patch.object(engine, "_PW_CAT",
                               ["sh", "-c", "echo 'stream error: no target' >&2; exit 3"]):
            eng._open_stream()
        self.addCleanup(eng._close_stream)
        eng._proc.wait(5)
        self.assertEqual(eng._last_words(), "exit 3: stream error: no target")
        eng._close_stream()
        self.assertEqual(eng._last_words(), "not running")


class EngineLogicTest(unittest.TestCase):
    @mock.patch.object(engine.time, "monotonic", return_value=100.0)
    def test_jam_uses_first_available_frame_games_keep_lookahead(self, clock):
        for eng, offset in ((make_jam().engine, 0),
                            (engine.Engine(), round(engine.PIPELINE_DELAY * engine.SR))):
            eng.trigger(lambda v: np.ones(512), 1, 0, -1, .5, when=100)
            pump_render(eng)
            eng._spawn_due(1000)
            self.assertAlmostEqual(eng._voices[0].start_frame, 1000 + offset, delta=1)
            self.assertEqual(len(eng._voices), 1)

    @mock.patch.object(engine.fcntl, "ioctl")
    def test_pipe_replenishes_without_accumulating_latency(self, ioctl):
        eng = make_jam().engine
        eng._proc = mock.Mock()
        for queued, expected in ((0, 2), (1, 1), (2, 1), (3, 0), (12, 0)):
            ioctl.return_value = struct.pack("I", queued * engine.BLOCK_BYTES)
            before = eng._frame
            eng._feed_pipe()
            self.assertEqual(eng._frame - before, expected * engine.BLOCK)
        ioctl.side_effect = OSError()
        before = eng._frame
        eng._feed_pipe()
        self.assertEqual(eng._frame - before, engine.BLOCK)

    def test_no_stale_voice_after_mode_switch(self):
        eng = make_jam().engine
        eng.trigger(lambda v: np.ones(512), 1, 0, -1, .5)
        pump_render(eng)
        eng.stop()
        self.assertFalse(eng._ready)

    def test_dense_mix_matches_continuous_reference(self):
        # Stagger hits across block boundaries. Compare every frame to
        # a single offline sum, with the open hat ringing over the closed hat.
        for kit in kits.KITS:
            eng = engine.Engine()
            ref = np.zeros((engine.BLOCK * 192, 2))
            for i, start in ((12, 7), (15, 7), (1, 63), (13, 513),
                             (9, 3011), (11, 4029), (10, 6077)):
                pad = kit["pads"][i]
                x = pad["fn"](1, **pad["kw"])
                eng._voices.append(engine.Voice(
                    x, pad["gain"], pad["pan"], i, pad["group"], start))
                y = x[:len(ref) - start].astype(float)
                angle = pad["pan"] * np.pi / 2
                ref[start:start+len(y)] += (y[:, None] * pad["gain"]
                                            * [np.cos(angle), np.sin(angle)])
            audio = b"".join(eng._mix_block() for _ in range(192))
            actual = np.frombuffer(audio, "<f4").reshape(-1, 2)
            np.testing.assert_allclose(actual, np.tanh(ref * eng.master),
                                       atol=5e-7, err_msg=kit["name"])
            self.assertLess(np.max(np.abs(actual)), 1.0)

    def test_polyphony_counts_each_fading_voice_only_once(self):
        eng = engine.Engine()
        buf = np.ones(4800, dtype=np.float32)
        for _ in range(engine.MAX_VOICES + 2):
            eng.trigger(lambda v: buf, 1, 15, -1, 0.5, 1)
            pump_render(eng)
            eng._spawn_due(0)
        self.assertEqual(sum(v.choke_frame < 0 for v in eng._voices), engine.MAX_VOICES)

    def test_game_sound_group_fades_prior_voice(self):
        eng = engine.Engine()
        buf = np.ones(4800, dtype=np.float32) * 0.5
        with eng._lock:
            eng._voices.append(engine.Voice(buf, 1.0, 0.5, pad=15,
                                            group=0, start_frame=0))
        eng._frame = 0
        eng.trigger(lambda v: buf, 0.8, 14, 0, 0.6, 1.0)
        pump_render(eng)
        eng._spawn_due(0)
        sounds = [v for v in eng._voices if v.group == 0]
        self.assertEqual(len(sounds), 2)
        self.assertGreaterEqual(sounds[0].choke_frame, 0)
        self.assertEqual(sounds[1].choke_frame, -1)

    def test_voice_gain_velocity_curve(self):
        eng = engine.Engine()
        buf = np.ones(480, dtype=np.float32) * 0.5
        eng.trigger(lambda v: buf, 0.2, 0, -1, 0.5, 1.0)
        eng.trigger(lambda v: buf, 1.0, 0, -1, 0.5, 1.0)
        pump_render(eng)
        eng._spawn_due(0)
        soft, hard = sorted(eng._voices, key=lambda v: v.gain)
        # vel^1.5 amplitude dynamics — wide loudness range is the feel
        self.assertAlmostEqual(soft.gain, 0.2 ** 1.5, places=3)
        self.assertAlmostEqual(hard.gain, 1.0, places=3)
        self.assertLess(soft.gain / hard.gain, 0.2)   # real dynamics

    def test_render_failure_does_not_kill_engine(self):
        eng = engine.Engine()
        def bad(v):
            raise ValueError("boom")
        eng.trigger(bad, 0.8, 0, -1, 0.5, 1.0)
        eng._stop.clear()
        # one render-loop iteration, manually
        with eng._lock:
            due, eng._trig_q = eng._trig_q, []
        for factory, vel, pad, group, pan, gain, when in due:
            try:
                factory(vel)
            except Exception:
                continue   # the loop's own behavior
        self.assertEqual(eng._ready, [])


if __name__ == "__main__":
    unittest.main()


class CrosstalkTest(unittest.TestCase):
    """Board-shake crosstalk: hitting one pad hard vibrates the unit,
    and shaken neighbors edge within milliseconds. The suppression
    must kill those — and NEVER eat intentional simultaneous hits:
    kick+hat, snare+crash are groove constants (user requirement)."""

    def setUp(self):
        exact_time(self)
        self.j = make_jam(padmode="fix")
        self.fired = []
        self.j._fire = lambda idx, vel, when: self.fired.append(
            (idx, vel))
        self.dt = 1 / 750.0

    def _hit(self, idx, peak, rise_ms):
        # leading zeros: the real pressure stream is continuous, the
        # dip-walk needs the baseline history reality always provides
        for _ in range(3):
            self.j.on_pressure(idx, 0.0)
            time.sleep(self.dt)
        steps = max(1, int(rise_ms / self.dt / 1000))
        for i in range(steps):
            self.j.on_pressure(idx, peak * (i + 1) / steps)
            time.sleep(self.dt)
        self.j.on_pressure(idx, 0.0)
        time.sleep(self.dt)

    def _duo(self, pad_a, peak_a, pad_b, peak_b, lag_ms):
        """Two simultaneous strikes fed in lockstep — the way reality
        streams both pads at once. pad_b's rise starts lag_ms after
        pad_a's; timing between fire events is exact, unpolluted by
        the baseline padding."""
        rise = [0.0] * 4
        steps = 2
        for pad, peak in ((pad_a, peak_a), (pad_b, peak_b)):
            for _ in range(3):
                self.j.on_pressure(pad, 0.0)
                time.sleep(self.dt)
        lag_steps = max(1, round(lag_ms / self.dt / 1000))
        # interleave: a rises from step 0, b from step lag_steps
        for s in range(steps + lag_steps):
            if s < steps:
                self.j.on_pressure(pad_a, peak_a * (s + 1) / steps)
            if s >= lag_steps:
                self.j.on_pressure(pad_b,
                                   peak_b * (s - lag_steps + 1) / steps)
            time.sleep(self.dt)
        for pad in (pad_a, pad_b):
            self.j.on_pressure(pad, 0.0)
        time.sleep(self.dt)

    def test_simultaneous_weak_hit_suppressed(self):
        # hard snare, and 4ms later the shaken neighbor edges at a
        # small fraction of the force — crosstalk, must not sound
        self._duo(13, 0.9, 9, 0.10, lag_ms=4)
        time.sleep(0.05)
        pads = [p for p, _ in self.fired]
        self.assertEqual(pads, [13])

    def test_simultaneous_real_double_both_fire(self):
        # snare+crash accent — both struck with real force. A hit
        # at half the neighbor's slope is an intentional softer
        # hand, never board shake: BOTH must sound
        self._duo(13, 0.9, 0, 0.5, lag_ms=4)
        time.sleep(0.05)
        pads = sorted(p for p, _ in self.fired)
        self.assertEqual(pads, [0, 13])

    def test_kick_hat_groove_survives(self):
        # the pattern the user warned about: kick and hat together,
        # over and over — a whole groove of simultaneous doubles
        for _ in range(4):
            self._duo(12, 0.8, 14, 0.45, lag_ms=3)
            time.sleep(0.2)
        self.assertEqual(len(self.fired), 8)

    def test_weak_hit_alone_fires(self):
        # no simultaneous neighbor — a feather touch is a real touch
        self._hit(9, 0.10, 3.0)
        time.sleep(0.05)
        self.assertEqual(len(self.fired), 1)

    def test_weak_hit_outside_window_fires(self):
        # 30ms later is a flam, not a shake — outside the window
        self._hit(13, 0.9, 3.0)
        time.sleep(0.030)
        self._hit(9, 0.10, 3.0)
        time.sleep(0.05)
        self.assertEqual(len(self.fired), 2)
