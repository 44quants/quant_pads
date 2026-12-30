# Copyright (C) 2026 Krzysztof Suchcicki
# SPDX-License-Identifier: AGPL-3.0-or-later

"""Workspaces on a display button: capture, buttons.toml, layout, dialog."""
import os
from pathlib import Path
import tempfile
import threading
import tomllib
import types
import unittest
from unittest import mock

from quant_pads import app, apps, assign, hypr, lcd
from test_screens import BIG, SMALL, CheckedCanvas

CFG = {"agent_comms": {"claude", "ollama"}, "terminal_classes": {"foot"}}
QFIT = {"serve": "omarchy-launch-terminal /home/me/.local/bin/qfit serve", "port": 8401,
        "open": 'omarchy-launch-webapp "http://127.0.0.1:8401/?token=$(cat ~/t)"'}
ENTRIES = [
    apps.Entry("QuantFit.desktop", "QuantFit", 'omarchy-launch-webapp "http://127.0.0.1:8401/"'),
    apps.Entry("QuantLab.desktop", "QuantLab", 'omarchy-launch-webapp "http://127.0.0.1:8402"'),
    apps.Entry("WhatsApp.desktop", "WhatsApp", "omarchy-launch-webapp https://web.whatsapp.com/"),
    apps.Entry("Game Vibes.desktop", "Game Vibes", "omarchy-games-vibes-launch",
               "chrome-127.0.0.1__game-vibes-Default"),
    apps.Entry("com.google.Chrome.desktop", "Google Chrome", "chrome %U", "Google-chrome"),
    apps.Entry("google-chrome.desktop", "Google Chrome", "chrome %U", "Google-chrome"),
    apps.Entry("org.gnome.Maps.desktop", "Maps", "gnome-maps %U"),
]


def window(klass, pid=1, title="", ws=1, x=0, floating=False, **more):
    return hypr.Client(address=f"0x{x}{pid}", pid=pid, workspace_id=ws, klass=klass.lower(),
                       title=title, x=x, w=500, h=500, floating=floating, **more)


def state(*clients):
    return hypr.State(monitors=[
        hypr.Monitor("A", 0, 1, True, w=1000, h=1000), hypr.Monitor("B", 1, 11, False)],
        clients=list(clients))


def look(*clients, stats=None, specs=None, argv=None, cwd=None):
    with mock.patch.object(apps, "_argv", lambda pid: (argv or {}).get(pid, [])), \
            mock.patch.object(apps, "_cwd", lambda pid: (cwd or {}).get(pid, "")):
        finder = apps.Finder(specs or {}, CFG, ENTRIES, stats or {})
        return finder.look(state(*clients))


