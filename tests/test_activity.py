# SPDX-License-Identifier: GPL-3.0-or-later
import json
from pathlib import Path
import sqlite3
import tempfile
import time
import unittest
from unittest.mock import Mock, patch

from quant_pads import activity, app, hypr, usage


def event(kind):
    return json.dumps({"timestamp": "2026-12-22T22:22:41.632Z", "ordinal": 4,
                       "type": "event_msg", "payload": {"type": kind}}) + "\n"


class CodexTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.a, self.b = [Path(tmp.name, name) for name in ("a", "b")]
        self.turns = activity.CodexTurns()

    def poll(self, *files, age=0):
        with patch.object(activity, "_rollouts", return_value=files):
            return self.turns.poll({10}, time.time() + age)

    def test_partial_writes_and_item_events(self):
        self.a.write_text(event("task_started") + event("item_completed")
                          + json.dumps({"output": event("task_complete")}) + "\n")
        self.assertEqual(self.poll(self.a), {10: True})
        with self.a.open("a") as out:
            out.write(event("task_complete").rstrip())
            out.flush()
            self.assertEqual(self.poll(self.a), {10: True})
            out.write("\n")
        self.assertEqual(self.poll(self.a), {10: False})

    def test_any_open_turn_and_stale_guard(self):
        self.a.write_text(event("task_started"))
        self.b.write_text(event("task_started") + event("turn_aborted"))
        self.assertEqual(self.poll(self.a, self.b), {10: True})
        self.assertEqual(self.poll(self.a, age=activity.STALE_SECS+1), {10: False})
        self.assertEqual(self.poll(self.b), {10: False})
        self.assertEqual(self.poll(), {})
        self.assertFalse(self.turns._cursors)

    @patch.object(activity, "TAIL_BYTES", 256)
    def test_large_tool_output_keeps_known_turn(self):
        self.a.write_text(event("task_started"))
        self.assertEqual(self.poll(self.a), {10: True})
        with self.a.open("a") as out:
            out.write(json.dumps({"result": "x"*500}) + "\n")
        self.assertEqual(self.poll(self.a), {10: True})

    def test_unknown_and_truncated(self):
        self.a.write_text(event("item_completed"))
        self.assertEqual(self.poll(self.a), {})
        self.a.write_text(event("task_started") * 3)
        # Reopen after an unobserved rewrite.
        self.poll()
        self.assertEqual(self.poll(self.a), {10: True})
        self.a.write_text(event("turn_aborted"))
        self.assertEqual(self.poll(self.a), {10: False})


