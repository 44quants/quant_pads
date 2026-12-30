# Copyright (C) 2026 Krzysztof Suchcicki
# SPDX-License-Identifier: AGPL-3.0-or-later

"""Pad holds and REC share one recorder. Never invoke the desktop in tests."""

import subprocess
import threading
import unittest
from unittest.mock import Mock, patch

from quant_pads import app


class DictationTest(unittest.TestCase):
    def setUp(self):
        a = self.a = app.App.__new__(app.App)
        a._mode = "control"
        a._screens_off = a._dictation = a._dict_enter_pending = False
        a._dict_check_at = a._dict_stopped_at = 0
        a._pad_held, a._last_pad_tap, a._group_held = {}, {}, {}
        a.focused_monitor = Mock()
        a.stop = threading.Event()
        self.clock = self.enterContext(patch.object(app.clock, "now", return_value=100))
        self.command = self.enterContext(patch.object(app.hypr, "dictation"))
        self.status = self.enterContext(patch.object(app.subprocess, "run"))
        self.enter = self.enterContext(patch.object(app.hypr, "send_enter"))

    def hold(self):
        self.a._on_pad(app.DICTATION_PAD, True, 0.7)
        self.clock.return_value += 1
        self.a._pad_long_press()

    def test_limit_does_not_restart_under_same_finger(self):
        self.hold()
        self.status.return_value = Mock(returncode=0, stdout="transcribing\n")
        self.clock.return_value += 60
        self.a._watch_dictation(self.clock())
        self.a._pad_long_press()
        self.assertFalse(self.a._dictation)
        self.command.assert_called_once_with("start")
        self.a._on_pad(app.DICTATION_PAD, False, 0)
        self.hold()
        self.assertTrue(self.a._dictation)
        self.assertEqual(self.command.call_count, 2)

    def test_failed_poll_preserves_stop_on_release(self):
        self.hold()
        self.status.side_effect = [subprocess.TimeoutExpired("voxtype", 2),
                                   Mock(returncode=1, stdout="idle"),
                                   Mock(returncode=0, stdout="unknown")]
        for now in (105, 106, 107):
            self.a._watch_dictation(now)
            self.assertTrue(self.a._dictation)
        self.a._on_pad(app.DICTATION_PAD, False, 0)
        self.command.assert_called_with("stop")

    def test_old_status_cannot_cancel_new_take(self):
        self.hold()
        def poll(*args, **kwargs):
            self.a._on_pad(app.DICTATION_PAD, False, 0)
            self.clock.return_value = 110
            self.a._on_button("rec", True)
            return Mock(stdout="idle", returncode=0)
        self.status.side_effect = poll
        self.a._watch_dictation(109)
        self.assertTrue(self.a._dictation)

    def test_failed_start_does_not_retry_until_new_press(self):
        self.command.side_effect = OSError("offline")
        self.hold()
        self.a._pad_long_press()
        self.assertFalse(self.a._dictation)
        self.command.assert_called_once_with("start")

    def test_submit_waits_for_confirmed_idle_and_cancels_on_new_take(self):
        self.a.stop = Mock()
        self.a.stop.wait.return_value = False
        self.a._dictation_at = 100

        def run_waiter():
            with patch.object(app.threading, "Thread") as thread:
                self.a._enter_when_transcribed()
                thread.call_args.kwargs["target"]()

        idle = Mock(stdout="idle\n", returncode=0)
        self.status.side_effect = [Mock(stdout="error", returncode=1),
                                   Mock(stdout="transcribing", returncode=0), idle]
        run_waiter()
        self.assertEqual(self.status.call_count, 3)
        self.enter.assert_called_once_with()

        def new_take(*args, **kwargs):
            self.a._dictation_at += 1
            return idle

        self.status.side_effect = new_take
        run_waiter()
        self.enter.assert_called_once_with()
        self.assertFalse(self.a._dict_enter_pending)

    def test_unplug_discards_holds_and_stops_recorder(self):
        self.hold()
        self.a._pad_held[0] = 90
        self.a._device_lost()
        self.command.assert_called_with("stop")
        self.assertFalse(self.a._dictation)
        self.assertFalse(self.a._pad_held)
        self.assertFalse(self.a._last_pad_tap)