class CaptureTest(unittest.TestCase):
    def test_terminal_keeps_its_folder_and_agent(self):
        stats = {5: (1, 0, "foot"), 6: (5, 0, "bash"), 7: (6, 0, "claude"),
                 8: (7, 0, "bash"), 9: (8, 0, "claude")}
        (f,), _ = look(window("foot", 5), stats=stats,
                       cwd={6: "/home/me", 7: "/src/pads", 9: "/tmp"})
        self.assertEqual((f.spec["dir"], f.spec["agent"], f.name),
                         ("/src/pads", "claude", "Claude"))
        self.assertEqual(f.spec["place"], [0, 0, 50, 50])

    def test_other_programs_are_not_repeated(self):
        for comm in ("rm", "make", "ollama"):
            stats = {5: (1, 0, "foot"), 6: (5, 0, "bash"), 7: (6, 0, comm)}
            (f,), _ = look(window("foot", 5), stats=stats, cwd={6: "/src", 7: "/x"})
            self.assertEqual(f.spec, {"run": apps.TERMINAL, "dir": "/src",
                                      "place": [0, 0, 50, 50]})

    def test_windows_of_one_process_never_get_a_wrong_folder(self):
        found, _ = look(window("foot", 5), window("foot", 5, x=500),
                        stats={6: (5, 0, "bash")}, cwd={6: "/src"})
        self.assertEqual([("dir" in f.spec, f.detail) for f in found],
                         [(False, "folder unknown")]*2)

    def test_apps_start_through_their_desktop_entry(self):
        found, _ = look(window("google-chrome"), window("org.gnome.maps", x=9))
        self.assertEqual([f.spec["run"] for f in found],
                         ["uwsm-app -- google-chrome.desktop",
                          "uwsm-app -- org.gnome.Maps.desktop"])

    def test_web_apps(self):
        found, skipped = look(
            window("chrome-web.whatsapp.com__-Default"),
            window("chrome-example.org__some_page-Default", x=1),
            window("chrome-127.0.0.1__game-vibes-Default", x=2),
            window("chrome-127.0.0.1__-Default", x=3, title="QuantFit — Local Models"),
            window("chrome-127.0.0.1__-Default", x=4, title="Who knows"),
            specs={"display2": QFIT})
        self.assertEqual([f.spec.get("run") for f in found], [
            "omarchy-launch-webapp https://web.whatsapp.com/",
            "omarchy-launch-webapp https://example.org/some/page",
            "uwsm-app -- 'Game Vibes.desktop'", None])
        self.assertEqual({k: found[3].spec[k] for k in QFIT}, QFIT)    # with its token
        self.assertEqual(skipped, ["Who knows"])

    def test_a_server_window_starts_the_server_and_the_web_app_only_opens(self):
        # The button may already hold apps, its old command still knows the port.
        for specs in ({"display2": QFIT}, {"display2": {"apps": [{"run": "x"}], "before": QFIT}}):
            found, _ = look(
                window("foot", 5), window("chrome-127.0.0.1__-Default", x=9, title="QuantFit"),
                stats={6: (5, 0, "python")}, specs=specs,
                argv={6: ["python", "/opt/bin/qfit", "serve"]})
            server, web = (f.spec for f in found)
            self.assertEqual((server["serve"], server.get("open")), (QFIT["serve"], None))
            self.assertEqual((web.get("serve"), web["open"]), (None, QFIT["open"]))

    def test_only_the_shown_workspace_counts_and_floating_comes_last(self):
        found, _ = look(window("google-chrome", floating=True), window("foot", 5, x=500),
                        window("foot", 6, ws=2), window("foot", 7, ws=-99))
        self.assertEqual([f.spec.get("float") for f in found], [None, True])
        self.assertEqual(look(), ([], []))

    def test_unknown_program_falls_back_to_its_command_line(self):
        (f,), _ = look(window("odd", 5), argv={5: ["/bin/sh", "a b"]})
        self.assertEqual(f.spec["run"], "uwsm-app -- /bin/sh 'a b'")
        self.assertEqual(look(window("odd", 5, title="Odd"), argv={5: ["/gone/x"]}), ([], ["Odd"]))

    def test_names(self):
        F = apps.Found
        self.assertEqual(apps.suggest([F("Claude", "", {}, "/src/quant_pads"), F("Maps", "", {})]),
                         "QUANTP")
        self.assertEqual(apps.suggest([F("Claude", "", {}, "/a"), F("My Maps", "", {}, "/b"),
                                       F("Zażółć", "", {})]), "ZA")
        self.assertEqual(apps.suggest([F("Terminal", "", {}, os.path.expanduser("~"))]), "TERMIN")


USERS = '''# mine
[display1]
run = "files"   # opens files

# starts a server
  [ display2 ]  # q
serve = "x serve"
port = 8401
open = 'y "$(cat ~/t)"'

# the last one
[display3]
run = "z"
'''
NEW = [{"run": 'a "b" \\ ż', "dir": "/x", "place": [0, 0.5, 50, 100.0]}, {"run": "c", "float": True}]