class ControlTest(unittest.TestCase):
    def setUp(self):
        a = self.a = app.App.__new__(app.App)
        with patch.object(app, "CONFIG_PATH", "/dev/null"):
            a.cfg = app.load_config()
        a.cfg["agent_log_dirs"] = {}
        a._activity, a._identities, a._relief_until = {}, {}, {}
        a.ws_agents, a.ws_state = {}, {}
        a._spans, a.ws_work = {}, {}
        a._codex = Mock()
        a._codex.poll.return_value = {}
        a._browser_media = False
        a.state = hypr.State(ws_pids={11: {1, 2}})
        self.m = a.meter = usage.CpuMeter()
        self.m.agents = {10: (1, "claude")}
        self.t = 10

    def poll(self, count=1, cpu=None):
        for _ in range(count):
            self.t += .5
            self.a._poll_agents(cpu or {}, time.time(), self.t)
        return set(self.a.ws_state)

    def test_timer_bridges_gaps_but_not_new_turns(self):
        self.m.agents = {10: (1, "codex")}
        def at(now, busy):
            self.a._codex.poll.return_value = {10: busy}
            with patch.object(app.clock, "now", return_value=now):
                self.poll()
            span = self.a.ws_work.get(11)
            return span and span.elapsed(now)
        self.assertIsNone(at(100, False))
        self.assertEqual(at(101, True), 0)
        # Control stops polling in the other modes. The count goes on.
        self.assertEqual(at(161, True), 60)
        self.assertEqual(at(162, False), 61)
        self.assertEqual(at(164, False), 61)
        self.assertEqual(at(166, True), 65)
        self.assertEqual(at(170, False), 69)
        self.assertEqual(at(176, True), 0)
        # The timer follows a moved window and dies with its process.
        self.a.state.ws_pids = {12: {1}}
        with patch.object(app.clock, "now", return_value=180):
            self.poll()
        self.assertEqual(self.a.ws_work[12].elapsed(180), 4)
        self.m.agents = {20: (1, "codex")}
        self.a._codex.poll.return_value = {20: True}
        with patch.object(app.clock, "now", return_value=181):
            self.poll()
        self.assertEqual(self.a.ws_work[12].elapsed(181), 0)

    def test_stopwatch_and_shared_workspace(self):
        for secs, text in ((0, "00:00"), (3599.9, "59:59"), (3600, "1:00:00"),
                           (35999, "9:59:59"), (36000, "10h00m"),
                           (86399, "23h59m"), (86400, "1d00h"), (-3, "00:00")):
            self.assertEqual(activity.stopwatch(secs), text)
        done, old, new = activity.Span(1, 9), activity.Span(3), activity.Span(5)
        self.assertIs(activity.longest([done, new, old]), old)
        self.assertIs(activity.longest([activity.Span(4, 6), done]), done)

    def test_other_window_and_typing(self):
        self.m.pty_rate = {2: 5000}
        self.assertFalse(self.poll(4, {2: 100}))
        self.m.pty_rate[1] = 1000
        self.m.pty_w_rate[1] = 30
        self.m.agent_io[10] = 5000
        self.assertFalse(self.poll(5))
        self.m.pty_w_rate.clear()
        self.assertEqual(self.poll(2), {11})

    def test_debounce_hold_and_replacement(self):
        self.m.agent_cpu[10] = 20
        self.assertFalse(self.poll())
        self.assertEqual(self.poll(), {11})
        self.m.agent_cpu.clear()
        self.assertEqual(self.poll(2), {11})
        self.assertFalse(self.poll())
        self.assertIn(11, self.a._relief_until)
        self.m.agent_cpu[10] = 20
        self.assertEqual(self.poll(2), {11})
        self.m.agents = {20: (1, "claude")}
        self.assertFalse(self.poll())
        self.assertFalse(self.a._relief_until)

    def test_codex_authoritative_even_with_noise(self):
        self.m.agents = {10: (1, "codex")}
        self.a._codex.poll.return_value = {10: True}
        self.assertEqual(self.poll(), {11})
        self.m.pty_rate[1] = 5000
        self.m.agent_cpu[10] = 90
        self.a._codex.poll.return_value = {10: False}
        self.assertFalse(self.poll())
        self.assertFalse(self.poll(3))

    def test_log_scope_and_mixed_agents(self):
        self.a.state.ws_pids = {11: {1, 2}, 12: {3}}
        self.m.agents.update({20: (2, "opencode"), 30: (3, "claude")})
        self.a._opencode_live = Mock(return_value=False)
        with tempfile.TemporaryDirectory() as tmp:
            Path(tmp, "10").touch()
            self.a.cfg["agent_log_dirs"]["claude"] = [tmp+"/*", tmp+"/{pid}"]
            self.assertEqual(self.poll(3), {11})
        self.assertEqual(self.a.ws_agents[11], {"opencode", "claude"})

    def test_web_presence_and_media(self):
        self.m.agents.clear()
        self.a.state.clients = [hypr.Client("a", 1, 11, "chrome-claude.ai", "")]
        self.assertFalse(self.poll(5, {1: 100}))
        self.assertEqual(self.a.ws_agents, {11: {"claude"}})
        self.a.cfg["browser_agent_cpu"] = 20
        self.assertFalse(self.poll(4, {2: 100}))
        self.assertEqual(self.poll(4, {1: 100}), {11})
        self.a._browser_media = True
        self.assertFalse(self.poll(1, {1: 100}))

    @patch("quant_pads.app.os.readlink", return_value="/repo")
    def test_opencode_legacy_tool_expires(self, _):
        with tempfile.TemporaryDirectory() as tmp, patch.object(
                app, "OPENCODE_DB", tmp+"/db"):
            db = sqlite3.connect(app.OPENCODE_DB)
            self.addCleanup(db.close)
            db.executescript("""
                CREATE TABLE session_v2(id,directory);
                INSERT INTO session_v2 VALUES (1,'/repo');
                CREATE TABLE session_message(id,session_id,time_created,type,data);
                INSERT INTO session_message VALUES (2,1,1,'assistant','{}');
                CREATE TABLE session_part(session_id,message_id,data);
                INSERT INTO session_part VALUES (1,2,'{"state":{"status":"running"}}');
            """)
            self.assertIsNone(self.a._opencode_live({10}))
            db.execute("UPDATE session_message SET time_created=?", (time.time()*1000,))
            db.commit()
            self.assertIs(self.a._opencode_live({10}), True)

    @patch("quant_pads.app.os.readlink", return_value="/repo")
    def test_headless_opencode_progress_after_startup_suspension(self, _):
        # Both run and its serve child are silent during a model wait.
        self.m.agents = {10: (1, "opencode"), 20: (1, "opencode")}
        now = int(time.time() * 1000)
        start = now - 260_000
        with tempfile.TemporaryDirectory() as tmp, patch.object(
                app, "OPENCODE_DB", tmp+"/db"):
            db = sqlite3.connect(app.OPENCODE_DB)
            try:
                db.execute("CREATE TABLE session_v2(directory,time_busy,time_idle,"
                           " time_updated,time_archived,time_suspended)")
                db.executemany("INSERT INTO session_v2 VALUES (?,?,?,?,?,?)", [
                    ("/repo", start-2000, start-1000, start-1000, None, None),
                    ("/repo", start, None, now-44_000, None, start)])
                db.commit()
                self.assertEqual(self.poll(3), {11})
                # A subsequent suspension or completion still ends activity.
                db.execute("UPDATE session_v2 SET time_suspended=? WHERE time_idle IS NULL",
                           (now-10_000,))
                db.commit()
                self.assertFalse(self.poll())
                db.execute("UPDATE session_v2 SET time_busy=? WHERE time_idle IS NULL",
                           (now-5000,))
                db.commit()
                self.assertEqual(self.poll(), {11})
                db.execute("UPDATE session_v2 SET time_idle=?", (now,))
                db.commit()
                self.assertFalse(self.poll())
            finally:
                db.close()

    @patch("quant_pads.app.os.readlink", return_value="/repo")
    def test_opencode_reply_after_startup_suspension(self, _):
        self.m.agents = {10: (1, "opencode")}
        start = int(time.time()*1000) - 30_000
        with tempfile.TemporaryDirectory() as tmp, patch.object(
                app, "OPENCODE_DB", tmp+"/db"):
            db = sqlite3.connect(app.OPENCODE_DB)
            self.addCleanup(db.close)
            db.executescript("""
                CREATE TABLE session_v2(id,directory,time_busy,time_idle,time_updated,time_suspended);
                CREATE TABLE session_message(session_id,seq,type,time_created);
            """)
            db.execute("INSERT INTO session_v2 VALUES (1,'/repo',?,?,?,?)",
                       (start, start-11136, start+254, start+1))
            db.execute("INSERT INTO session_message VALUES (2,1,'assistant',?)", (start+15,))
            db.commit()
            self.assertFalse(self.poll())
            db.execute("INSERT INTO session_message VALUES (1,72,'assistant',?)", (start+15,))
            db.commit()
            self.assertEqual(self.poll(3), {11})
            db.execute("UPDATE session_v2 SET time_suspended=?", (start+30,))
            db.commit()
            self.assertFalse(self.poll())
            db.execute("UPDATE session_v2 SET time_suspended=?", (start+1,))
            db.execute("INSERT INTO session_message VALUES (1,80,'idle',?)", (start+300,))
            db.commit()
            self.assertFalse(self.poll())
            db.execute("UPDATE session_v2 SET time_idle=?", (start+300,))
            db.execute("DELETE FROM session_message WHERE seq=80")
            db.commit()
            self.assertFalse(self.poll())

    @patch("quant_pads.app.os.readlink", return_value="/repo")
    def test_opencode_lifecycle(self, _):
        now = int(time.time()*1000)
        with tempfile.TemporaryDirectory() as tmp, patch.object(
                app, "OPENCODE_DB", tmp+"/db"):
            db = sqlite3.connect(app.OPENCODE_DB)
            self.addCleanup(db.close)
            db.execute("CREATE TABLE session_v2(directory,time_busy,time_idle,"
                       " time_updated,time_archived,time_suspended)")
            db.executemany("INSERT INTO session_v2 VALUES (?,?,?,?,?,?)", [
                ("/other", now, None, now, None, None),
                ("/repo", now, None, now, now, None),
                ("/repo", now, None, now, None, now),
                ("/repo", 1, None, 2, None, None),
                ("/repo", now-5, now, now, None, None)])
            db.commit()
            self.assertIs(self.a._opencode_live({10}), False)
            db.execute("INSERT INTO session_v2 VALUES ('/repo',?,NULL,?,NULL,NULL)",
                       (now, now))
            db.commit()
            self.assertIs(self.a._opencode_live({10}), True)
