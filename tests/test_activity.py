# Copyright (C) 2026 Krzysztof Suchcicki
# SPDX-License-Identifier: AGPL-3.0-or-later

from datetime import datetime
import json
from pathlib import Path
import sqlite3
import tempfile
import time
import unittest
from unittest.mock import Mock, mock_open, patch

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
        self.born = None

    def poll(self, *files, age=0):
        with patch.object(activity, "_rollouts", return_value=files), \
                patch.object(activity, "born", return_value=self.born):
            self.states = self.turns.poll({10}, time.time() + age)
        return {pid: busy for pid, (busy, _) in self.states.items()}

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
        # Without a file nothing was asked yet, unless it can't be seen.
        self.assertEqual(self.poll(), {10: False})
        self.assertFalse(self.turns._cursors)
        with patch.object(activity, "_rollouts", side_effect=PermissionError):
            self.assertEqual(self.turns.poll({10}, time.time()), {})

    @patch.object(activity, "TAIL_BYTES", 256)
    def test_large_tool_output_keeps_known_turn(self):
        self.a.write_text(event("task_started"))
        self.assertEqual(self.poll(self.a), {10: True})
        with self.a.open("a") as out:
            out.write(json.dumps({"result": "x"*500}) + "\n")
        self.assertEqual(self.poll(self.a), {10: True})

    def test_times_come_from_the_events(self):
        start = datetime.fromisoformat("2026-12-22T22:22:41.632Z").timestamp()
        self.a.write_text(event("task_started"))
        self.poll(self.a)
        self.assertEqual(self.states, {10: (True, start)})
        # A sub-agent that starts later doesn't restart the timer.
        self.b.write_text(event("task_started").replace("22:22:41", "22:50:00"))
        self.poll(self.a, self.b)
        self.assertEqual(self.states, {10: (True, start)})
        with self.a.open("a") as out:
            out.write(event("turn_aborted").replace("22:22:41", "22:30:00"))
        self.poll(self.a)
        self.assertEqual(self.states, {10: (False, start + 439)})

    def test_turn_of_a_killed_process_is_over(self):
        self.a.write_text(event("task_started"))
        start = datetime.fromisoformat("2026-12-22T22:22:41.632Z").timestamp()
        self.born = start - 60
        self.assertEqual(self.poll(self.a), {10: True})
        self.born = start + 60      # resumed, but nobody asked anything yet
        self.assertEqual(self.poll(self.a), {10: False})

    def test_unknown_and_truncated(self):
        self.a.write_text(event("item_completed"))
        self.assertEqual(self.poll(self.a), {})
        self.a.write_text(event("task_started") * 3)
        # Reopen after an unobserved rewrite.
        self.poll()
        self.assertEqual(self.poll(self.a), {10: True})
        self.a.write_text(event("turn_aborted"))
        self.assertEqual(self.poll(self.a), {10: False})


class ClaudeTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.file = Path(tmp.name, "10.json")
        self.enterContext(patch.object(activity, "CLAUDE_SESSIONS", tmp.name))
        self.enterContext(patch.object(activity, "_start_ticks", return_value="77"))
        self.turns = activity.ClaudeTurns()

    def poll(self, status="busy", prompted=100, updated=100, born="77"):
        self.file.write_text(json.dumps({
            "status": status, "promptedAt": prompted*1000,
            "statusUpdatedAt": updated*1000, "procStart": born}))
        return self.turns.poll({10}).get(10)

    def test_a_turn_counts_from_its_prompt(self):
        self.assertEqual(self.poll(), (True, 100))
        self.assertEqual(self.poll(updated=150), (True, 100))   # after a question
        self.assertEqual(self.poll(prompted=160), (True, 100))  # sent mid-turn
        self.assertEqual(self.poll("idle", updated=200), (False, 200))
        self.assertEqual(self.poll(prompted=300, updated=300), (True, 300))

    def test_waking_without_a_prompt(self):
        self.poll("idle", updated=200)
        self.assertEqual(self.poll(updated=900), (True, 900))

    def test_anything_unexpected_falls_back(self):
        self.assertIsNone(self.poll("waiting"))
        self.assertIsNone(self.poll(born="5"))          # the PID was reused
        self.assertIsNone(self.poll(status=None))
        for text in ("[]", "{}", '{"procStart": "77", "status": "busy"}'):
            self.file.write_text(text)
            self.assertEqual(self.turns.poll({10}), {}, text)
        self.file.unlink()
        self.assertEqual(self.turns.poll({10}), {})

    def test_half_written_file_keeps_the_state(self):
        self.poll()
        self.file.write_text('{"status": "id')
        self.assertEqual(self.turns.poll({10}), {10: (True, 100)})