class ButtonsFileTest(unittest.TestCase):
    def test_round_trip_gives_the_users_file_back(self):
        text = apps.assign(USERS, "display2", "WORK", NEW)
        table = app._button_table(tomllib.loads(text))
        self.assertEqual(table["display2"]["apps"], NEW)
        self.assertEqual(table["display2"]["before"]["port"], 8401)
        for line in USERS.splitlines():
            if "display2" not in line:
                self.assertIn(line, text.splitlines())
        again = apps.assign(text, "display2", "OTHER", NEW[:1])
        self.assertEqual(tomllib.loads(again)["display2"]["before"]["port"], 8401)
        back = apps.remove(again, "display2")
        self.assertEqual(back, USERS.replace("[ display2 ]", "[display2]"))

    def test_a_button_without_a_past(self):
        for start in ("", "# nothing yet\n", USERS):
            text = apps.assign(start, "display8", "A", NEW)
            self.assertEqual(tomllib.loads(text)["display8"], {"label": "A", "apps": NEW})
            self.assertEqual(tomllib.loads(apps.remove(text, "display8")), tomllib.loads(start))

    def test_odd_files_are_refused(self):
        for text in ('display2 = { run = "x" }\n', 'display2.run = "x"\n', "[broken",
                     'a = """\n[display2]\n"""\n[display2]\nrun = "x"\n'):
            with self.assertRaises(ValueError):
                apps.assign(text, "display2", "A", NEW)
        with self.assertRaises(ValueError):
            apps.remove(USERS, "display2")

    def test_save_keeps_links_and_a_backup_and_survives_errors(self):
        with tempfile.TemporaryDirectory() as tmp:
            real, link = tmp + "/real.toml", tmp + "/buttons.toml"
            with open(real, "w") as fh:
                fh.write(USERS)
            os.chmod(real, 0o600)
            os.symlink(real, link)
            apps.save(link, lambda t: apps.assign(t, "display2", "A", NEW))
            self.assertTrue(os.path.islink(link))
            self.assertEqual(os.stat(real).st_mode & 0o777, 0o600)
            self.assertEqual(Path(real + ".bak").read_text(), USERS)
            before = Path(real).read_text()
            with self.assertRaises(ValueError):
                apps.save(link, lambda t: apps.remove(t, "display1"))
            self.assertEqual(Path(real).read_text(), before)
            apps.save(tmp + "/new/buttons.toml", lambda t: apps.assign(t, "display1", "A", NEW))
            self.assertTrue(os.path.exists(tmp + "/new/buttons.toml"))

    def test_bad_apps_disable_one_button(self):
        ok = {"run": "x"}
        for bad in ("x", [], [1], [{}], [{"run": 1}], [{"run": "x", "place": [1]}],
                    [{"run": "x", "place": [0, 0, 0, 5]}], [{"run": "x", "port": 0}],
                    [{"run": "x", "apps": [ok]}]):
            with mock.patch("builtins.print"):
                self.assertEqual(app._button_table({"display1": {"apps": bad}, "display2": ok}),
                                 {"display2": ok}, bad)


class FakeDesktop:
    """Opens a window for every command. Tiles are not its business."""

    def __init__(self, case, windows=(), slow=()):
        self.log, self.windows, self.slow, self.ws = [], list(windows), slow, 1
        for name in ("split_next", "resize_window", "float_window", "focus_window"):
            case.enterContext(mock.patch.object(
                apps.hypr, name, lambda *a, name=name: self.log.append((name, *a))))
        case.enterContext(mock.patch.object(apps.hypr, "exec_cmd", self.run))
        case.enterContext(mock.patch.object(apps.hypr, "poll", self.poll))
        case.enterContext(mock.patch("builtins.print"))
        self.now = 0.0
        case.enterContext(mock.patch.object(apps.clock, "now", lambda: self.now))
        self.stop = types.SimpleNamespace(wait=self.wait)

    def wait(self, secs):
        self.now += secs
        return False

    def run(self, cmd):
        self.log.append(("run", cmd))
        if cmd not in self.slow:
            self.windows.append(cmd)

    def poll(self):
        return hypr.State(
            monitors=[hypr.Monitor("A", 0, self.ws, True, 100, 0, 1000, 1000)],
            clients=[hypr.Client(w, 1, 1, "x", "") for w in self.windows])

    def launch(self, specs, up=lambda port: False):
        apps.Launcher(specs, up, self.stop).run()
        return [entry[1] for entry in self.log if entry[0] == "run"]


