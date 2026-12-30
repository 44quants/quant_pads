# Copyright (C) 2026 Krzysztof Suchcicki
# SPDX-License-Identifier: AGPL-3.0-or-later

"""Session names, and when the robot says them."""

import json
import os
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest import mock

from quant_pads import activity, app, lcd, robot, sessions

PID = os.getpid()


class TitleTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = tmp.name
        self.enterContext(mock.patch.object(activity, "CLAUDE_SESSIONS", tmp.name))
        self.enterContext(mock.patch.object(sessions, "CODEX_INDEX", tmp.name + "/index"))
        self.enterContext(mock.patch.object(
            sessions.os, "readlink", return_value="/work/quant_arm"))

    def title(self, name):
        return sessions.title(PID, name, self.dir + "/oc.db", self.dir)

    def db(self, name, script):
        db = sqlite3.connect(f"{self.dir}/{name}")
        db.executescript(script)
        db.commit()
        db.close()

    def test_claude(self):
        for info, text in (
                ({"name": "Fix  the\nknobs", "nameSource": "auto"}, "Fix the knobs"),
                ({"name": "quant-arm-2e", "nameSource": "derived"}, "in quant_arm"),
                ({}, "in quant_arm"), ([], "in quant_arm")):
            Path(self.dir, f"{PID}.json").write_text(json.dumps(info))
            self.assertEqual(self.title("claude"), text)

    def test_codex_names_the_main_thread(self):
        ids = ["00000000-0000-7000-8000-000000000001", "00000000-0000-7000-8000-000000000002"]
        files = [f"/s/rollout-2026-12-22T1{i}-00-00-{x}.jsonl" for i, x in enumerate(ids)]
        with mock.patch.object(activity, "_rollouts", return_value=files[::-1]):
            self.assertEqual(self.title("codex"), "in quant_arm")
            rows = [(ids[0], "Old name"), (ids[1], "Second thread"), (ids[0], "New name")]
            Path(self.dir, "index").write_text("oops\n" + "".join(
                json.dumps({"id": i, "thread_name": n}) + "\n" for i, n in rows))
            self.assertEqual(self.title("codex"), "New name")

    def test_opencode_and_devin(self):
        self.assertEqual(self.title("opencode"), "in quant_arm")
        self.db("oc.db", """
            CREATE TABLE session_v2(title,directory,parent_id,time_updated);
            INSERT INTO session_v2 VALUES ('Before it started','/work/quant_arm',NULL,5);
            INSERT INTO session_v2 VALUES ('Sub-agent','/work/quant_arm','x',9e15);
            INSERT INTO session_v2 VALUES ('Elsewhere','/other',NULL,9e15);
        """)
        self.assertEqual(self.title("opencode"), "in quant_arm")
        self.db("oc.db", "INSERT INTO session_v2 VALUES ('Scan','/work/quant_arm',NULL,8e15)")
        self.assertEqual(self.title("opencode"), "Scan")
        self.db("oc.db", "UPDATE session_v2 SET title='New session - 2026-12-25T10:00'")
        self.assertEqual(self.title("opencode"), "in quant_arm")

        self.db("sessions.db", "CREATE TABLE sessions(id,title);"
                               "INSERT INTO sessions VALUES ('s','Minimap')")
        Path(self.dir, "session_locks").mkdir()
        Path(self.dir, "session_locks", "s.lock").write_text(f"{PID}\n")
        self.assertEqual(self.title("devin"), "Minimap")

    def test_home_says_nothing(self):
        with mock.patch.object(sessions.os, "readlink",
                               return_value=os.path.expanduser("~")):
            self.assertEqual(self.title("aider"), "")
        self.assertEqual(self.title("aider"), "in quant_arm")


class IntroTest(unittest.TestCase):
    def test_long_names_turn_pages_and_fit(self):
        text = "Investigate YouTube feed 503s in weather_station_and_news_bot runs"
        cards = sessions.pages(text)
        self.assertGreater(len(cards), 1)
        for rows in cards:
            self.assertLessEqual(len(rows), 2)
            for row in rows:
                self.assertLessEqual(len(row), 17)
        self.assertEqual("".join("".join(r) for r in cards).replace(" ", ""),
                         text.replace(" ", ""))

    def test_every_agent_gets_its_time(self):
        items = [("claude", "Knobs"), ("claude", "Drums"), ("codex", "")]
        said = [sessions.intro(items, t) for t in (0, 4.9, 5, 9.9, 10)]
        self.assertEqual(said, [("claude", ["Knobs"])]*2 + [("claude", ["Drums"])]*2 + [None])
        self.assertIsNone(sessions.intro([], 0))

    def test_said_first_on_every_switch(self):
        a = app.App.__new__(app.App)
        a._identities = {1: {(10, "claude")}, 2: {(20, "claude")}}
        a._titles = {10: "Knobs", 20: "Drums"}
        def says(ws, start, secs):
            last = None
            for i in range(int(secs * 4)):
                last = a._introduce(ws, start + i/4)
            return last
        self.assertEqual(says(1, 100, 4), ("claude", ["Knobs"]))
        self.assertIsNone(says(1, 104, 2))
        self.assertEqual(says(2, 106, 1), ("claude", ["Drums"]))
        self.assertEqual(says(1, 107, 1), ("claude", ["Knobs"]))
        self.assertIsNone(says(1, 108, 5))
        a._titles = {10: "Knobs and jog"}               # it got a better name
        self.assertEqual(says(1, 113, 1), ("claude", ["Knobs and jog"]))
        self.assertIsNone(says(1, 114, 5))
        self.assertIsNotNone(says(1, 200, 1))           # back from another mode
        a._identities = {3: {(30, "opencode"), (31, "opencode")}}
        a._titles = {30: "Arm", 31: "Arm"}              # client and server
        self.assertEqual(says(3, 300, 5), ("opencode", ["Arm"]))
        self.assertIsNone(says(3, 305, 1))

    def test_two_rows_stay_clear_of_the_agent_name(self):
        big, small = lcd.Font([b"\xff"*16]*256, 8, 16), lcd.Font([b"\xff"*8]*256, 8, 8)
        plain, said = lcd.Canvas(), lcd.Canvas()
        robot.caption(plain, "Claude", "active", "", 0, big, small, "claude", 60, [" "])
        robot.caption(said, "Claude", "active", "", 0, big, small, "claude", 60, ["A"*17]*2)
        top = 40 * lcd.ROW_BYTES
        self.assertEqual(plain.buf[:top], said.buf[:top])
        for y in (45, 55):
            self.assertTrue(any(said.buf[y*lcd.ROW_BYTES:(y+1)*lcd.ROW_BYTES]))
        self.assertFalse(any(said.buf[63*lcd.ROW_BYTES:]))


if __name__ == "__main__":
    unittest.main()
