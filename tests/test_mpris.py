# Copyright (C) 2025 Krzysztof Suchcicki
# SPDX-License-Identifier: GPL-3.0-or-later

"""MPRIS control target: the real audio source wins, and sticks.

Screens, spectrum pads and transport all consult pick_player() — so
it must pick the player actually feeding the sink (a muted tab can
claim Playing while its corked stream betrays it), prefer the lastly
activated source, and hold the last target while everything pauses.
"""

import unittest
from unittest import mock

from quant_pads import mpris

MPRIS = "org.mpris.MediaPlayer2."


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
        with mock.patch.object(mpris, "_stream_path",
                               return_value="/m/f.mp4") as sp, \
             mock.patch.object(mpris, "_ffprobe",
                               return_value=123.0) as fp:
            self.assertEqual(mpris.metadata()["length"], 123.0)
            self.assertEqual(mpris.metadata()["length"], 123.0)
        sp.assert_called_once_with(4242)
        fp.assert_called_once_with("/m/f.mp4")
        self._setup([], streams=[({"mpv"}, True, "mpv", "g - mpv", 4242)])
        with mock.patch.object(mpris, "_stream_path",
                               return_value="/m/g.mp4"), \
             mock.patch.object(mpris, "_ffprobe", return_value=7.0):
            self.assertEqual(mpris.metadata()["length"], 7.0)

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