def at(run, *place, **more):
    return {"run": run, "place": list(place), **more}


class LaunchTest(unittest.TestCase):
    GRID = [at("a", 0, 0, 50, 100), at("b", 50.5, 0, 49.5, 40), at("c", 50.5, 40.4, 49.5, 59.6)]

    def test_splits_are_found_and_stacks_are_not(self):
        a, b, c = self.GRID
        self.assertEqual(apps.tree([c, a, b]), (0, a, (1, b, c)))
        self.assertIsNone(apps.tree([a, a]))
        # Four windows around a middle: no straight cut goes through.
        self.assertIsNone(apps.tree([at("a", 0, 0, 60, 40), at("b", 60, 0, 40, 60),
                                     at("c", 40, 60, 60, 40), at("d", 0, 40, 40, 60)]))

    def test_an_empty_workspace_gets_its_layout(self):
        d = FakeDesktop(self)
        d.launch([*self.GRID, at("f", 10, 20, 30, 40, float=True)])
        self.assertEqual(d.log, [
            ("run", "a"), ("split_next", "a", "r"), ("run", "b"), ("resize_window", "a", 500, 1000),
            ("split_next", "b", "d"), ("run", "c"), ("resize_window", "b", 495, 400),
            ("run", "f"), ("float_window", "f", 200, 200, 300, 400), ("focus_window", "a")])

    def test_next_to_other_apps_hyprland_decides(self):
        d = FakeDesktop(self, ["old"])
        d.launch([*self.GRID, at("f", 10, 20, 30, 40, float=True)])
        self.assertEqual(d.log, [("run", x) for x in "abcf"])

    def test_missing_places_or_a_single_app_need_no_layout(self):
        for specs in ([{"run": "a"}, self.GRID[1]], [self.GRID[0]]):
            d = FakeDesktop(self)
            self.assertEqual(len(d.launch(specs)), len(specs))
            self.assertEqual({entry[0] for entry in d.log}, {"run"})

    def test_everything_opens_once_when_the_layout_fails(self):
        d = FakeDesktop(self, slow=("b",))
        self.assertEqual(d.launch(self.GRID), ["a", "b", "c"])
        d = FakeDesktop(self)
        wait = d.wait
        d.stop.wait = lambda secs: setattr(d, "ws", 2) or wait(secs)   # the user walks off
        self.assertEqual(d.launch(self.GRID), ["a", "b", "c"])

    def test_a_lost_answer_never_stops_the_rest(self):
        for lost in range(1, 8):
            d, polls = FakeDesktop(self), []
            def poll():
                polls.append(1)
                if len(polls) == lost:
                    raise ValueError("no answer")
                return d.poll()
            with mock.patch.object(apps.hypr, "poll", poll):
                self.assertEqual(d.launch(self.GRID), ["a", "b", "c"], lost)

    def test_the_server_comes_before_its_web_app(self):
        web = {"open": "web", "port": 1, "place": [0, 0, 50, 100]}
        server = {"serve": "srv", "port": 1, "place": [50, 0, 50, 100]}
        for windows in ((), ("old",)):
            d = FakeDesktop(self, windows)
            self.assertEqual(d.launch([web, server], lambda p: "srv" in d.windows), ["srv", "web"])
            if not windows:
                self.assertIn(("split_next", "srv", "l"), d.log)
        # Already running somewhere: no second one.
        self.assertEqual(FakeDesktop(self).launch([web, server], lambda p: True), ["web"])
        d = FakeDesktop(self)
        self.assertEqual(d.launch([{**web, "serve": "srv"}], lambda p: "srv" in d.windows),
                         ["srv", "web"])

    def test_commands(self):
        with tempfile.TemporaryDirectory(prefix="a b") as tmp, \
                mock.patch.object(apps.pwd, "getpwuid",
                                  return_value=types.SimpleNamespace(pw_shell="/bin/bash")), \
                mock.patch("builtins.print"):
            self.assertEqual(
                apps.command({"run": apps.TERMINAL, "dir": tmp, "agent": "claude"}),
                f"{apps.TERMINAL} --dir='{tmp}' /bin/bash -ic 'claude; exec /bin/bash'")
            self.assertEqual(apps.command({"run": "foot x", "dir": tmp}), f"cd '{tmp}' && foot x")
            self.assertIn(os.path.expanduser("~"),
                          apps.command({"run": "foot", "dir": tmp + "/gone"}))


