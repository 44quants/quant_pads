# Copyright (C) 2026 Krzysztof Suchcicki
# SPDX-License-Identifier: AGPL-3.0-or-later

"""CpuMeter io tracking tests — /proc readers are monkeypatched, no
real process table needed."""

import unittest
from unittest.mock import patch

from quant_pads import usage


def _times(elapsed):
    t = type("T", (), {})()
    t.elapsed = elapsed
    return t


class MeterTest(unittest.TestCase):
    def setUp(self):
        self.meter = usage.CpuMeter()
        self.elapsed = 0.0
        # window root 1000 (foot) with agent child 1001; window root
        # 2000 (firefox) with plain child 2001
        self.stats = {
            1000: (1, 0, "foot"),
            1001: (1000, 0, "devin"),
            2000: (1, 0, "firefox"),
            2001: (2000, 0, "bash"),
        }
        self.io = {p: (0, 0) for p in (1000, 1001, 2000, 2001)}

    def tick(self, dt=1.0, **kw):
        self.elapsed += dt
        with patch.object(usage, "_read_stats",
                          return_value=self.stats), \
             patch.object(usage, "_read_io",
                          side_effect=lambda p: self.io.get(p, (-1, -1))), \
             patch("quant_pads.usage.os.times",
                  return_value=_times(self.elapsed)):
            return self.meter.tick({1000, 2000}, **kw)

    def test_term_io_lands_in_pty_rate_not_io_rate(self):
        self.tick(io_comms={"devin"}, term_pids={1000})
        # foot read 500B (the pty stream), devin child read 900B
        self.io[1000] = (500, 0)
        self.io[1001] = (900, 0)
        self.tick(io_comms={"devin"}, term_pids={1000})
        # terminal's own io lands only in pty_rate, keyed by its pid
        self.assertAlmostEqual(self.meter.pty_rate[1000], 500.0)
        # agent io is summed per root in io_rate — no pty bleed
        self.assertAlmostEqual(self.meter.io_rate[1000], 900.0)
        self.assertNotIn(2000, self.meter.pty_rate)
        self.assertNotIn(2000, self.meter.io_rate)

    def test_typing_writes_tracked_separately(self):
        self.tick(term_pids={1000})
        self.io[1000] = (500, 40)      # repaints + keystroke writes
        self.tick(term_pids={1000})
        self.assertAlmostEqual(self.meter.pty_rate[1000], 500.0)
        self.assertAlmostEqual(self.meter.pty_w_rate[1000], 40.0)

    def test_first_tick_rates_are_empty(self):
        self.tick(io_comms={"devin"}, term_pids={1000})
        self.assertEqual(self.meter.pty_rate, {})
        self.assertEqual(self.meter.io_rate, {})

    def test_untracked_pids_ignored(self):
        self.tick()
        self.io[2000] = (5000, 0)
        self.io[2001] = (5000, 0)
        self.tick()
        self.assertEqual(self.meter.pty_rate, {})
        self.assertEqual(self.meter.io_rate, {})

    def test_agent_tool_cpu_survives_sibling_exit(self):
        self.stats.update({1002: (1001, 9999, "old-tool"),
                           1003: (1001, 0, "compiler"),
                           1004: (1000, 0, "editor")})
        self.tick(io_comms={"devin"})
        del self.stats[1002]
        self.stats[1003] = (1001, usage.CLK_TCK, "compiler")
        self.stats[1004] = (1000, usage.CLK_TCK, "editor")
        self.stats[1005] = (1001, 9999, "new-tool")
        self.assertEqual(self.tick(io_comms={"devin"})[1000], 200)
        self.assertEqual(self.meter.agents, {1001: (1000, "devin")})
        self.assertEqual(self.meter.agent_cpu, {1001: 100})

    def test_cpu_rate_still_works(self):
        self.tick()
        self.stats[1001] = (1000, usage.CLK_TCK // 2, "devin")
        # half a second of jiffies over 1s = 50% cpu on the foot window
        self.assertAlmostEqual(self.tick()[1000], 50.0)


if __name__ == "__main__":
    unittest.main()
