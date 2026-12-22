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


if __name__ == "__main__":
    unittest.main()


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
