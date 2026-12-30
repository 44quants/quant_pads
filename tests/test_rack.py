# Copyright (C) 2026 Krzysztof Suchcicki
# SPDX-License-Identifier: AGPL-3.0-or-later

"""Several controllers: what they share, and what stays their own."""

from pathlib import Path
import sys
import tempfile
import threading
import unittest
from unittest import mock

from quant_pads import app, hypr, jobs, maschine, rack
from quant_pads.desk import Desk


class FindTest(unittest.TestCase):
    def setUp(self):
        self.base = Path(self.enterContext(tempfile.TemporaryDirectory()))

    def node(self, name, serial, pid="1140", port="1-2"):
        d = self.base/name/"device"
        d.mkdir(parents=True)
        (d/"uevent").write_text(f"DRIVER=hid-generic\nHID_ID=0003:000017CC:0000{pid}\n"
                                f"HID_PHYS=usb-0000:00:14.0-{port}/input2\nHID_UNIQ={serial}\n")

    def test_by_serial_in_the_order_of_the_nodes(self):
        self.node("hidraw10", "BBB")
        self.node("hidraw2", "AAA")
        self.node("hidraw3", "CCC", pid="1700")         # another model
        (self.base/"hidraw4").mkdir()                   # gone while looking
        self.assertEqual(list(maschine.find_units(self.base).items()),
                         [("AAA", "/dev/hidraw2"), ("BBB", "/dev/hidraw10")])

    def test_units_without_a_serial_are_told_apart_by_port(self):
        self.node("hidraw1", "", port="1")
        self.node("hidraw2", "", port="2")
        units = maschine.find_units(self.base)
        self.assertEqual(len(units), 2)
        self.assertFalse(any("/" in serial for serial in units))   # part of a file name

    def test_a_unit_comes_back_as_itself(self):
        with mock.patch.object(maschine, "find_units", return_value={"A": "a", "B": "b"}):
            self.assertEqual(maschine.find_hidraw("B"), "b")
            self.assertEqual(maschine.find_hidraw(), "a")
            self.assertIsNone(maschine.find_hidraw("C"))


class RackTest(unittest.TestCase):
    def setUp(self):
        self.enterContext(mock.patch("builtins.print"))
        self.found = {"A": "/a"}
        self.enterContext(mock.patch.object(maschine, "find_units", lambda: self.found))
        self.open = self.enterContext(mock.patch.object(
            maschine, "MaschineMK2", side_effect=lambda path, serial: mock.Mock(serial=serial)))
        self.made = []
        self.rack = rack.Rack(self.make)
        self.addCleanup(self.rack.shutdown)

    def make(self, dev):
        a = mock.Mock(stop=threading.Event())
        a.run = a.stop.wait
        self.made.append(dev.serial)
        return a

    def test_a_new_unit_joins_and_a_known_one_keeps_its_app(self):
        self.rack.scan()
        self.found = {}                                 # unplugged
        self.rack.scan()
        self.found = {"A": "/other", "B": "/b"}
        self.rack.scan()
        self.assertEqual(self.made, ["A", "B"])

    def test_waits_for_permission(self):
        self.open.side_effect = [PermissionError("no"), PermissionError("no"),
                                 mock.Mock(serial="A")]
        for expected in (0, 0, 1):
            self.rack.scan()
            self.assertEqual(len(self.rack.units), expected)

    def test_a_dead_loop_is_not_hidden(self):
        self.rack.scan()
        self.rack.units["A"][0].stop.set()
        with mock.patch.object(rack, "SCAN_SECS", 0.01), \
                self.assertRaises(RuntimeError):
            self.rack.run(threading.Event())

    def test_everybody_says_goodbye(self):
        self.found = {"A": "/a", "B": "/b"}
        self.rack.scan()
        self.rack.shutdown()
        for a, thread in self.rack.units.values():
            a.shutdown.assert_called_once_with()
            self.assertFalse(thread.is_alive())


