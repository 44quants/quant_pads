# Copyright (C) 2026 Krzysztof Suchcicki
# SPDX-License-Identifier: AGPL-3.0-or-later

"""Simulate a long-lived EQ and a USB sink with changing Pulse indices."""

import json
import unittest
from unittest.mock import Mock, patch

from quant_pads import audio, eq


class GainSyncTest(unittest.TestCase):
    PROPS = "".join(f'  String "{b[0]}:Freq"\n  Float {b[1]}\n'
                    f'  String "{b[0]}:Gain"\n  Float {g:.6f}\n'
                    for b, g in zip(eq.BANDS, (3, -4, 0, 8, -12, 12, 1, 0)))

    def test_reads_every_band(self):
        chain = eq.FilterEQ()
        chain._id = 93
        with patch.object(eq, "_run", return_value=self.PROPS):
            self.assertEqual(chain.gains(), [3, -4, 0, 8, -12, 12, 1, 0])
        with patch.object(eq, "_run", return_value=""):
            self.assertIsNone(chain.gains())

    def test_new_app_adopts_and_new_daemon_is_restored(self):
        m = audio.AudioMode(None, None, None)
        m.eq, m.spectrum = Mock(), Mock()
        m.eq.gains.return_value = [3.0] + [0.0] * 7
        m.enter()
        self.assertEqual(m._gains[0], 3)
        m.eq.set_band.assert_not_called()
        m.eq.gains.return_value = [0.0] * 8
        m.enter()
        self.assertEqual(m._gains[0], 3)
        m.eq.set_band.assert_any_call(0, 3)


class RoutingTest(unittest.TestCase):
    def setUp(self):
        self.eq = eq.FilterEQ()
        self.default = "usb"
        self.sinks = {"66": "digital", "656": eq.IN_NODE, "1145": "usb"}
        self.output = "66"
        self.writes = []
        self.moves_work = True
        for name, value in [("_run", self.run_command), ("_hw_sink", lambda: "digital"),
                            ("_nodes", lambda: [(93, eq.IN_NODE, "Audio/Sink", 0)])]:
            patcher = patch.object(eq, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def run_command(self, cmd):
        if cmd[1] == "get-default-sink":
            return self.default
        if cmd[1:] == ["list", "short", "sinks"]:
            return "\n".join(f"{i}\t{name}\tPipeWire" for i, name in self.sinks.items())
        if cmd[1:] == ["-f", "json", "list", "sink-inputs"]:
            streams = [dict(index=90, sink=66, properties={"node.name": "mpv"})]
            if self.output:
                streams.append(dict(index=657, sink=int(self.output),
                                    properties={"node.name": eq.OUT_NODE}))
            return json.dumps(streams)
        self.writes.append(cmd[1:])
        if cmd[1] == "move-sink-input" and self.moves_work:
            self.output = next(i for i, name in self.sinks.items() if name == cmd[3])
        if cmd[1] == "set-default-sink":
            self.default = cmd[2]
        return ""

    def test_move_only_eq_before_default_then_restore_selected_sink(self):
        self.eq.route()
        self.assertEqual(self.writes[0], ["move-sink-input", "657", "usb"])
        self.assertEqual(self.writes[-1], ["set-default-sink", eq.IN_NODE])
        self.assertEqual(eq._default_sink(), "usb")
        self.eq.unroute()
        self.assertEqual(self.default, "usb")

    def test_wrong_output_during_playback_and_usb_reconnect(self):
        self.eq.route()
        self.sinks.pop("1145")
        self.eq.recover_default()
        self.assertEqual(self.output, "66")
        self.sinks["2048"] = "usb"
        self.eq.recover_default()
        self.assertEqual(self.output, "2048")
        self.assertEqual(self.default, eq.IN_NODE)

    def test_failed_move_keeps_music_on_hardware(self):
        self.moves_work = False
        self.eq.route()
        self.assertEqual(self.default, "usb")
        self.assertNotIn(["set-default-sink", eq.IN_NODE], self.writes)

    def test_missing_stream_bypasses_filter(self):
        self.eq.route()
        self.output = None
        self.eq.recover_default()
        self.assertEqual(self.default, "usb")

    def test_no_default_change_outside_audio_mode(self):
        self.eq.ensure()
        self.eq.recover_default()
        self.eq.unroute()
        self.assertEqual(self.writes, [])

    def test_no_late_default_change_after_another_press(self):
        self.eq.route(wanted=lambda: self.output == "66")
        self.assertEqual(self.output, "1145")
        self.assertEqual(self.default, "usb")
        self.assertNotIn(["set-default-sink", eq.IN_NODE], self.writes)