class BornTest(unittest.TestCase):
    def test_a_name_with_spaces_and_brackets(self):
        line = "10 (a) b c) S " + " ".join(str(n) for n in range(4, 53))
        with patch("builtins.open", mock_open(read_data=line)):
            self.assertEqual(activity._start_ticks(10), "22")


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
        a._claude = Mock()
        a._claude.poll.return_value = {}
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
            self.a._codex.poll.return_value = {10: (busy, None)}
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
        self.a._codex.poll.return_value = {20: (True, None)}
        with patch.object(app.clock, "now", return_value=181):
            self.poll()
        self.assertEqual(self.a.ws_work[12].elapsed(181), 0)

    def test_claude_reports_its_own_time(self):
        wall = time.time()
        shown = app.clock.now()
        self.a._claude.poll.return_value = {10: (True, wall - 4774)}
        self.assertEqual(self.poll(), {11})     # at once, also after a restart
        self.assertAlmostEqual(self.a.ws_work[11].elapsed(shown), 4774, delta=2)
        self.m.agent_cpu[10] = 90               # noise can't keep it busy
        self.a._claude.poll.return_value = {10: (False, wall - 74)}
        self.assertFalse(self.poll())
        self.assertIn(11, self.a._relief_until)
        self.assertAlmostEqual(self.a.ws_work[11].elapsed(shown), 4700, delta=2)

    def test_claude_waiting_for_an_answer_is_idle(self):
        self.a._claude.poll.return_value = {10: (True, time.time() - 600)}
        self.m.pty_rate = {1: 1400}
        self.assertEqual(self.poll(3), {11})
        self.m.pty_rate = {1: 0}
        self.assertEqual(self.poll(18), {11})   # 9 s: could be a pause
        self.assertFalse(self.poll(4))
        self.m.pty_rate, self.m.pty_w_rate = {1: 900}, {1: 20}
        self.assertFalse(self.poll(3))          # typing the answer
        self.m.pty_w_rate = {}
        self.assertEqual(self.poll(), {11})
        span = self.a.ws_work[11]
        self.assertAlmostEqual(span.elapsed(app.clock.now()), 600, delta=2)

    def test_codex_startup_and_approval_are_idle(self):
        self.m.agents = {10: (1, "codex")}
        self.a._codex.poll.return_value = {10: (False, None)}
        self.m.pty_rate, self.m.agent_cpu = {1: 5000}, {10: 90}
        self.assertFalse(self.poll(5))
        self.a._codex.poll.return_value = {10: (True, time.time())}
        self.assertEqual(self.poll(30), {11})
        self.m.pty_rate = {1: 0}                # asks for permission
        self.assertFalse(self.poll(22))
        self.m.pty_rate = {1: 4300}
        self.assertEqual(self.poll(), {11})

    def test_helpers_of_an_agent_are_not_agents(self):
        # A fork of an idle Claude shares its spinning terminal.
        self.m.agents = {10: (1, "claude"), 11: (1, "claude"), 12: (2, "claude")}
        self.a._claude.poll.return_value = {10: (False, time.time())}
        self.m.pty_rate, self.m.agent_cpu = {1: 5000}, {11: 90}
        self.assertFalse(self.poll(4))
        self.assertEqual(self.a._identities[11], {(10, "claude"), (12, "claude")})

    @patch("quant_pads.app.os.readlink", return_value="/repo")
    def test_opencode_times_and_killed_process(self, _):
        now = time.time()
        with tempfile.TemporaryDirectory() as tmp, patch.object(
                app, "OPENCODE_DB", tmp+"/db"), patch.object(
                activity, "born", return_value=now - 500) as born:
            self.m.named = {"opencode": {10}}
            db = sqlite3.connect(app.OPENCODE_DB)
            self.addCleanup(db.close)
            db.execute("CREATE TABLE session_v2(directory,time_busy,time_idle,time_updated)")
            db.execute("INSERT INTO session_v2 VALUES ('/repo',?,NULL,?)",
                       ((now-300)*1000, (now-290)*1000))
            db.commit()
            busy, since = self.a._opencode_live({10})
            self.assertTrue(busy)
            self.assertAlmostEqual(since, now - 300, places=2)
            born.return_value = now - 100       # left behind by a killed one
            self.assertFalse(self.a._opencode_live({10})[0])
            db.execute("UPDATE session_v2 SET time_idle=?", ((now-50)*1000,))
            db.commit()
            busy, since = self.a._opencode_live({10})
            self.assertFalse(busy)
            self.assertAlmostEqual(since, now - 50, places=2)

    def test_devin_turns(self):
        now = int(time.time())
        with tempfile.TemporaryDirectory() as tmp, patch.object(app, "DEVIN_DIR", tmp):
            Path(tmp, "session_locks").mkdir()
            Path(tmp, "session_locks", "s.lock").write_text("10")
            db = sqlite3.connect(tmp + "/sessions.db")
            self.addCleanup(db.close)
            db.executescript("""
                CREATE TABLE sessions(id,last_activity_at);
                CREATE TABLE prompt_history(session_id,timestamp,is_shell);
                CREATE TABLE message_nodes(row_id INTEGER PRIMARY KEY,session_id,
                                           chat_message,created_at);
                CREATE TABLE live_row_times(session_id,row_key,started_at);
                CREATE TABLE tool_call_state(session_id,tool_call_id,tool_call_update_json);
            """)
            def say(role, at, **more):
                db.execute("INSERT INTO message_nodes VALUES (NULL,'s',?,?)",
                           (json.dumps({"role": role, **more}), at))
                db.commit()
            db.execute("INSERT INTO sessions VALUES ('s',?)", (now,))
            db.execute("INSERT INTO prompt_history VALUES ('s',?,0)", (now-300,))
            say("user", now-300)
            self.assertEqual(self.a._devin_live({10}), (2, now-300))
            say("assistant", now-200, tool_calls=[{"id": "t"}])
            db.execute("INSERT INTO live_row_times VALUES ('s','tool:t',datetime('now'))")
            db.commit()
            self.assertEqual(self.a._devin_live({10}), (2, now-300))
            # The final reply ends the turn, although the tool never reported
            # back and last_activity_at is fresh.
            say("assistant", now-100, tool_calls=[])
            self.assertEqual(self.a._devin_live({10}), (None, now-100))
            self.m.agents = {10: (1, "devin")}
            self.m.pty_rate = {1: 5000}
            self.assertFalse(self.poll(3))
            # A newer prompt counts even before its message is stored.
            db.execute("INSERT INTO prompt_history VALUES ('s',?,0)", (now-1,))
            db.commit()
            self.assertEqual(self.a._devin_live({10}), (2, now-1))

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
        self.a._codex.poll.return_value = {10: (True, None)}
        self.assertEqual(self.poll(), {11})
        self.m.pty_rate[1] = 5000
        self.m.agent_cpu[10] = 90
        self.a._codex.poll.return_value = {10: (False, None)}
        self.assertFalse(self.poll())
        self.assertFalse(self.poll(3))

    def test_log_scope_and_mixed_agents(self):
        self.a.state.ws_pids = {11: {1, 2}, 12: {3}}
        self.m.agents.update({20: (2, "opencode"), 30: (3, "claude")})
        self.a._opencode_live = Mock(return_value=(False, None))
        with tempfile.TemporaryDirectory() as tmp:
            Path(tmp, "10").touch()
            self.a.cfg["agent_log_dirs"]["claude"] = [tmp+"/*", tmp+"/{pid}"]
            self.assertEqual(self.poll(3), {11})
        self.assertEqual(self.a.ws_agents[11], {"opencode", "claude"})

    def test_opencode_run_works_until_it_exits(self):
        # Sandboxed next to an idle Claude: no database, no terminal output.
        self.m.agents = {10: (1, "claude"), 20: (1, "opencode"), 30: (1, "opencode")}
        self.a._claude.poll.return_value = {10: (False, None)}
        self.a._opencode_live = Mock(return_value=None)
        began = time.time() - 3000
        with patch.object(activity, "one_shot", side_effect=lambda pid: pid == 20), \
                patch.object(activity, "born", return_value=began):
            self.assertEqual(self.poll(), {11})
            self.assertEqual(self.a.ws_agents[11], {"claude", "opencode"})
            self.assertAlmostEqual(self.a.ws_work[11].elapsed(app.clock.now()), 3000, delta=5)
            # The idle Claude next to it gets no share of that time.
            self.assertEqual(self.a.ws_spans, {11: {"opencode": self.a.ws_work[11]}})
            del self.m.agents[20], self.m.agents[30]
            self.assertFalse(self.poll())

    def test_only_opencode_run_is_one_shot(self):
        for args, expected in (
                ("/usr/lib/opencode/opencode run --auto Fix it", True),
                ("opencode run", True), ("opencode", False), ("opencode serve --stdio", False),
                ("opencode /home/me/run", False), ("opencode --prompt run", False),
                ("bash run", False), ("", False)):
            raw = args.replace(" ", "\0").encode() + b"\0"
            with patch("builtins.open", mock_open(read_data=raw)):
                self.assertIs(activity.one_shot(10), expected, args)
        with patch("builtins.open", side_effect=ProcessLookupError):
            self.assertFalse(activity.one_shot(10))

    def test_a_browser_helper_is_not_a_session(self):
        # Chrome starts `claude --chrome-native-host`, and one Chrome process
        # owns the windows on every workspace.
        self.a.state = hypr.State(ws_pids={11: {1, 2}, 12: {1}, 13: {1}}, clients=[
            hypr.Client("a", 1, 11, "chrome-127.0.0.1__-default", "QuantSieve"),
            hypr.Client("b", 2, 11, "foot", "foot"),
            hypr.Client("c", 1, 12, "google-chrome", "Google Keep - Google Chrome"),
            hypr.Client("d", 1, 13, "chrome-claude.ai__-default", "")])
        self.m.agent_cpu[10] = 90
        self.assertFalse(self.poll(5))
        self.assertEqual(self.a.ws_agents, {13: {"claude"}})    # the site itself
        self.assertEqual(self.a._identities, {13: {(1, "claude")}})
        # A real one in the terminal next to it still counts.
        self.m.agents[20] = (2, "claude")
        self.poll()
        self.assertEqual(self.a._identities[11], {(20, "claude")})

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
            self.assertIs(self.a._opencode_live({10})[0], True)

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
    def test_opencode_works_while_the_model_thinks(self, _):
        # Recorded from a live session: nothing but the prompt for 18 s.
        start = int(time.time()*1000) - 5000
        with tempfile.TemporaryDirectory() as tmp, patch.object(
                app, "OPENCODE_DB", tmp+"/db"):
            db = sqlite3.connect(app.OPENCODE_DB)
            self.addCleanup(db.close)
            db.executescript("""
                CREATE TABLE session_v2(id,directory,time_busy,time_idle,time_updated,time_suspended);
                CREATE TABLE session_message(session_id,seq,type,time_created);
            """)
            db.execute("INSERT INTO session_v2 VALUES (1,'/repo',?,?,?,?)",
                       (start, start-18841, start-2, start))
            db.execute("INSERT INTO session_message VALUES (1,1,'idle',?)", (start-18841,))
            db.commit()
            self.assertFalse(self.a._opencode_live({10})[0])
            db.execute("INSERT INTO session_message VALUES (1,2,'user',?)", (start-2,))
            db.commit()
            self.assertEqual(self.a._opencode_live({10}), (True, start/1000))
            db.execute("INSERT INTO session_message VALUES (1,3,'idle',?)", (start+4000,))
            db.commit()
            self.assertFalse(self.a._opencode_live({10})[0])

    @patch("quant_pads.app.os.readlink", return_value="/repo")
    def test_opencode_question_waits_for_the_user(self, _):
        start = int(time.time()*1000) - 170_000
        with tempfile.TemporaryDirectory() as tmp, patch.object(
                app, "OPENCODE_DB", tmp+"/db"):
            db = sqlite3.connect(app.OPENCODE_DB)
            self.addCleanup(db.close)
            db.executescript("""
                CREATE TABLE session_v2(id,directory,time_busy,time_idle,time_updated,time_suspended);
                CREATE TABLE session_message(id,session_id,seq,type,time_created);
                CREATE TABLE session_part(session_id,message_id,type,time_created,data);
            """)
            def tool(name, status, at):
                db.execute("INSERT INTO session_part VALUES (1,'m','tool',?,?)", (
                    at, json.dumps({"name": name, "state": {"status": status}})))
                db.commit()
            db.execute("INSERT INTO session_v2 VALUES (1,'/repo',?,NULL,?,?)",
                       (start, start+60_000, start))
            db.execute("INSERT INTO session_message VALUES ('m',1,1,'assistant',?)", (start+9,))
            tool("read", "completed", start+20_000)
            self.assertEqual(self.a._opencode_live({10}), (True, start/1000))
            tool("question", "running", start+100_000)
            self.assertEqual(self.a._opencode_live({10}), (False, start/1000 + 100))
            tool("shell", "running", start+100_000)     # still busy beside it
            self.assertTrue(self.a._opencode_live({10})[0])
            db.execute("UPDATE session_part SET data=replace(data,'running','completed')")
            db.commit()                                 # answered
            self.assertEqual(self.a._opencode_live({10}), (True, start/1000))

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
            self.assertIs(self.a._opencode_live({10})[0], False)
            db.execute("INSERT INTO session_v2 VALUES ('/repo',?,NULL,?,NULL,NULL)",
                       (now, now))
            db.commit()
            self.assertIs(self.a._opencode_live({10})[0], True)