class DialogTest(unittest.TestCase):
    def test_wheel_types_a_name(self):
        d = assign.Assign("2", [("Claude", "~")], name="QUANTP")
        d.turn(-1)
        self.assertIsNone(d.button_down("main"))        # replaces the suggestion
        d.turn(3)
        for _ in range(9):
            d.button_down("main")
        self.assertEqual(d.name, "+CCCCC")
        d.button_down("display6")
        d.button_down("erase")
        d.button_down("display5")
        self.assertEqual(d.name, "+CCC ")
        self.assertEqual((d.button_down("display8"), d.button_down("display7")), ("save", "cancel"))

    def test_an_empty_name_is_not_saved(self):
        d = assign.Assign("2", [("Claude", "~")])
        self.assertEqual((d.button_down("display5"), d.button_down("enter")), (None, None))
        self.assertEqual(d.name, "")
        self.assertEqual(assign.Assign("2", []).button_down("enter"), "save")

    def test_everything_fits(self):
        many = [("A very long application name", ""), ("Claude", "/home/me/" + "deep/"*9 + "end"),
                ("Slack", ""), ("Terminal", "x"*40)]
        for rows in ([], many[:1], many[:2], many):
            for skipped in ((), ("One long title of a window",), ("a", "b")):
                for name in ("", "ABC", "ABCDEF"):
                    d = assign.Assign("8", rows, skipped, name, True)
                    for note in (False, True):
                        if note:
                            d.button_down("display1")
                        left, right = CheckedCanvas(), CheckedCanvas()
                        d.draw_left(left, SMALL, assign.clock.now())
                        d.draw_right(right, SMALL, BIG, 0.0)
                        if skipped and rows:
                            self.assertTrue(any("Can't save" in x for x in left.labels))
        d = assign.Assign("8", many[1:2])
        left = CheckedCanvas()
        d.draw_left(left, SMALL, 0)
        self.assertTrue(any(x.startswith("../") and x.endswith("/end") for x in left.labels))
        assign.draw_hold(CheckedCanvas(), SMALL, BIG, "ASSIGN BUTTON 8", 1.0)


