# Copyright (C) 2026 Krzysztof Suchcicki
# SPDX-License-Identifier: AGPL-3.0-or-later

"""MPRIS control target: the real audio source wins, and sticks.

Screens, spectrum pads and transport all consult pick_player() — so
it must pick the player actually feeding the sink (a muted tab can
claim Playing while its corked stream betrays it), prefer the lastly
activated source, and hold the last target while everything pauses.
"""

import contextlib
import json
import os
import socket
import threading
import unittest
from unittest import mock

from quant_pads import mpris

MPRIS = "org.mpris.MediaPlayer2."


class _FakeMpv(threading.Thread):
    """A unix socket answering mpv's JSON IPC — get_property replies
    by request_id, other commands are recorded and acked."""
    def __init__(self, path, pid, props):
        super().__init__(daemon=True)
        self.pid, self.props, self.commands = pid, props, []
        self._srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self._srv.settimeout(0.2)
        self._srv.bind(path)
        self._srv.listen()
        self._stop = threading.Event()

    def run(self):
        while not self._stop.is_set():
            try:
                conn, _ = self._srv.accept()
            except (TimeoutError, OSError):
                continue
            with conn:
                for line in conn.makefile("rb"):
                    try:
                        r = json.loads(line)
                    except ValueError:
                        continue
                    cmd = r.get("command") or []
                    rep = {"request_id": r.get("request_id", 0),
                           "error": "success"}
                    if cmd[:1] == ["get_property"]:
                        rep["data"] = self.pid if cmd[1] == "pid" \
                            else self.props.get(cmd[1])
                    else:
                        self.commands.append(cmd)
                    conn.sendall(json.dumps(rep).encode() + b"\n")
            self._stop.wait(0)

    def stop(self):
        self._stop.set()
        self._srv.close()


@contextlib.contextmanager
def fake_mpv(props):
    """Patch mpris._MPV_SOCK onto a live fake mpv IPC socket whose
    pid property is our own pid."""
    path = f"/tmp/mpvsocket-test-{os.getpid()}"
    srv = _FakeMpv(path, os.getpid(), props)
    srv.start()
    with mock.patch.object(mpris, "_MPV_SOCK", path):
        try:
            yield srv
        finally:
            srv.stop()
            with contextlib.suppress(OSError):
                os.unlink(path)


class MpvReplyTest(unittest.TestCase):
    @mock.patch.object(mpris, "_mpv_query", return_value={})
    def test_missing_pid_never_matches_failed_probe(self, query):
        for pid in (None, 0, -1):
            self.assertIsNone(mpris._mpv_sock(pid))
        query.assert_not_called()

    @mock.patch.object(mpris.socket, "socket")
    def test_event_does_not_count_as_property_reply(self, connect):
        sock = connect.return_value
        sock.__enter__.return_value = sock
        sock.recv.side_effect = [
            b'{"event":"pause"}\n{"request_id":1,"error":"success","data":true}\n',
            b'{"request_id":0,"error":"succ', b'ess","data":12}\n']
        self.assertEqual(mpris._mpv_query("fake", "time-pos", "pause"),
                         {"time-pos": 12, "pause": True})

    @mock.patch.object(mpris, "_mpv_sock", return_value="fake")
    @mock.patch.object(mpris, "_stream_pid", return_value=123)
    @mock.patch.object(mpris.socket, "socket")
    def test_command_ack_can_span_reads(self, connect, pid, path):
        sock = connect.return_value
        sock.__enter__.return_value = sock
        sock.recv.side_effect = [
            b'{"event":"pause"}\n', b'{"request_id":0,', b'"error":"success"}\n']
        self.assertTrue(mpris.stream_command("stream:mpv", ["cycle", "pause"]))
        sock.sendall.assert_called_once()

    @mock.patch.object(mpris.socket, "socket")
    def test_timeout_closes_socket(self, connect):
        sock = connect.return_value
        sock.__enter__.return_value = sock
        sock.recv.side_effect = TimeoutError()
        self.assertEqual(mpris._mpv_query("fake", "pid"), {})
        sock.__exit__.assert_called_once()


