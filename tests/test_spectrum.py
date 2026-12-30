# Copyright (C) 2026 Krzysztof Suchcicki
# SPDX-License-Identifier: AGPL-3.0-or-later

import numpy as np

import json
import subprocess
import sys
import unittest
from unittest import mock

sys.path.insert(0, "src")
from quant_pads import spectrum

YAMAHA = "alsa_output.usb-Yamaha_Corporation_MG-XU-00.analog-stereo.monitor"
EQ_MON = "effect_input.qp_eq.monitor"


def fake_pactl(source_outputs, sources):
    def run(cmd, **kw):
        out = source_outputs if "source-outputs" in cmd else sources
        m = mock.Mock()
        m.stdout = json.dumps(out)
        return m
    return run


def so(pid, src):
    return {"index": 100, "source": src,
            "properties": {"application.process.id": str(pid)}}


def patched(source_outputs, sources):
    return mock.patch.object(
        subprocess, "run", side_effect=fake_pactl(source_outputs, sources))


class AttachedSource(unittest.TestCase):
    def test_correct_attachment_returns_monitor_name(self):
        s = spectrum.SpectrumAnalyzer()
        with patched([so(4242, 9801)], [{"index": 9801, "name": YAMAHA}]):
            self.assertEqual(s._attached_source(4242), YAMAHA)

    def test_misattachment_returns_wrong_name(self):
        s = spectrum.SpectrumAnalyzer()
        with patched([so(4242, 14963)],
                     [{"index": 14963, "name": EQ_MON},
                      {"index": 9801, "name": YAMAHA}]):
            got = s._attached_source(4242)
            self.assertEqual(got, EQ_MON)
            self.assertNotEqual(got, YAMAHA)

    def test_stream_not_yet_listed_is_unknown_not_wrong(self):
        s = spectrum.SpectrumAnalyzer()
        with patched([], [{"index": 9801, "name": YAMAHA}]):
            self.assertIsNone(s._attached_source(4242))

    def test_query_failure_is_unknown(self):
        s = spectrum.SpectrumAnalyzer()
        with mock.patch.object(subprocess, "run",
                               side_effect=OSError("no pactl")):
            self.assertIsNone(s._attached_source(4242))

    def test_pid_is_string_matched(self):
        # pipewire reports the id as a string; an int comparison
        # would never match and every capture would look unlisted
        s = spectrum.SpectrumAnalyzer()
        with patched([so(4242, 9801)], [{"index": 9801, "name": YAMAHA}]):
            self.assertEqual(s._attached_source(4242), YAMAHA)


class MisplacedTest(unittest.TestCase):
    def test_wrong_link_and_moved_output_are_replaced_unknown_is_not(self):
        s = spectrum.SpectrumAnalyzer()
        for got, now, bad in ((YAMAHA, YAMAHA, False), (EQ_MON, YAMAHA, True),
                              (YAMAHA, "hdmi.monitor", True), (None, None, False),
                              (None, YAMAHA, False)):
            with mock.patch.object(s, "_attached_source", return_value=got), \
                    mock.patch.object(spectrum, "_default_monitor", return_value=now):
                self.assertEqual(bool(s._misplaced(1, YAMAHA)), bad, (got, now))

    def test_capture_is_pinned(self):
        with mock.patch.object(spectrum, "_default_monitor", return_value=YAMAHA), \
                mock.patch.object(subprocess, "Popen") as popen:
            spectrum.SpectrumAnalyzer()._spawn()
        self.assertIn("--property=node.dont-reconnect=true", popen.call_args[0][0])


class ModeExitTest(unittest.TestCase):
    def test_stop_interrupts_capture_retry(self):
        for process in (None, mock.Mock()):
            analyzer = spectrum.SpectrumAnalyzer()

            def spawn():
                analyzer._stop.set()
                return process

            with mock.patch.object(analyzer, "_spawn", spawn), \
                    mock.patch.object(spectrum.time, "sleep") as sleep:
                analyzer._run()
                sleep.assert_not_called()


def pcm(left, right=None):
    if right is None:
        right = left
    return (np.column_stack((left, right))*32767).astype("<i2").tobytes()


def tone(hz, ms, amplitude=0.3):
    return amplitude * np.sin(np.arange(ms*32) * (2*np.pi*hz / spectrum.RATE))