class HoldTest(unittest.TestCase):
    """The button, the wheel and the file together, with lanes run inline."""

    def setUp(self):
        tmp = self.enterContext(tempfile.TemporaryDirectory())
        self.path = tmp + "/buttons.toml"
        with open(self.path, "w") as fh:
            fh.write('[display2]\nrun = "old"\n')
        patch = lambda *a, **k: self.enterContext(mock.patch.object(*a, **k))
        patch(app, "BUTTONS_PATH", self.path)
        patch(app.jobs, "submit", lambda lane, key, job, owner=None: job())
        self.ran = patch(app.hypr, "exec_cmd")
        self.close = patch(app.hypr, "close_active")
        self.state = state(window("google-chrome"))
        patch(app.hypr, "poll", lambda: self.state)
        patch(apps, "desktop_entries", lambda: ENTRIES)
        self.enterContext(mock.patch("builtins.print"))
        self.now = 1000.0
        patch(app.clock, "now", lambda: self.now)
        a = self.a = app.App.__new__(app.App)
        a._mode, a._screens_off, a._splash_until = "control", False, 0.0
        a.cfg, a.state = CFG, self.state
        a._buttons_mtime, a._button_specs = 0.0, {}
        a._btn_flash, a._btn_starting = {}, set()
        a._group_held = {}
        a._jog_down = a._jog_dirty = False
        a._jog_dir = a._last_jog_at = a._jog_mute_until = 0
        a.stop = threading.Event()
        a.dev = mock.Mock()

    def press(self, name, secs=0.1):
        self.a._on_button(name, True)
        self.now += secs
        self.a._watch_hold(self.now)
        self.a._on_button(name, False)
        self.now += 0.3

    def said(self):
        return self.a._notice[0]

    def test_a_press_launches_on_release_and_a_broken_hold_does_nothing(self):
        self.a._on_button("display2", True)
        self.ran.assert_not_called()
        self.a._on_button("display2", False)
        self.ran.assert_called_once_with("old")
        self.press("display2", 1.5)
        self.ran.assert_called_once()
        self.assertIsNone(self.a._assign)

    def test_hold_name_save_launch_and_remove(self):
        self.press("display2", 2.0)
        self.ran.assert_not_called()
        self.assertEqual(self.a._assign.name, "GOOGLE")
        self.a._on_encoder(0, 1)
        self.press("main")
        self.a._on_encoder(0, 1)
        self.press("main")
        self.assertEqual(self.a._assign.name, "BC")
        self.close.assert_not_called()                  # the wheel closes windows elsewhere
        self.press("display8")
        self.assertIsNone(self.a._assign)
        self.assertEqual(self.said(), "Button 2 saved")
        self.assertEqual(self.a._button_caption("display2"), "BC")
        self.press("display2")
        self.ran.assert_called_once_with("uwsm-app -- google-chrome.desktop")
        self.assertFalse(self.a._btn_starting)

        self.state = state()
        self.press("display2", 2.0)
        self.assertTrue(self.a._assign.removing)
        self.press("display8")
        self.assertEqual(self.said(), "Button 2 cleared")
        self.assertEqual(Path(self.path).read_text(), '[display2]\nrun = "old"\n')
        self.press("display2", 2.0)
        self.assertEqual((self.a._assign, self.said()), (None, "No apps to save"))

    def test_a_push_that_twists_the_wheel_keeps_the_letter(self):
        self.press("display2", 2.0)
        self.a._on_button("main", True)
        self.a._on_encoder(0, 2)
        self.a._on_button("main", False)
        self.a._on_encoder(0, 1)
        self.assertEqual((self.a._assign.name, self.a._assign.at), ("A", 0))

    def test_ways_out_save_nothing(self):
        before = Path(self.path).read_text()
        for leave in (lambda: self.press("display7"),
                      lambda: setattr(self, "now", self.now + 61) or self.a._watch_hold(self.now),
                      lambda: setattr(self.a, "_assign", None)):
            self.press("display2", 2.0)
            self.assertIsNotNone(self.a._assign)
            leave()
            self.assertIsNone(self.a._assign)
        self.assertEqual(Path(self.path).read_text(), before)
        with open(self.path, "w") as fh:
            fh.write('display2 = { run = "old" }\n')
        self.press("display2", 2.0)
        self.press("enter")
        self.assertEqual(self.said(), "Can't save, see log")

    def test_an_opening_button_is_not_started_twice(self):
        self.a._button_specs = {"display1": {"apps": [{"run": "x"}]}}
        self.a._buttons = lambda: self.a._button_specs
        self.a._btn_starting.add("display1")
        self.press("display1")
        self.ran.assert_not_called()
        self.assertEqual(self.said(), "Still opening")


if __name__ == "__main__":
    unittest.main()