class TogetherTest(unittest.TestCase):
    """Two real Apps on one desk, without threads or hardware."""

    def setUp(self):
        self.tmp = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(mock.patch("builtins.print"))
        self.enterContext(mock.patch.object(app, "STATE_PATH", self.tmp + "/brightness"))
        self.enterContext(mock.patch.object(app, "BUTTONS_PATH", "/nonexistent"))
        self.enterContext(mock.patch.object(app.threading, "Thread"))
        self.enterContext(mock.patch.object(
            app.jobs, "submit", lambda lane, key, job, owner=None: lane == "state" and job()))
        self.hypr = {n: self.enterContext(mock.patch.object(hypr, n)) for n in (
            "poll", "dictation", "focus_workspace", "focus_monitor", "focus_window")}
        self.desk = Desk()
        self.a, self.b = self.unit("A"), self.unit("B")
        self.a.state = hypr.State(monitors=[
            hypr.Monitor("L", 1, 11, True, group="A"), hypr.Monitor("R", 0, 2, False, group="B")])

    def unit(self, serial):
        with mock.patch.object(maschine.os, "open", return_value=-1):
            dev = maschine.MaschineMK2("/fake", serial)
        dev._write = lambda data: True
        a = app.App(dev, app.load_config(), desk=self.desk)
        return a

    def hold(self, a, name, secs=2.0):
        now = 5000.0
        with mock.patch.object(app.clock, "now", side_effect=lambda: now):
            a._on_button(name, True)
            now += secs
            a._watch_hold(now)
            a._on_button(name, False)

    def test_each_has_its_mode_and_both_see_the_agents(self):
        self.a._enter_mode("audio")
        self.a.ws_agents = {11: {"claude"}}
        self.assertEqual((self.a._mode, self.b._mode), ("audio", "control"))
        self.assertEqual(self.b.ws_class(11), "agent_idle")

    def test_one_poll_serves_all(self):
        with mock.patch.object(app.App, "poll") as poll:
            for u in (self.a, self.b, self.a, self.b):
                u._poll_desktop(1000.0)
            self.assertEqual(poll.call_count, 1)
            self.b._mode = "games"
            self.b._poll_desktop(1000.1)            # must not make the other one poll
            self.a._poll_desktop(1000.1)
            self.assertEqual(poll.call_count, 1)
            self.b._mode = "control"
            self.b._poll_desktop(1000.2)            # back, and up to date at once
            self.assertEqual(poll.call_count, 2)
            with self.desk.polling:
                self.a._poll_desktop(2000.0)        # busy: skip, don't wait
            self.assertEqual(poll.call_count, 2)
            self.a._poll_desktop(2000.0)
            self.assertEqual(poll.call_count, 3)

    def test_a_tap_switches_on_release(self):
        focus = self.hypr["focus_monitor"]
        self.a._on_button("group_B", True)
        focus.assert_not_called()
        self.a._on_button("group_B", False)
        focus.assert_called_once_with("R")
        self.hold(self.a, "group_A", 1.9)                   # let go too early to pin
        focus.assert_called_with("L")
        self.assertEqual(self.a._pin, "")
        focus.reset_mock()
        self.a._on_button("group_C", True)                  # no such monitor
        self.a._on_button("group_C", False)
        self.a._on_button("group_B", False)                 # pressed in another mode
        self.a._on_button("group_B", True)
        self.a._enter_mode("audio")
        self.a._enter_mode("control")
        self.a._on_button("group_B", False)
        self.a._on_button("group_B", True)
        self.a._device_lost()
        self.a._watch_hold(app.clock.now() + 9)
        focus.assert_not_called()
        self.assertEqual(self.a._pin, "")

    def test_the_hold_says_what_it_does(self):
        a, now, titles = self.a, 5000.0, []
        a._splash_until = 0.0
        with mock.patch.object(app.clock, "now", side_effect=lambda: now), \
                mock.patch.object(app.assign, "draw_hold",
                                  side_effect=lambda c, f, b, title, t: titles.append(title)):
            for name, a._pin in (("group_A", "L"), ("group_B", "")):
                a._on_button(name, True)
                for step in (0.1, 0.9):
                    now += step
                    a._disp_at = [0.0, 0.0]
                    a.update_screens()
                a._group_held.clear()
            a._on_button("group_B", True)
            a._watch_hold(now + 2.0)
        self.assertEqual(titles, ["UNPIN MONITOR A", "PIN TO MONITOR B"])
        self.assertEqual(a._notice[0], "Pinned to B")

    def test_a_pin_turns_the_other_groups_down(self):
        a, focus = self.b, self.hypr["focus_monitor"]
        def shown(at):
            with mock.patch.object(app.ui, "badge") as badge:
                a._draw_notice(app.lcd.Canvas(), at)
            return [call.args[4] for call in badge.call_args_list]
        a._pin = "R"
        self.hold(a, "group_A")
        self.hold(a, "group_A", 0.1)
        focus.assert_not_called()
        self.assertEqual(a._pin, "R")
        for name in ("group_A", "group_H"):
            a._refused_until = 0.0
            self.hold(a, name, 0.1)
            self.assertEqual(shown(5001.0), ["Hold B 2s to unpin"])
        self.assertEqual(shown(5004.0), [])
        self.hold(a, "group_B", 0.1)                        # its own still switches
        focus.assert_called_once_with("R")
        self.hold(a, "group_B")
        self.assertEqual(a._pin, "")
        self.assertEqual(shown(5002.5), ["Unpinned"])
        self.hold(a, "group_A", 0.1)
        focus.assert_called_with("L")
        # An unplugged monitor can't be held to unpin, so nothing is locked.
        a._pin = "gone"
        self.hold(a, "group_B", 0.1)
        focus.assert_called_with("R")

    def test_pinning_drops_a_second_held_group(self):
        a = self.a
        with mock.patch.object(app.clock, "now", return_value=5000.0):
            a._on_button("group_A", True)
            a._on_button("group_B", True)
            a._watch_hold(5002.0)
            a._watch_hold(5003.0)
            a._on_button("group_B", False)
        self.assertEqual(a._pin, "L")
        self.hypr["focus_monitor"].assert_not_called()

    def test_a_pinned_unit_stays_on_its_monitor(self):
        self.hold(self.b, "group_B")
        self.hypr["focus_monitor"].assert_not_called()
        self.assertEqual((self.a.focused_monitor().name, self.b.focused_monitor().name), ("L", "R"))
        self.b._on_pad(3, True, 1)
        self.hypr["focus_workspace"].assert_called_with(4, "R")
        self.a._on_pad(3, True, 1)
        self.hypr["focus_workspace"].assert_called_with(4, "L")
        for u in (self.a, self.b):
            u.update_groups()
        bright = [[sum(u.dev._group_leds[g*6:g*6 + 6]) for g in (0, 1)] for u in (self.a, self.b)]
        self.assertGreater(bright[0][0], bright[0][1])
        self.assertGreater(bright[0][1], 0)
        self.assertEqual(bright[1][0], 0)                   # off while pinned
        self.assertGreater(bright[1][1], 0)
        self.assertEqual(self.unit("B")._pin, "R")          # also after a restart
        self.assertEqual(self.unit("A")._pin, "")
        monitors = self.a.state.monitors
        self.a.state.monitors = monitors[:1]                # switched off
        self.assertEqual(self.b.focused_monitor().name, "L")
        self.b.update_groups()
        self.assertTrue(any(self.b.dev._group_leds[:6]))    # and usable again
        self.a.state.monitors = monitors
        self.assertEqual(self.b.focused_monitor().name, "R")
        self.hold(self.b, "group_B")
        self.assertEqual(self.b.focused_monitor().name, "L")
        self.assertEqual(self.unit("B")._pin, "")

    def test_brightness_is_remembered_per_unit(self):
        self.a.dev.brightness = 0.4
        self.a._save_brightness()
        self.assertEqual(self.unit("A").dev.brightness, 0.4)
        self.assertEqual(self.unit("C").dev.brightness, 1.0)
        # the file from the time of a single controller
        for old, new in (("0.6", 0.6), ("0.0", 1.0)):
            Path(self.tmp, "brightness").write_text(old)
            self.assertEqual(self.unit("C").dev.brightness, new)
        self.a.dev.brightness = 0.0
        self.a._save_brightness()
        self.assertTrue(self.unit("A")._screens_off)

    def test_look_of_the_screens_is_remembered_per_unit(self):
        self.a._save_brightness()
        for what in ("contrast", "backlight"):      # or a new default never arrives
            self.assertFalse(Path(self.tmp, f"{what}-A").exists())
        self.a.dev.contrast, self.a.dev.backlight = 50, 28
        self.a._save_brightness()
        self.assertEqual(self.unit("A").dev.backlight, 28)
        self.assertEqual(self.unit("A").dev.contrast, 50)
        self.assertEqual(self.unit("C").dev.contrast, 25)
        self.assertEqual(self.unit("C").dev.backlight, 35)
        for bad in ("0", "900", "x"):
            Path(self.tmp, "backlight-A").write_text(bad)
            self.assertEqual(self.unit("A").dev.backlight, 35)

    def test_one_take_for_both(self):
        self.a._on_button("rec", True)
        self.assertTrue(self.b._dictation)
        self.b._enter_mode("audio")                 # none of its business
        self.b._device_lost()
        self.assertTrue(self.a._dictation)
        self.b._mode = "control"
        self.b._on_button("rec", True)              # but it can stop it
        self.assertFalse(self.a._dictation)
        self.assertEqual(self.hypr["dictation"].call_args_list,
                         [mock.call("start"), mock.call("stop")])
        self.b._on_button("rec", True)
        self.b._enter_mode("audio")
        self.assertFalse(self.a._dictation)

    def test_the_wheels_share_their_place(self):
        st = self.a.state
        st.clients = [hypr.Client(n, 1, ws, "foot", "") for n, ws in
                      (("a", 11), ("b", 11), ("c", 12))]
        st.active_win = "a"
        self.hypr["poll"].return_value = st
        self.hypr["focus_window"].side_effect = lambda w: setattr(st, "active_win", w)
        self.a._jog_cycle(1)
        self.b._jog_cycle(1)
        self.assertEqual(st.active_win, "c")
        self.a._jog_cycle(-1)
        self.assertEqual(st.active_win, "b")

    def test_the_eq_stays_until_the_last_one_leaves(self):
        x, y = self.a._audio, self.b._audio
        self.assertIs(x.eq, y.eq)
        with mock.patch.multiple(x.eq, route=mock.DEFAULT, unroute=mock.DEFAULT,
                                 gains=mock.DEFAULT) as eq, \
                mock.patch.multiple(x.spectrum, start=mock.DEFAULT, stop=mock.DEFAULT) as spec:
            eq["gains"].return_value = [2.0]*8
            x.enter()
            y.enter()
            self.assertEqual(y._gains, [2.0]*8)
            x.on_encoder(1, 1000)
            self.assertEqual(y._gains[0], 12)       # one curve on both
            x.exit()
            eq["unroute"].assert_not_called()
            spec["stop"].assert_not_called()
            y.exit()
            eq["unroute"].assert_called_once_with()
            spec["stop"].assert_called_once_with()

    def test_two_parties(self):
        x, y = self.a._audio, self.b._audio
        x._swing()
        y._swing()
        self.assertEqual(len(x.spectrum.listeners), 2)
        x.end_party()
        self.assertEqual(x.spectrum.listeners, [y.party.feed])


class LaneTest(unittest.TestCase):
    def test_owners_do_not_replace_each_others_jobs(self):
        lane, go, done, ran = jobs.Lane("t"), threading.Event(), threading.Event(), []
        lane.submit("wait", go.wait)
        a, b = object(), object()
        lane.submit("x", lambda: ran.append("old"), a)
        lane.submit("x", lambda: ran.append("b"), b)
        lane.submit("x", lambda: ran.append("a"), a)
        lane.submit("end", done.set)
        go.set()
        self.assertTrue(done.wait(5))
        self.assertEqual(sorted(ran), ["a", "b"])


@unittest.skipIf(app.jam is None, "needs numpy")
class DuetTest(unittest.TestCase):
    def test_threads_stay_quick_until_the_last_drummer_leaves(self):
        before = sys.getswitchinterval()
        app.jam._hurry("a", True)
        app.jam._hurry("b", True)
        app.jam._hurry("a", False)
        self.assertLess(sys.getswitchinterval(), 0.001)
        app.jam._hurry("b", False)
        self.assertAlmostEqual(sys.getswitchinterval(), before)


if __name__ == "__main__":
    unittest.main()
