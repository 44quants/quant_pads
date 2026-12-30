# Copyright (C) 2026 Krzysztof Suchcicki
# SPDX-License-Identifier: AGPL-3.0-or-later

"""SWING: beat tracking, choreography and the party's life cycle."""

import gc
import math
import random
import threading
import unittest
import weakref
from unittest import mock

from quant_pads import app, audio, clock, groove, lcd, maschine, moves, party, personas, robot
from quant_pads import spectrum, stage

try:
    import numpy as np
except ImportError:
    np = None

FONT = lcd.load_font(max_height=9)
STEP = 0.008


def drums(bpm, seconds, kick=(0, 1), snare=(1,), hats=(0.5, 1.5), start=0.0):
    """Band levels per hop for a two-beat pattern, like the analyzer's."""
    beat = 60 / bpm
    hops = []
    for i in range(int(seconds / STEP)):
        t = i * STEP - start

        def ring(places, tau):
            since = min(((t/beat - p) % 2) * beat for p in places) if places else 9
            return math.exp(-since / tau) if t >= 0 else 0
        k, s, h = ring(kick, 0.09), ring(snare, 0.07), ring(hats, 0.03)
        hops.append([0.9*k, 0.6*k + 0.2*s, 0.15*k + 0.8*s, 0.6*h + 0.4*s, 0.4*h])
    return hops


def listen(g, hops, at=100.0):
    for i, levels in enumerate(hops):
        g.feed(levels, at + i*STEP)
    return at + len(hops)*STEP


@unittest.skipIf(np is None, "beat tracking needs numpy")
class GrooveTest(unittest.TestCase):
    def test_finds_tempo_and_predicts_the_next_kicks(self):
        for bpm in (76, 92, 122, 140):
            with self.subTest(bpm=bpm):
                g = groove.Groove(STEP)
                end = listen(g, drums(bpm, 12))
                self.assertTrue(g.locked)
                self.assertAlmostEqual(60 / g.period, bpm, delta=bpm * 0.015)
                beat = 60 / bpm
                ahead = 100 + math.ceil((end - 100) / beat + 2) * beat
                off = (g.beat(ahead) + 0.5) % 1 - 0.5
                self.assertLess(abs(off) * beat, 0.035)

    def test_snare_falls_on_odd_beats(self):
        for snare in (0, 1):
            g = groove.Groove(STEP)
            listen(g, drums(100, 16, kick=(1 - snare,), snare=(snare,)))
            at = 100 + (20 + snare) * 0.6
            self.assertEqual(round(g.beat(at)) % 2, 1)

    def test_pickup_kicks_do_not_pull_the_nod_off_the_snare(self):
        # Two local tracks had them dancing half a beat late this way.
        g = groove.Groove(STEP)
        listen(g, drums(88, 24, kick=(0.5, 1.5), snare=(0, 1), hats=(0.5, 1.5)))
        off = (g.beat(100 + 40 * 60/88) + 0.5) % 1 - 0.5
        self.assertLess(abs(off), 0.1)

    def test_no_beat_in_silence_or_a_drone(self):
        for level in (0.0, 0.6):
            g = groove.Groove(STEP)
            listen(g, [[level]*5] * 1500)
            self.assertFalse(g.locked)
            self.assertLess(g.drive, 0.2)

    def test_tempo_follows_a_new_track(self):
        g = groove.Groove(STEP)
        end = listen(g, drums(90, 12))
        listen(g, drums(131, 16), end)
        self.assertAlmostEqual(60 / g.period, 131, delta=3)

    def test_break_holds_the_count_and_the_drop_is_felt_once(self):
        g = groove.Groove(STEP)
        beat = 0.5
        end = listen(g, drums(120, 16))
        before = g.drops
        end = listen(g, drums(120, 8, kick=(), snare=()), end)
        self.assertTrue(g.breakdown)
        off = (g.beat(100 + 47*beat) + 0.5) % 1 - 0.5
        self.assertLess(abs(off), 0.15, "turned around on the offbeat hats")
        listen(g, drums(120, 6), end)
        self.assertEqual(g.drops, before + 1)
        self.assertFalse(g.breakdown)

    def test_drop_fires_on_the_first_kick_back(self):
        g = groove.Groove(STEP)
        end = listen(g, drums(120, 16))
        end = listen(g, drums(120, 6, kick=(), snare=()), end)
        listen(g, drums(120, 0.08), end)
        self.assertEqual(g.drops, 1)
        self.assertGreater(g.break_length, 4)

    def test_a_long_break_keeps_the_beat_but_not_forever(self):
        g = groove.Groove(STEP)
        end = listen(g, drums(120, 24))
        end = listen(g, drums(120, 16, kick=(), snare=()), end)
        self.assertTrue(g.locked and g.breakdown)
        listen(g, drums(120, 0.1), end)
        self.assertTrue(g.locked)
        self.assertEqual(g.drops, 1)
        g = groove.Groove(STEP)
        end = listen(g, drums(120, 24))
        listen(g, drums(120, 25, kick=(), snare=()), end)
        self.assertFalse(g.breakdown)

    def test_drive_ranks_hard_over_gentle(self):
        soft = [[v*0.45 for v in hop] for hop in drums(74, 12, hats=())]
        feel = []
        for hops in (soft, drums(140, 12, hats=(0.25, 0.5, 0.75, 1.25, 1.5, 1.75))):
            g = groove.Groove(STEP)
            listen(g, hops)
            feel.append(g.drive)
        self.assertGreater(feel[1], feel[0] + 0.15)

    def test_a_gap_starts_over(self):
        g = groove.Groove(STEP)
        end = listen(g, drums(120, 8))
        g.feed([0]*5, end + 3)
        self.assertFalse(g.period)