class DrumStreamTest(unittest.TestCase):
    def test_only_our_pw_cat_stream_is_excluded(self):
        rows = [{"properties": {"application.name": "pw-cat", "node.name": name}}
                for name in ("quant-pads.drums", "pw-cat")]
        with mock.patch.object(mpris, "_stream_at", 0), \
                mock.patch.object(mpris, "_stream_cache", ()), \
                mock.patch.object(mpris.subprocess, "run", side_effect=[
                    mock.Mock(stdout="[]"), mock.Mock(stdout=json.dumps(rows))]):
            inputs = mpris._sink_inputs()
            self.assertEqual(len(inputs), 1)
            self.assertEqual(inputs[0][0], {"pwcat"})


class PickPlayerTest(unittest.TestCase):
    def setUp(self):
        mpris._last_player = None
        mpris._prev_active = set()
        mpris._stream_at = 0.0
        mpris._stream_cache = ()
        mpris._stream_clock = {}
        mpris._stream_len = {}
        self._players = mock.patch.object(mpris, "players").start()
        self._real_status = mpris.status
        self._status = mock.patch.object(mpris, "status").start()
        self._inputs = mock.patch.object(mpris, "_sink_inputs").start()
        self._inputs.return_value = ()
        self.addCleanup(mock.patch.stopall)

    def _setup(self, names, playing=(), streams=()):
        """names: bus-name tails; playing: heads reporting Playing;
        streams: (app tokens, live, app, media_name[, pid]) sink-inputs
        — live = uncorked. A stream matching no player head becomes a
        'stream:<app>' source."""
        self._players.side_effect = lambda: [MPRIS + n for n in names]
        # 'stream:' names keep the real status() — it reads corked
        # flags from the (mocked) sink-inputs, not the MPRIS bus
        self._status.side_effect = lambda n: (
            self._real_status(n) if n.startswith("stream:") else
            "Playing"
            if n.removeprefix(MPRIS).split(".", 1)[0] in playing
            else "Paused")
        self._inputs.return_value = tuple(
            (set(s[0]), not s[1], s[2], s[3],
             s[4] if len(s) > 4 else None) for s in streams)

    def test_playing_wins_and_sticks(self):
        self._setup(["mpv", "vlc"], playing=("vlc",))
        self.assertEqual(mpris.pick_player(), MPRIS + "vlc")
        self._setup(["mpv", "vlc"])            # everything paused
        self.assertEqual(mpris.pick_player(), MPRIS + "vlc")

    def test_live_stream_beats_muted_playing_claim(self):
        # chrome tab muted: claims Playing but its stream is corked;
        # mpv is the actual audio source
        self._setup(["chromium.instance1", "mpv"],
                    playing=("chromium", "mpv"),
                    streams=[({"mpv"}, True, "mpv", "song - mpv"),
                             ({"googlechrome"}, False, "chrome", "")])
        self.assertEqual(mpris.pick_player(), MPRIS + "mpv")
        # stays mpv on subsequent picks too
        self.assertEqual(mpris.pick_player(), MPRIS + "mpv")

    def test_newly_active_wins_over_current_target(self):
        self._setup(["chromium.instance1", "mpv"],
                    playing=("mpv",), streams=[({"mpv"}, True, "mpv", "")])
        self.assertEqual(mpris.pick_player(), MPRIS + "mpv")
        # chrome starts streaming too -> it's the lastly launched
        self._setup(["chromium.instance1", "mpv"],
                    playing=("chromium", "mpv"),
                    streams=[({"mpv"}, True, "mpv", ""),
                             ({"googlechrome"}, True, "chrome", "")])
        self.assertEqual(mpris.pick_player(),
                         MPRIS + "chromium.instance1")
        # ...and holds while still active
        self.assertEqual(mpris.pick_player(),
                         MPRIS + "chromium.instance1")

    def test_audible_zombie_player_no_stream(self):
        # THE BUG: window closed mid-playback — chromium's background
        # process keeps the bus name registered with PlaybackStatus
        # frozen at Playing, but the stream died with the tab. The
        # PLAY LED breathed forever with nothing audible.
        self._setup(["chromium.instance1"], playing=("chromium",),
                    streams=[])
        self.assertEqual(mpris.pick_player(), MPRIS + "chromium.instance1")
        self.assertFalse(mpris.audible(MPRIS + "chromium.instance1"))
        self.assertFalse(mpris.playing())

    def test_audible_muted_tab_corked(self):
        # a muted/backgrounded tab claims Playing while its
        # sink-input sits corked — claims lie, streams don't
        self._setup(["chromium.instance1"], playing=("chromium",),
                    streams=[({"googlechrome"}, False, "chrome", "")])
        self.assertFalse(mpris.audible(MPRIS + "chromium.instance1"))
        self.assertFalse(mpris.playing())

    def test_audible_real_playback(self):
        self._setup(["chromium.instance1"], playing=("chromium",),
                    streams=[({"googlechrome"}, True, "chrome", "")])
        self.assertTrue(mpris.audible(MPRIS + "chromium.instance1"))
        self.assertTrue(mpris.playing())
        # one corked tab + one live tab: still audible
        self._setup(["chromium.instance1"], playing=("chromium",),
                    streams=[({"googlechrome"}, False, "chrome", ""),
                             ({"googlechrome"}, True, "chrome", "")])
        self.assertTrue(mpris.audible(MPRIS + "chromium.instance1"))

    def test_audible_paused_is_never_audible(self):
        self._setup(["chromium.instance1"], playing=(),
                    streams=[({"googlechrome"}, True, "chrome", "")])
        self.assertFalse(mpris.audible(MPRIS + "chromium.instance1"))

    def test_audible_bare_streamer_follows_cork(self):
        self._setup([], streams=[({"mpv"}, True, "mpv", "f - mpv")])
        self.assertTrue(mpris.audible("stream:mpv"))
        self.assertTrue(mpris.playing())
        self._setup([], streams=[({"mpv"}, False, "mpv", "f - mpv")])
        self.assertFalse(mpris.audible("stream:mpv"))
        self.assertFalse(mpris.playing())

    def test_bare_streamer_is_a_source(self):
        # mpv streams audio but has no MPRIS bus name at all — the
        # sink-input alone makes it the control target
        self._setup(["chromium.instance1"], playing=(),
                    streams=[({"mpv"}, True, "mpv",
                              "Chappie.2015.mp4 - mpv")])
        self.assertEqual(mpris.pick_player(), "stream:mpv")
        self.assertEqual(mpris.status("stream:mpv"), "Playing")
        self.assertEqual(mpris.stream_title("stream:mpv"),
                         "Chappie.2015.mp4 - mpv")

    def test_bare_streamer_sticks_and_reports_metadata(self):
        self._setup([], streams=[({"mpv"}, True, "mpv", "f - mpv")])
        self.assertEqual(mpris.pick_player(), "stream:mpv")
        self.assertEqual(mpris.metadata()["title"], "f")
        self.assertEqual(mpris.metadata()["player"], "mpv")
        self.assertEqual(mpris.position(), 0.0)
        # paused -> stream corks -> still the sticky target
        self._setup([], streams=[({"mpv"}, False, "mpv", "f - mpv")])
        self.assertEqual(mpris.pick_player(), "stream:mpv")
        self.assertEqual(mpris.status("stream:mpv"), "Paused")

    @mock.patch.object(mpris, "_stream_length", return_value=0)
    def test_paused_stream_cannot_supply_active_song(self, length):
        self._setup([], streams=[({"mpv"}, False, "mpv", "Old - mpv", 1),
                                 ({"mpv"}, True, "mpv", "New - mpv", 2),
                                 ({"mpv"}, False, "mpv", "Other - mpv", 3)])
        self.assertEqual(mpris.metadata("stream:mpv")["title"], "New")
        self.assertEqual(mpris.stream_title("stream:mpv"), "New - mpv")
        self.assertEqual(mpris._stream_pid("stream:mpv"), 2)
        length.assert_called_once_with("stream:mpv", "New - mpv", 2)

    def test_stream_position_counts_while_live(self):
        # a sink-input knows no playhead — the estimate counts
        # elapsed time while the stream is uncorked
        self._setup([], streams=[({"mpv"}, True, "mpv", "f - mpv")])
        self.assertEqual(mpris._stream_position("stream:mpv", 10.0), 0.0)
        self.assertEqual(mpris._stream_position("stream:mpv", 15.0), 5.0)
        # corked -> frozen; uncorked -> resumes where it stopped
        self._setup([], streams=[({"mpv"}, False, "mpv", "f - mpv")])
        self.assertEqual(mpris._stream_position("stream:mpv", 20.0), 5.0)
        self._setup([], streams=[({"mpv"}, True, "mpv", "f - mpv")])
        self.assertEqual(mpris._stream_position("stream:mpv", 25.0), 5.0)
        self.assertEqual(mpris._stream_position("stream:mpv", 30.0), 10.0)
        # a new media name restarts the counter
        self._setup([], streams=[({"mpv"}, True, "mpv", "g - mpv")])
        self.assertEqual(mpris._stream_position("stream:mpv", 35.0), 0.0)

    def test_adjust_stream_nudges_the_estimate(self):
        self._setup([], streams=[({"mpv"}, True, "mpv", "f - mpv")])
        mpris.pick_player()
        mpris._stream_position("stream:mpv", 10.0)
        mpris.adjust_stream(5.0)
        self.assertEqual(mpris._stream_position("stream:mpv", 10.0), 5.0)
        mpris.adjust_stream(-99.0)         # clamps at 0
        self.assertEqual(mpris._stream_position("stream:mpv", 10.0), 0.0)

    def test_stream_length_probed_once_per_media(self):
        # duration comes from ffprobe on the streamer's argv file —
        # cached until media.name changes (mpv moved to another file)
        self._setup([], streams=[({"mpv"}, True, "mpv", "f - mpv", 4242)])
        with mock.patch.object(mpris, "_MPV_SOCK", "/nonexistent"), \
             mock.patch.object(mpris, "_stream_path",
                               return_value="/m/f.mp4") as sp, \
             mock.patch.object(mpris, "_ffprobe",
                               return_value=123.0) as fp:
            self.assertEqual(mpris.metadata()["length"], 123.0)
            self.assertEqual(mpris.metadata()["length"], 123.0)
        sp.assert_called_once_with(4242)
        fp.assert_called_once_with("/m/f.mp4")
        self._setup([], streams=[({"mpv"}, True, "mpv", "g - mpv", 4242)])
        with mock.patch.object(mpris, "_MPV_SOCK", "/nonexistent"), \
             mock.patch.object(mpris, "_stream_path",
                               return_value="/m/g.mp4"), \
             mock.patch.object(mpris, "_ffprobe", return_value=7.0):
            self.assertEqual(mpris.metadata()["length"], 7.0)

    def test_stream_state_via_ipc(self):
        # mpv with --input-ipc-server gives REAL position/duration —
        # the estimate and ffprobe are only fallbacks
        props = {"time-pos": 42.5, "duration": 600.0, "pause": False}
        with fake_mpv(props) as srv:
            self._setup([], streams=[({"mpv"}, True, "mpv",
                                      "f - mpv", os.getpid())])
            self.assertEqual(mpris.pick_player(), "stream:mpv")
            self.assertEqual(mpris.position(), 42.5)
            self.assertEqual(mpris.metadata()["length"], 600.0)
            # commands go over IPC too
            self.assertTrue(mpris.stream_command(
                "stream:mpv", ["cycle", "pause"]))
            self.assertIn(["cycle", "pause"], srv.commands)

    def test_virtual_nodes_are_not_sources(self):
        # our own qp_eq relay must never become a 'stream:' source —
        # _sink_inputs already filters node.virtual, so it simply
        # isn't in the list; belt & suspenders: an unclaimed input
        # with no app token is ignored
        self._setup([], streams=[({"effectoutputqp_eq"}, True, "", "")])
        self.assertIsNone(mpris.pick_player())

    def test_last_gone_falls_back_to_first(self):
        self._setup(["mpv", "vlc"], playing=("vlc",))
        mpris.pick_player()
        self._setup(["mpv"])                   # vlc quit
        self.assertEqual(mpris.pick_player(), MPRIS + "mpv")

    def test_no_players(self):
        self._setup([])
        self.assertIsNone(mpris.pick_player())

    def test_command_makes_target(self):
        self._setup(["mpv", "vlc"])
        with mock.patch.object(mpris, "_call") as call:
            mpris._player_call("Next")
        call.assert_called_once_with(MPRIS + "mpv", "Next")
        self.assertEqual(mpris._last_player, MPRIS + "mpv")

    def test_all_corked_paused_sticks_to_last(self):
        self._setup(["mpv", "vlc"], playing=("mpv",),
                    streams=[({"mpv"}, True, "mpv", "")])
        mpris.pick_player()
        # mpv pauses -> stream corked; target stays mpv
        self._setup(["mpv", "vlc"], streams=[({"mpv"}, False, "mpv", "")])
        self.assertEqual(mpris.pick_player(), MPRIS + "mpv")


if __name__ == "__main__":
    unittest.main()
