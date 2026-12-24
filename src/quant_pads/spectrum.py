# Copyright (C) 2025 Krzysztof Suchcicki
# SPDX-License-Identifier: GPL-3.0-or-later

"""Realtime audio spectrum for the Hypr Audio pad visualizer.

Analyze stereo PCM on the capture clock. The display samples a peak
latch, so even a blocking metadata poll cannot skip an entire drum hit.
"""

from __future__ import annotations

import json
import math
import os
import select
import struct
import subprocess
import threading
import time

from . import eq

try:
    import numpy as np
except ImportError:  # Keep the controller usable without the Jam dependency.
    np = None

RATE = 32000
CHANNELS = 2
FRAME_BYTES = CHANNELS * 2
HOP = 256 if np is not None else 512
STEP = HOP / RATE
BANDS = ((30, 125), (125, 350), (350, 2500), (2500, 8000))
AIR_BAND = (8000, 16000)
# Long windows separate low fundamentals. The much shorter upper windows
# catch stick clicks and hat attacks without waiting for a full bass cycle.
WINDOWS = (2048, 1024, 512) if np is not None else (1024,)
N = WINDOWS[0]
# Same 10 Hz bin grid at every time scale. Different grids can reject
# both sides of a crossover as leakage (a 350 Hz tone vanished this way).
FFT_SIZE = 3200 if np is not None else N
STALE = 0.12
# Values are dBFS RMS. Upper bands tend to sit lower in a mix. Opening
# their floor independently keeps a quiet hat visible under a loud kick.
FLOORS = (-45, -46, -48, -51, -48)
CEILINGS = (-6, -7, -9, -12, -16)
# Time constants in seconds. A sustained bass note keeps some height,
# while the faster impulse above it leaves space for the next kick.
RELEASE = (0.082, 0.072, 0.055, 0.038)
HOLD_GAIN = (0.70, 0.78, 0.78, 0.78)
ONSET_FLOOR = (0.07, 0.045, 0.04, 0.04)
DEAD_ZONE = 0.10


def _fft(x: list[complex]) -> list[complex]:
    """Iterative radix-2 FFT; len(x) must be a power of two."""
    n = len(x)
    j = 0
    for i in range(1, n):
        bit = n >> 1
        while j & bit:
            j ^= bit
            bit >>= 1
        j |= bit
        if i < j:
            x[i], x[j] = x[j], x[i]
    m = 2
    while m <= n:
        wm = complex(math.cos(-2 * math.pi / m),
                     math.sin(-2 * math.pi / m))
        half = m >> 1
        for k in range(0, n, m):
            w = 1 + 0j
            for i in range(k, k + half):
                t = w * x[i + half]
                u = x[i]
                x[i] = u + t
                x[i + half] = u - t
                w *= wm
        m <<= 1
    return x


def _filters():
    """Precompute Hann windows and bin slices for each time scale."""
    bands = (*BANDS, AIR_BAND)
    groups = ((0, 1), (2,), (3, 4)) if np is not None else (range(5),)
    for size, indices in zip(WINDOWS, groups):
        window = [0.5 - 0.5*math.cos(2*math.pi*i/(size-1)) for i in range(size)]
        # Parseval with Hann power correction and mean stereo power.
        # Summing channel energies avoids cancelling out-of-phase material.
        scale = 2 / (CHANNELS * FFT_SIZE * sum(w*w for w in window))
        if np is not None:
            window = np.array(window)
        bins = [slice(math.ceil(bands[i][0]*FFT_SIZE/RATE),
                      math.ceil(bands[i][1]*FFT_SIZE/RATE)) for i in indices]
        yield window, scale, bins


_FILTERS = tuple(_filters())


def _powers(samples, history):
    for window, scale, bins in _FILTERS:
        if np is not None:
            data = samples[:, -len(window):] * window
            power = (np.abs(np.fft.rfft(data, n=FFT_SIZE)) ** 2).sum(axis=0)
            # Positive spectral flux over 16 ms. A snare can add new
            # frequencies as a chord fades with almost no change in RMS.
            magnitude = np.sqrt(power)
            prev = history[len(window)]
            delta = np.maximum(0, magnitude - prev[0])**2
            prev[:] = [prev[1], magnitude]
            for band in bins:
                # A peak just outside a band leaks a sloping skirt across
                # its edge. Stop at the first valley, retaining independent
                # peaks inside the band even when a neighbour is louder.
                lo, hi = band.start, band.stop
                while lo < hi and power[lo-1] > power[lo]:
                    lo += 1
                while hi > lo and power[hi] > power[hi-1]:
                    hi -= 1
                energy = float(power[lo:hi].sum())
                flux = math.sqrt(float(delta[lo:hi].sum()) / max(energy, 1e-12))
                yield energy * scale, flux
        else:
            spectra = [_fft([complex(s*w) for s, w in zip(channel, window)])
                       for channel in samples]
            for band in bins:
                energy = sum(abs(v)**2 for channel in spectra for v in channel[band])
                yield energy * scale, 0.0