class SpectrumResponse(unittest.TestCase):
    def setUp(self):
        clock = mock.patch.object(spectrum.time, "monotonic", return_value=10.0)
        self.clock = clock.start()
        self.addCleanup(clock.stop)

    def test_tones_are_separate_and_steady(self):
        for band, tones in enumerate(((38, 63, 94, 105), (143, 180, 305),
                                      (410, 950, 2400), (3000, 6000, 10000))):
            for hz in tones:
                with self.subTest(hz=hz):
                    a = spectrum.SpectrumAnalyzer()
                    data = pcm(tone(hz, 800))
                    step = spectrum.FRAME_BYTES*spectrum.HOP
                    frames = []
                    for start in range(0, len(data), step):
                        a._feed(data[start:start+step])
                        frames.append(a.levels()[0])
                    steady = np.array(frames[-25:])
                    self.assertGreater(steady[:, band].min(), 0.4)
                    self.assertLess(np.ptp(steady[:, band]), 0.025)
                    self.assertLess(np.delete(steady, band, axis=1).max(), 0.1)

    def test_no_blind_spots_at_crossovers(self):
        for hz in (125, 350, 2500, 8000):
            a = spectrum.SpectrumAnalyzer()
            a._feed(pcm(tone(hz, 640)))
            a.levels()  # discard initial attack
            self.assertGreater(max(a.levels()[0]), 0.4, hz)

    def test_short_attacks_survive_slow_display_at_every_offset(self):
        # Even with an 80 ms gap between paints, brief events must reach
        # the display. Sweep across the boundary between two such gaps.
        for band, hz in enumerate((65, 190, 1020, 5300)):
            length = 24 if band < 2 else 8
            hit = tone(hz, length, 0.18)*np.hanning(length*32)
            for offset in range(0, 80, 4):
                signal = np.zeros(32*240)
                start = 32*(100+offset)
                signal[start:start+len(hit)] = hit
                a = spectrum.SpectrumAnalyzer()
                observed = []
                for block in np.split(signal, 3):
                    a._feed(pcm(block))
                    observed.append(a.levels()[0][band])
                self.assertGreater(max(observed), 0.3, (hz, offset))

    def test_new_note_over_sustained_chord(self):
        a = spectrum.SpectrumAnalyzer()
        bed = tone(580, 800, 0.13)
        attack = tone(1400, 800, 0.08)*np.exp(-abs(np.arange(len(bed))/32000-.65)/.015)
        a._feed(pcm(bed[:19200]))
        a.levels()
        before = a.levels()[0][2]
        a._feed(pcm((bed+attack)[19200:]))
        self.assertGreater(a.levels()[0][2], before + 0.25)

    def test_stereo_phase_and_unaligned_pipe_reads(self):
        x = tone(950, 96)
        a, b = spectrum.SpectrumAnalyzer(), spectrum.SpectrumAnalyzer()
        a._feed(pcm(x))
        data = pcm(x, -x)
        for start in range(0, len(data), 317):
            b._feed(data[start:start+317])
        self.assertGreater(a.levels()[0][2], 0.7)
        np.testing.assert_allclose(a.raw, b.raw)
        np.testing.assert_allclose(a._win[0], b._win[0])

    def test_air_gate_and_stalled_monitor(self):
        for freq in (5500, 10000):
            a = spectrum.SpectrumAnalyzer()
            a._feed(pcm(tone(freq, 128)))
            level = a.levels()[0][3]
            self.assertEqual(level*4.4 > 3, freq > 8000)
            self.clock.return_value += spectrum.STALE + .01
            self.assertEqual(a.levels()[0], [0]*4)
            self.assertEqual(a.air, 0)
            a._feed(bytes(spectrum.HOP*spectrum.FRAME_BYTES))
            self.assertEqual(a.levels()[0], [0]*4)

    def test_quiet_signal_and_noise_floor(self):
        a = spectrum.SpectrumAnalyzer()
        a._feed(pcm(np.random.default_rng(42).normal(0, 0.001, 32000)))
        self.assertEqual(a.levels()[0], [0]*4)
        a._feed(pcm(tone(1100, 128, 0.018)))
        self.assertGreater(a.levels()[0][2], 0.2)

    def test_partial_top_row_retains_column_colour_and_direction(self):
        from quant_pads import audio
        pads = {}
        m = audio.AudioMode.__new__(audio.AudioMode)
        m.dev = mock.Mock()
        m.dev.set_pad_rgb.side_effect = lambda i, *rgb: pads.update({i: rgb})
        m.spectrum = mock.Mock()
        m.spectrum.levels.return_value = ([0.26, 0, 0, 0], [0]*4)
        m.update_pads()
        self.assertEqual({i for i in pads if any(pads[i])}, {12, 8})
        before = pads[8][0]
        m.spectrum.levels.return_value = ([0.43, 0, 0, 0], [0]*4)
        m.update_pads()
        self.assertGreater(pads[8][0], before)
        self.assertGreater(pads[8][0], max(pads[8][1:]))


if __name__ == "__main__":
    unittest.main()
