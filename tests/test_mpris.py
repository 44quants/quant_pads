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
        self._players = mock.patch.object(mpris, "players").start()
        self._status = mock.patch.object(mpris, "status").start()
        self._inputs = mock.patch.object(mpris, "_sink_inputs").start()
        self._inputs.return_value = ()
        self.addCleanup(mock.patch.stopall)

    def _setup(self, names, playing=(), streams=()):
        """names: bus-name tails; playing: heads reporting Playing;
        streams: (app tokens, live) sink-inputs — live = uncorked."""
        self._players.side_effect = lambda: [MPRIS + n for n in names]
        self._status.side_effect = lambda n: (
            "Playing"
            if n.removeprefix(MPRIS).split(".", 1)[0] in playing
            else "Paused")
        self._inputs.return_value = tuple(
            (set(t), not live) for t, live in streams)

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
                    streams=[({"mpv"}, True), ({"googlechrome"}, False)])
        self.assertEqual(mpris.pick_player(), MPRIS + "mpv")
        # stays mpv on subsequent picks too
        self.assertEqual(mpris.pick_player(), MPRIS + "mpv")

    def test_newly_active_wins_over_current_target(self):
        self._setup(["chromium.instance1", "mpv"],
                    playing=("mpv",), streams=[({"mpv"}, True)])
        self.assertEqual(mpris.pick_player(), MPRIS + "mpv")
        # chrome starts streaming too -> it's the lastly launched
        self._setup(["chromium.instance1", "mpv"],
                    playing=("chromium", "mpv"),
                    streams=[({"mpv"}, True), ({"googlechrome"}, True)])
        self.assertEqual(mpris.pick_player(),
                         MPRIS + "chromium.instance1")
        # ...and holds while still active
        self.assertEqual(mpris.pick_player(),
                         MPRIS + "chromium.instance1")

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
                    streams=[({"mpv"}, True)])
        mpris.pick_player()
        # mpv pauses -> stream corked; target stays mpv
        self._setup(["mpv", "vlc"], streams=[({"mpv"}, False)])
        self.assertEqual(mpris.pick_player(), MPRIS + "mpv")


if __name__ == "__main__":
    unittest.main()