def _default_monitor() -> str | None:
    try:
        out = subprocess.run(["pactl", "get-default-sink"],
                             capture_output=True, text=True, timeout=3)
        name = out.stdout.strip()
        if name == eq.IN_NODE:
            # the EQ input's monitor may stay silent — meter the
            # hardware sink it feeds instead (post-EQ audio: what
            # you hear is what the pads show)
            name = eq._default_sink()
        return name + ".monitor" if name else None
    except (OSError, subprocess.TimeoutExpired):
        return None


class SpectrumAnalyzer:
    """Owns the parec stream; levels() -> 4 smoothed band magnitudes."""

    def __init__(self):
        self.available = False
        self._proc: subprocess.Popen | None = None
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()
        self._lock = threading.Lock()
        self._reset()
        self.listener = None        # called per hop with levels and their age
        self._source: str | None = None
        self._warned = False

    def _reset(self):
        self._pcm = bytearray()
        self._win = (np.zeros((CHANNELS, N)) if np is not None else
                     [[0.0]*N for _ in range(CHANNELS)])
        self._history = {size: [0.0, 0.0] for size in WINDOWS}
        self._flux_avg = [0.0]*4
        self._trough = [0.0]*4
        self._dmax = [0.0]*4
        self._env = [0.0]*4
        self._hold = [0.0]*4
        self._levels = [0.0]*4
        self._pending = [0.0]*4
        self._peaks = [0.0]*4
        self.raw = [0.0]*4
        self.air = 0.0
        self._data_at = None

    # -- stream ---------------------------------------------------------------

    def start(self) -> None:
        t = self._thread
        if t is not None and t.is_alive():
            return
        # fresh event: a zombie thread must keep its old (set) event
        # and die, never see the new one's cleared state
        self._stop = threading.Event()
        with self._lock:
            self._reset()
        self._thread = threading.Thread(
            target=self._run, daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        p, self._proc = self._proc, None
        if p:
            try:
                p.kill()
            except OSError:
                pass
        # join: the read() unblocks on parec EOF, so the dead thread
        # is gone before start() may run — otherwise a quick mode
        # switch leaves self._thread pointing at a corpse and the
        # spectrum never comes back
        t = self._thread
        if t is not None:
            t.join(timeout=2.0)
        self.available = False

    def _spawn(self) -> subprocess.Popen | None:
        mon = _default_monitor()
        if mon is None:
            return None
        self._source = mon
        try:
            return subprocess.Popen(
                ["parec", "-d", mon, "--format=s16le",
                 f"--rate={RATE}", f"--channels={CHANNELS}",
                 "--latency-msec=10"],
                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        except OSError:
            if not self._warned:
                self._warned = True
                print("spectrum: parec unavailable",
                      flush=True)
            return None

    def _attached_source(self, pid: int) -> str | None:
        """The source name our parec's stream actually linked to —
        which is NOT always what -d asked for: WirePlumber's linking
        races and lands the capture on a wrong monitor about 1 spawn
        in 5 (measured live), and effect_input.qp_eq.monitor emits
        silence forever, so the misattach is a permanent dead spectrum
        unless detected. None = unknown (stream not listed yet or the
        query failed) — never proof of misattachment."""
        try:
            env = dict(os.environ, LC_ALL="C")
            sos = subprocess.run(
                ["pactl", "-f", "json", "list", "source-outputs"],
                capture_output=True, text=True, timeout=3, env=env)
            mine = [so for so in json.loads(sos.stdout)
                    if so.get("properties", {}).get(
                        "application.process.id") == str(pid)]
            if not mine:
                return None
            srcs = subprocess.run(
                ["pactl", "-f", "json", "list", "sources"],
                capture_output=True, text=True, timeout=3, env=env)
            names = {s["index"]: s.get("name", "")
                     for s in json.loads(srcs.stdout)}
            return names.get(mine[0].get("source"))
        except (OSError, ValueError, subprocess.TimeoutExpired):
            return None

    def _run(self) -> None:
        stop = self._stop
        while not stop.is_set():
            p = self._proc = self._spawn()
            if p is None:
                self.available = False
                stop.wait(3.0)
                continue
            self.available = True
            with self._lock:
                self._reset()
            fd = p.stdout.fileno()
            want = self._source
            verify_at = time.monotonic() + 1.5   # one-shot check once the
                                            # stream has had time to link
            last_verify = 0.0
            mislinked = False
            while not stop.is_set() and p.poll() is None:
                try:
                    r, _w, _x = select.select([fd], [], [], 1.0)
                except (OSError, ValueError):
                    break
                now = time.monotonic()
                if not r:
                    # silence: a paused player legitimately stalls the
                    # monitor — but a mislinked capture looks exactly
                    # the same and NEVER recovers, so re-verify every
                    # few seconds while nothing flows
                    if now - last_verify > 4.0:
                        last_verify = now
                        got = self._attached_source(p.pid)
                        if got is not None and got != want:
                            mislinked = True
                            break
                    continue
                try:
                    chunk = os.read(fd, 65536)
                except OSError:
                    break
                if not chunk:
                    break
                self._feed(chunk)
                if verify_at and now >= verify_at:
                    verify_at = 0.0
                    last_verify = now
                    got = self._attached_source(p.pid)
                    if got is not None and got != want:
                        mislinked = True
                        break
            if mislinked:
                print(f"spectrum: capture linked to a wrong monitor"
                      f" (wanted {want}) — respawning",
                      flush=True)
            self.available = False
            # a mislinked parec is alive and silent — kill it or it
            # leaks; a naturally dead one is already gone
            if p.poll() is None:
                try:
                    p.kill()
                except OSError:
                    pass
            p.wait()
            p.stdout.close()
            stop.wait(1.0)

    # -- bands ----------------------------------------------------------------

    def _feed(self, chunk: bytes) -> None:
        """Consume every complete hop, retaining partial PCM frames across reads."""
        now = time.monotonic()
        if self._data_at is not None and now - self._data_at > STALE:
            with self._lock:
                self._reset()
        self._pcm.extend(chunk)
        size = HOP * FRAME_BYTES
        while len(self._pcm) >= size:
            block = self._pcm[:size]
            del self._pcm[:size]
            if np is not None:
                self._win[:, :-HOP] = self._win[:, HOP:]
                stereo = np.frombuffer(block, "<i2").reshape(-1, CHANNELS)
                self._win[:, -HOP:] = stereo.T / 32768.0
            else:
                vals = struct.unpack(f"<{HOP * CHANNELS}h", block)
                for i, channel in enumerate(self._win):
                    channel[:-HOP] = channel[HOP:]
                    channel[-HOP:] = [v / 32768.0 for v in vals[i::CHANNELS]]
            levels, changes = [], []
            for (power, flux), floor, ceiling in zip(
                    _powers(self._win, self._history), FLOORS, CEILINGS):
                changes.append(flux)
                db = 10 * math.log10(max(1e-12, power))
                levels.append(max(0.0, min(1.0, (db-floor)/(ceiling-floor))))
            with self._lock:
                self._advance(levels, changes)
                self._data_at = now
            listener = self.listener
            if listener is not None:
                try:
                    # The rest of this chunk was heard after this hop.
                    listener(levels, len(self._pcm) // size * STEP)
                except Exception as e:
                    self.listener = None    # a party must not stop the meters
                    print(f"spectrum: listener dropped: {e!r}", flush=True)

    def _advance(self, levels, changes):
        """One audio hop. A rise can extend an attack, a plateau cannot."""
        self.air = levels[4]
        for i, level in enumerate(levels[:4]):
            # A bright cymbal can be almost entirely above 8 kHz.
            if i == 3:
                level = max(level, self.air)
            rising = level > self.raw[i] + 0.003
            self.raw[i] = level
            self._trough[i] = min(level, self._trough[i] + STEP * 1.4)
            rise = level - self._trough[i]
            self._dmax[i] = max(rise, self._dmax[i]*math.exp(-STEP/0.18))
            release = math.exp(-STEP / RELEASE[i])
            self._env[i] *= release
            if rising and rise > max(ONSET_FLOOR[i], self._dmax[i]*0.35):
                punch = min(1.0, rise*1.65 + level*0.55)
                self._env[i] = max(self._env[i], punch)
            # Reject the typical bin-to-bin churn of sustained noise.
            # Scale the accent by the level of the sounding band.
            change = changes[i]
            if level > 0.14 and change > max(0.16, 1.65*self._flux_avg[i]):
                accent = level * (0.85 + min(0.85, 2.0*change))
                self._env[i] = max(self._env[i], min(1.0, accent))
            self._flux_avg[i] += 0.08*((change if level > 0.08 else 0) - self._flux_avg[i])
            hold = self._hold[i]
            self._hold[i] = level + (hold-level)*(0.35 if level > hold else release)
            cur = max(self._env[i], self._hold[i]*HOLD_GAIN[i])
            if i == 3:
                # Ordinary highs stop at three pads. Only air opens row four.
                cur = min(cur, 0.55 + 0.45*min(1.0, self.air*1.25))
            cur = cur if cur >= DEAD_ZONE else 0.0
            self._levels[i] = cur
            self._pending[i] = max(self._pending[i], cur)
            self._peaks[i] = max(cur, self._peaks[i] - 2*STEP)

    def levels(self) -> tuple[list[float], list[float]]:
        """Read the strongest response since the last paint, then resume decay."""
        with self._lock:
            if self._data_at is None or time.monotonic() - self._data_at > STALE:
                self.raw = [0.0]*4
                self.air = 0.0
                return [0.0]*4, [0.0]*4
            out = [max(a, b) for a, b in zip(self._pending, self._levels)]
            self._pending = [0.0]*4
            return out, [max(a, b) for a, b in zip(out, self._peaks)]