class MovesTest(unittest.TestCase):
    def test_every_step_is_continuous_and_stays_near_the_dancer(self):
        for name, move in moves.MOVES.items():
            for i in range(0, 640):
                pose = move(i / 40, 1.0)
                for x, y, shape in pose.hands:
                    self.assertTrue(-60 < x < 60 and -2 < y < 58, (name, x, y))
                    self.assertNotEqual(shape, "f2", name)      # a rude finger

    def test_a_mirrored_step_changes_hands(self):
        for name, move in moves.MOVES.items():
            pose = move(3.4, 0.8)
            self.assertEqual(moves.mirror(moves.mirror(pose)), pose, name)
            for x, y, shape in moves.mirror(pose).hands:
                self.assertNotEqual(shape, "f2", name)

    def test_the_nod_lands_on_every_beat_and_deepest_on_the_kick(self):
        for b, want in ((8, 1), (8.2, 1), (8.6, 0), (8.99, 0.65), (9, 0.65), (9.6, 0), (10, 1)):
            self.assertAlmostEqual(moves.nod(b), want, delta=0.04)

    def test_heads_stand_still_half_of_the_time(self):
        # The LCD blurs whatever keeps moving.
        for name, move in moves.MOVES.items():
            if name == "float":         # for music without a beat
                continue
            poses = [move(i / 40, 1.0) for i in range(640)]
            still = sum(all(abs(getattr(a, k) - getattr(b, k)) < 0.05
                            for k in ("dip", "shift", "neck"))
                        for a, b in zip(poses, poses[1:]))
            self.assertGreater(still, 300, name)

    def test_nobody_copies_a_step_and_calm_music_gets_calm_steps(self):
        rng = random.Random(3)
        for _ in range(200):
            taken = {"nod", "float", "chin"}
            step = moves.pick(rng, "claude", 0.2, taken)
            self.assertIn(step, moves.CALM)
            self.assertNotIn(step, taken)
        self.assertIn(moves.pick(rng, "amp", 0.9, ()), moves.HOT)

    def test_everyone_has_a_taste(self):
        self.assertEqual(set(moves.TASTE), set(personas.PERSONAS))
        self.assertEqual(set(moves.CHARACTER), set(personas.PERSONAS))
        self.assertEqual(len(set(moves.CHARACTER.values())), len(moves.CHARACTER))
        for _, feel, faces, glee in moves.CHARACTER.values():
            self.assertIn(feel, moves.FEELS)
            self.assertLessEqual({*faces, glee}, set(moves.MOODS))
        for eyes, mouth in (*moves.MOODS.values(), *moves.SHOCK):
            # Unknown names would silently draw the plain face.
            if eyes:
                kind = {"bits": "bits1", "prompt": "prompt1"}.get(eyes, eyes)
                self.assertNotEqual(self.pixels(party._eyes(kind, 0, 0)),
                                    self.pixels(party._eyes("", 0, 0)), eyes)
            if mouth not in ("smile", "sing"):
                self.assertNotEqual(self.pixels(party._mouth(mouth)),
                                    self.pixels(party._mouth("smile")), mouth)

    @staticmethod
    def pixels(draw):
        c = lcd.Canvas()
        draw(c, 128, 30)
        return bytes(c.buf)
        for liked in moves.TASTE.values():
            self.assertLessEqual(set(liked), set(moves.MOVES))


