# Copyright (C) 2026 Krzysztof Suchcicki
# SPDX-License-Identifier: AGPL-3.0-or-later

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


def _read_io(pid: int) -> tuple[int, int]:
    """(rchar, wchar) from /proc/<pid>/io — a TUI spinner keeps rchar
    counting even at ~zero CPU, so it betrays 'the UI is animating'.
    For terminals the split matters: rchar is repaint bytes consumed
    from the pty, wchar is keystrokes pushed in — nonzero wchar means
    hands on keys, not an agent animating."""
    try:
        with open(f"/proc/{pid}/io") as fh:
            r = w = 0
            for line in fh:
                if line.startswith("rchar"):
                    r = int(line.split()[1])
                elif line.startswith("wchar"):
                    w = int(line.split()[1])
            return r, w
    except (OSError, ValueError):
        return -1, -1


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
        self._prev: dict[int, int] = {}   # pid -> jiffies
        self._prev_time = 0.0
        self.agents: dict[int, tuple[int, str]] = {}  # agent pid -> surface, comm
        self.named: dict[str, set[int]] = {}  # comm -> agent pids, any parent
        self.agent_cpu: dict[int, float] = {}        # includes child tools
        self.agent_io: dict[int, float] = {}
        self.tree_comms: dict[int, set[str]] = {}
        self.tree_pids: dict[int, set[int]] = {}
        self.io_rate: dict[int, float] = {}
        self._prev_io: dict[int, int] = {}
        self.pty_rate: dict[int, float] = {}     # terminal rchar/s
        self.pty_w_rate: dict[int, float] = {}   # terminal wchar/s
        self._prev_pty: dict[int, tuple[int, int]] = {}

    def tick(self, roots: set[int],
             io_comms: frozenset | set = frozenset(),
             term_pids: frozenset | set = frozenset()) -> dict[int, float]:
        """roots: window pids. Returns root -> CPU% (can exceed 100).
        io_comms: also track rchar+wchar rate per root for these comms.
        term_pids: terminal window pids whose OWN io rate lands in
        pty_rate — kept separate because a terminal's pty reads are a
        TUI heartbeat (~1KB/s while a spinner animates, ~0 idle),
        untangled from agent chatter."""
        now = os.times().elapsed
        stats = _read_stats()
        belongs = _roots_of(stats, roots)

        cur: dict[int, int] = {}
        comms: dict[int, set[str]] = {}
        pids: dict[int, set[int]] = {}
        io_cur: dict[int, int] = {}
        pty_cur: dict[int, int] = {}
        for pid, (ppid, jiffies, comm) in stats.items():
            root = belongs.get(pid, 0)
            if not root:
                continue
            cur[pid] = jiffies
            comms.setdefault(root, set()).add(comm)
            pids.setdefault(root, set()).add(pid)
            if comm in io_comms or pid in term_pids:
                r, w = _read_io(pid)
                if r < 0:
                    continue
                if comm in io_comms:
                    io_cur[pid] = r + w
                if pid in term_pids:
                    pty_cur[pid] = (r, w)
        self.named = {}
        for pid, (_, _, comm) in stats.items():
            if comm in io_comms:
                self.named.setdefault(comm, set()).add(pid)
        self.tree_comms = comms
        self.tree_pids = pids

        dt = now - self._prev_time
        out: dict[int, float] = {}
        io_rate: dict[int, float] = {}
        pty_rate: dict[int, float] = {}
        pty_w_rate: dict[int, float] = {}
        self.agents = {pid: (belongs[pid], stats[pid][2]) for pid in cur
                       if stats[pid][2] in io_comms}
        self.agent_cpu = {}
        self.agent_io = {}
        if dt > 0 and self._prev_time:
            # Difference *before* grouping. A finished tool takes its lifetime
            # CPU counter away and otherwise masks a busy sibling. A newly
            # observed process's lifetime usage is not current work either.
            owners = _roots_of(stats, roots | self.agents.keys()) if self.agents else {}
            for pid, j in cur.items():
                root = belongs[pid]
                delta = j - self._prev.get(pid, j)
                rate = max(0.0, delta / (CLK_TCK * dt) * 100.0)
                out[root] = out.get(root, 0.0) + rate
                agent = owners.get(pid)
                if agent in self.agents:
                    self.agent_cpu[agent] = self.agent_cpu.get(agent, 0.0) + rate
            for pid, n in io_cur.items():
                prev = self._prev_io.get(pid)
                if prev is not None:
                    root = belongs[pid]
                    rate = self.agent_io[pid] = max(0.0, (n - prev) / dt)
                    io_rate[root] = io_rate.get(root, 0.0) + rate
            for pid, (r, w) in pty_cur.items():
                prev = self._prev_pty.get(pid)
                if prev is not None:
                    pty_rate[pid] = max(0.0, (r - prev[0]) / dt)
                    pty_w_rate[pid] = max(0.0, (w - prev[1]) / dt)
        self.io_rate = io_rate
        self._prev_io = io_cur
        self.pty_rate = pty_rate
        self.pty_w_rate = pty_w_rate
        self._prev_pty = pty_cur

        self._prev = cur
        self._prev_time = now
        return out
