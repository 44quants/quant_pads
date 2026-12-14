"""Per-window CPU accounting.

Each Hyprland client gives us a surface pid; the work happens in its process
tree (a terminal window's pid is the shell — an agent running inside it is a
descendant). Read /proc once per tick, attribute every process's jiffies to
its surface ancestor, and diff between ticks for CPU%.
"""

from __future__ import annotations

import os

CLK_TCK = os.sysconf("SC_CLK_TCK")


def _read_stats() -> dict[int, tuple[int, int, str]]:
    """pid -> (ppid, utime+stime jiffies, comm)"""
    stats: dict[int, tuple[int, int, str]] = {}
    for name in os.listdir("/proc"):
        if not name.isdigit():
            continue
        try:
            with open(f"/proc/{name}/stat") as fh:
                raw = fh.read()
        except OSError:
            continue
        # comm may contain spaces/parens — split after the last ')'
        rparen = raw.rfind(")")
        if rparen < 0:
            continue
        comm = raw[raw.find("(") + 1:rparen]
        fields = raw[rparen + 2:].split()
        if len(fields) < 13:
            continue
        try:
            ppid = int(fields[1])
            jiffies = int(fields[11]) + int(fields[12])  # utime + stime
        except ValueError:
            continue
        stats[int(name)] = (ppid, jiffies, comm)
    return stats


def _roots_of(stats: dict[int, tuple[int, int, str]],
              roots: set[int]) -> dict[int, int]:
    """pid -> the root (surface) pid it belongs to, via ppid chain."""
    belongs: dict[int, int] = {}

    def root_of(pid: int, seen: set[int]) -> int:
        if pid in belongs:
            return belongs[pid]
        if pid in roots:
            belongs[pid] = pid
            return pid
        node = stats.get(pid)
        if node is None or node[0] <= 1 or pid in seen:
            belongs[pid] = 0
            return 0
        seen.add(pid)
        root = root_of(node[0], seen)
        belongs[pid] = root
        return root

    for pid in stats:
        root_of(pid, set())
    return belongs


class CpuMeter:
    """Diff-based CPU% per window root pid."""

    def __init__(self) -> None:
        self._prev: dict[int, int] = {}   # root -> jiffies
        self._prev_time = 0.0
        self.tree_comms: dict[int, set[str]] = {}
        self.tree_pids: dict[int, set[int]] = {}

    def tick(self, roots: set[int]) -> dict[int, float]:
        """roots: window pids. Returns root -> CPU% (can exceed 100)."""
        now = os.times().elapsed
        stats = _read_stats()
        belongs = _roots_of(stats, roots)

        cur: dict[int, int] = {}
        comms: dict[int, set[str]] = {}
        pids: dict[int, set[int]] = {}
        for pid, (ppid, jiffies, comm) in stats.items():
            root = belongs.get(pid, 0)
            if root:
                cur[root] = cur.get(root, 0) + jiffies
                comms.setdefault(root, set()).add(comm)
                pids.setdefault(root, set()).add(pid)
        self.tree_comms = comms
        self.tree_pids = pids

        dt = now - self._prev_time
        out: dict[int, float] = {}
        if dt > 0 and self._prev_time:
            for root, j in cur.items():
                delta = j - self._prev.get(root, 0)
                out[root] = max(0.0, delta / (CLK_TCK * dt) * 100.0)

        self._prev = cur
        self._prev_time = now
        return out