class StageTest(unittest.TestCase):
    def test_a_robot_crosses_both_screens_and_the_bezel(self):
        def draw(c, x, y):
            robot.helmet(c, x, y, 0, False, "claude")
        sprite = stage.Sprite(draw)
        want = lcd.Canvas()
        draw(want, 100, 14)
        st = stage.Stage()
        st.put(sprite, 100, 14)
        self.assertEqual(st.panel(0), want.buf)
        self.assertFalse(any(st.panel(1)))
        st.clear()
        st.put(sprite, 100 + lcd.WIDTH + stage.GAP, 14)
        self.assertEqual(st.panel(1), want.buf)
        st.clear()
        for x in (-500, -127, stage.WIDTH + 127, stage.WIDTH + 500):
            st.put(sprite, x, 14)
        self.assertFalse(any(st.panel(0)) or any(st.panel(1)))

    def test_silhouettes_hide_what_is_behind(self):
        st = stage.Stage()
        st.bar(0, 0, 256, 64)
        st.put(stage.Sprite(lambda c, x, y: None, ((-5, 0, 11, 10),)), 100, 20)
        out = lcd.Canvas()
        out.buf[:] = st.panel(0)
        self.assertEqual(out.buf[lcd.ROW_BYTES*25 + 100//8] >> (7 - 100 % 8) & 1, 0)

    def test_the_sprite_cache_is_bounded(self):
        cache = stage.Sprites(limit=5)
        for i in range(20):
            cache.get(i, lambda c, x, y: None)
        self.assertEqual(len(cache.kept), 5)


class Hall:
    """A party on a scripted clock with scripted music."""

    def __init__(self, hops=None, seed=1):
        self.t = 5000.0
        self.hops = hops or []
        self.fed = 0
        self.party = party.Party(FONT, self.t, random.Random(seed))
        self.began = self.t

    def run(self, seconds, watch=None):
        for _ in range(round(seconds / 0.036)):
            self.t += 0.036
            levels = [0.0]*4
            while self.fed < len(self.hops) and self.began + self.fed*STEP <= self.t:
                levels = self.hops[self.fed]
                self.party.groove.feed(levels, self.began + self.fed*STEP)
                self.fed += 1
            self.party.frame(self.t, list(levels[:4]))
            for half in (0, 1):
                self.party.screen(half, self.t, lambda c: c.fill_rect(0, 0, 256, 64))
            if watch:
                watch(self.party)
        return self.party


class PartyTest(unittest.TestCase):
    def test_they_listen_before_they_dance(self):
        states = {}

        def watch(p):
            for d in p.dancers:
                seen = states.setdefault(id(d), [])
                if not seen or seen[-1] != d.state:
                    seen.append(d.state)
        hall = Hall(drums(120, 20))
        p = hall.run(2, watch)
        self.assertFalse(any(d.state == "dance" for d in p.dancers))
        hall.run(16, watch)
        if np is not None:
            self.assertTrue(any(d.state == "dance" for d in p.dancers))
        for seen in states.values():
            self.assertNotEqual(seen[:2], ["walk", "dance"])

    @unittest.skipIf(np is None, "needs the beat")
    def test_the_floor_stays_varied_and_alive(self):
        same, frames, walks = 0, [0], [0]

        def watch(p):
            nonlocal same
            frames[0] += 1
            steps = [d.step for d in p.dancers if d.state == "dance" and
                     d is not p.dj and p.pos - d.changed > 1 and d.step != "nod"]
            same += len(steps) != len(set(steps))
            self.assertLessEqual(len(p.dancers), party.CAST + 1)
            if hall.t > hall.began + 18:
                walks[0] += any(d.state == "walk" for d in p.dancers)
        hall = Hall(drums(126, 90), seed=5)
        hall.run(88, watch)
        self.assertLess(same, frames[0] * 0.05)
        self.assertLess(walks[0], frames[0] * 0.3)      # the music matters more

    @unittest.skipIf(np is None, "needs the beat")
    def test_the_shared_beat_never_runs_back_and_meets_the_kick(self):
        hall, last = Hall(drums(120, 30)), [0.0]

        def watch(p):
            self.assertGreaterEqual(p.pos, last[0])
            last[0] = p.pos
        p = hall.run(24, watch)
        off = p.pos - (hall.t - hall.began + party.LEAD) / 0.5
        self.assertLess(abs((off + 0.5) % 1 - 0.5) * 0.5, 0.04)

    def test_silence_puzzles_them_without_a_crash(self):
        hall = Hall(drums(120, 12))
        hall.run(12)
        p = hall.run(6)
        self.assertFalse(any(d.state == "dance" for d in p.dancers))

    @unittest.skipIf(np is None, "needs the beat")
    def test_everyone_is_in_time_but_not_in_unison(self):
        for kick in ((0,), (0, 0.5, 0.75, 1, 1.5)):
            hall = Hall(drums(120, 50, kick=kick))
            p = hall.run(26)
            p._next_scene = 1e9
            floor = [d for d in p.dancers if d.state == "dance" and d is not p.dj][:4]
            for d, feel in zip(floor, moves.FEELS, strict=True):
                d.step, d.feel, d.last, d.until, d.gag = "nod", feel, None, 1e9, ""
            with mock.patch.object(moves, "quirk", lambda pose, name, b: pose):
                hall.run(2)
                dips = {d.feel: [] for d in floor}
                hall.run(16, lambda p: [dips[d.feel].append((p.pos % 1, d.body[0]))
                                        for d in floor])
            for feel, seen in dips.items():
                line = 0.3 * max(y for _, y in seen)
                downs = sum(a[1] < line <= b[1] for a, b in zip(seen, seen[1:]))
                self.assertAlmostEqual(downs, 16 if feel == "slow" else 32, delta=1)

            def low(feel, place):
                here = [y for at, y in dips[feel] if abs(at - place) < 0.08]
                return sum(here) / len(here)
            self.assertGreater(low("down", 0.15), low("down", 0.65) + 2)
            self.assertGreater(low("up", 0.65), low("up", 0.15) + 2)

    @unittest.skipIf(np is None, "needs the beat")
    def test_nobody_wears_the_same_face_or_all_the_same_feel(self):
        twins = frames = 0
        feels = set()

        def watch(p):
            nonlocal twins, frames
            faces = [d.face for d in p.dancers if d.state == "dance" and
                     not d.gag and not d.visor]
            frames += 1
            # A blink or a glance may look alike for a moment.
            twins += len(faces) - len(set(faces)) > 0
            floor = [d.feel for d in p.dancers if d is not p.dj]
            feels.update(floor)
            self.assertLessEqual(len(floor) - floor.count("down"), moves.OFFBEAT)
        for seed in (2, 5):
            hall = Hall(drums(118, 26) + drums(118, 6, kick=(), snare=()) +
                        drums(118, 30), seed)
            hall.run(18)
            hall.run(42, watch)
        self.assertLess(twins, 0.08 * frames)
        self.assertEqual(feels, set(moves.FEELS))

    @unittest.skipIf(np is None, "needs the beat")
    def test_guests_never_walk_over_anybody(self):
        for seed in range(12):
            hall, near = Hall(drums(120, 32), seed), [999]

            def watch(p):
                xs = sorted(d.x for d in p.dancers)
                near[0] = min([near[0], *(b - a for a, b in zip(xs, xs[1:]))])
            p = hall.run(30, watch)
            self.assertGreater(near[0], 72, seed)
            self.assertEqual(len(p.dancers), party.CAST)
            self.assertIn(p.dj, p.row)

    @unittest.skipIf(np is None, "needs the beat")
    def test_breaks_leave_room_and_nobody_bumps_into_anybody(self):
        beat = drums(120, 4)
        for seed in (1, 4, 8):
            hall, near = Hall(beat * 60, seed), [999]
            out, back, spans, djs, sizes = {}, [], [], set(), set()

            def watch(p):
                xs = sorted(d.x for d in p.dancers)
                near[0] = min([near[0], *(b - a for a, b in zip(xs, xs[1:]))])
                djs.add(p.dj and p.dj.name)
                here = {d for d in p.dancers}
                for at, name in p.away:
                    out.setdefault((at, name), hall.t)
                for key in [k for k in out if k not in p.away]:
                    back.append(hall.t - out.pop(key))
                if not any(d.state == "walk" for d in here) and not p.filling:
                    sizes.add(len(here))
                    left = sum(x < lcd.WIDTH for x in xs)
                    self.assertLessEqual(abs(2*left - len(xs)), 1)
                    self.assertEqual([d.place for d in p.row], xs)
            hall.run(230, watch)
            self.assertGreater(near[0], 70, seed)
            self.assertTrue(3 <= len(back) <= 9, back)
            self.assertGreaterEqual(min(back), party.BREAK[0] - 0.1)
            self.assertLess(max(back), party.BREAK[1] + 12)     # a drop may hold them up
            self.assertGreaterEqual(min(sizes), party.CAST - 2)
            self.assertIn(party.CAST, sizes)
            self.assertGreaterEqual(len(djs - {None}), 2)

    @unittest.skipIf(np is None, "needs the beat")
    def test_they_sink_in_a_break_and_burst_at_the_drop(self):
        hall = Hall(drums(120, 20) + drums(120, 8, kick=(), snare=()) + drums(120, 8))
        p = hall.run(27.5)

        def bodies():
            return [d.body[0] for d in p.dancers if d.state == "dance" and
                    d is not p.dj and not d.gag]
        self.assertGreater(min(bodies()), 9)
        hall.run(1.0)
        self.assertLess(max(bodies()), 0)

    @unittest.skipIf(np is None, "needs the beat")
    def test_walkers_pass_behind(self):
        hall = Hall(drums(120, 20))
        p = hall.run(12)
        order = []
        paint = p._paint_dancer
        p._paint_dancer = lambda d, *a, **k: (order.append(d.state), paint(d, *a, **k))
        next(d for d in p.dancers if d is not p.dj).state = "walk"
        hall.run(0.036)
        self.assertEqual(order[0], "walk")

    @unittest.skipIf(np is None, "needs the beat")
    def test_every_gag_plays_and_ends(self):
        for gag in party.GAGS:
            hall = Hall(drums(140, 30))
            p = hall.run(14)
            p._next_scene = 1e9
            floor = [d for d in p.dancers if d.state == "dance" and d is not p.dj]
            p._start_gag(floor, hall.t, gag)
            d = next(d for d in floor if d.gag)
            hall.run(8)
            self.assertEqual(d.gag, "", gag)

    @unittest.skipIf(np is None, "needs the beat")
    def test_the_die_meets_every_pair_of_hands_and_leaves(self):
        hall = Hall(drums(140, 40))
        p = hall.run(14)
        p._next_scene = 1e9
        p._start_gag([], hall.t, "die")
        first, order, _ = p.ball
        met = []

        def watch(p):
            if p.ball and p.pos >= first + party.HOP * len(met) and len(met) < len(order):
                met.append(abs(p._ball_at()[0] - order[len(met)].x))
        hall.run(14, watch)
        self.assertEqual(len(met), len(order))
        self.assertLess(max(met), 8)
        self.assertIsNone(p.ball)

    @unittest.skipIf(np is None, "needs the beat")
    def test_geek_talk_is_answered_on_the_next_kick(self):
        p = Hall(drums(120, 30)).run(24)
        a, b = p.row[:2]
        with mock.patch.object(p.rng, "random", return_value=0.1):
            p._talk(a, [a, b])
        self.assertIn((a.quip[0], b.quip[0]), moves.TALKS)
        self.assertEqual(a.quip[1] % 2, 0)
        self.assertEqual(b.quip[1], a.quip[1] + 2)
        for word in (*moves.QUIPS, *sum(moves.TALKS, ())):
            self.assertLessEqual(len(word), 5)

    def test_everyone_leaves_and_can_be_called_back(self):
        hall = Hall(drums(120, 40))
        p = hall.run(10)
        p.wanted = False
        hall.run(0.4)
        self.assertFalse(p.done)
        p.wanted = True
        hall.run(3)
        self.assertFalse(any(d.leaving for d in p.dancers))
        self.assertGreaterEqual(len(p.dancers), 3)
        p.wanted = False
        hall.run(party.EXIT + 0.1)
        self.assertTrue(p.done)

    def test_the_normal_screen_rises_back_complete(self):
        hall = Hall()
        p = hall.run(3)
        self.assertEqual(p._curtain(hall.t), 0)
        p.wanted = False
        hall.run(party.EXIT)
        p.stage.clear()
        self.assertEqual(p.screen(0, hall.t, lambda c: c.fill_rect(0, 0, 256, 64)),
                         b"\xff" * 2048)


class SwingButtonTest(unittest.TestCase):
    def mode(self):
        dev = mock.MagicMock(brightness=1.0)
        m = audio.AudioMode(dev, FONT, lcd.load_font())
        return m, dev

    def led(self, dev):
        return [c.args[1] for c in dev.set_button_led.call_args_list
                if c.args[0] == "swing"][-1]

    def test_swing_glimmers_shines_and_glimmers_again(self):
        m, dev = self.mode()
        m.update_buttons()
        self.assertTrue(0 < self.led(dev) < 30)
        m.on_button("swing", True)
        m.on_button("swing", False)
        m.update_buttons()
        self.assertEqual(self.led(dev), 127)
        m.on_button("swing", True)
        m.update_buttons()
        self.assertTrue(0 < self.led(dev) < 30)

    def test_the_last_one_out_frees_everything(self):
        m, dev = self.mode()
        now = clock.now()
        m.on_button("swing", True)
        gone = weakref.ref(m.party)
        for i in range(160):
            if i == 60:
                m.on_button("swing", True)
            for draw in (m.draw_left, m.draw_right):
                draw(lcd.Canvas(), now + i*0.036)
        self.assertIsNone(m.party)
        self.assertEqual(m.spectrum.listeners, [])
        gc.collect()
        self.assertIsNone(gone())
        plain, after = lcd.Canvas(), lcd.Canvas()
        m._draw_tape(plain, now)
        m.draw_right(after, now)
        self.assertEqual(plain.buf, after.buf)

    def test_a_mode_switch_ends_the_party_at_once(self):
        a = app.App.__new__(app.App)
        a._mode, a._modes, a._pad_held = "audio", ["audio", "control"], {}
        a._group_held = {}
        a._mode_changed, a._dictation = threading.Event(), False
        a._audio, _ = self.mode()
        a._audio.on_button("swing", True)
        self.assertIsNotNone(a._audio.party)
        with mock.patch("builtins.print"):
            a._enter_mode("control")
        self.assertIsNone(a._audio.party)
        self.assertEqual(a._audio.spectrum.listeners, [])

    @unittest.skipIf(np is None, "needs the analyzer")
    def test_the_capture_thread_and_the_dancers_share_a_clock(self):
        m, _ = self.mode()
        m.on_button("swing", True)
        t = np.arange(spectrum.RATE // 4) / spectrum.RATE
        tone = (20000 * np.sin(2*np.pi*60*t)).astype("<i2").repeat(2)
        m.spectrum._feed(tone.tobytes())
        self.assertTrue(m.party.groove.playing(clock.now()))
        self.assertLess(abs(m.party.groove._now - clock.now()), 0.5)

    def test_a_failing_listener_never_stops_the_meters(self):
        a = spectrum.SpectrumAnalyzer()
        a.listeners.append(mock.Mock(side_effect=RuntimeError("boo")))
        with mock.patch("builtins.print"):
            a._feed(bytes(spectrum.HOP * spectrum.FRAME_BYTES * 3))
        self.assertEqual(a.listeners, [])
        self.assertIsNotNone(a._data_at)

    def test_swing_led_exists_on_the_hardware(self):
        self.assertIn("swing", maschine.BUTTON_LED_INDEX)


if __name__ == "__main__":
    unittest.main()
