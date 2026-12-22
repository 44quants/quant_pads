# Copyright (C) 2025 Krzysztof Suchcicki
# SPDX-License-Identifier: GPL-3.0-or-later

"""Realtime audio spectrum for the Hypr Audio pad visualizer.

`parec` streams the default sink's monitor (what's actually playing)
as raw s16le mono PCM; a reader thread keeps a rolling window and a
small pure-Python FFT folds it into 4 bands every tick. No deps.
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

RATE = 32000                # parec sample rate; FFT spans 0-16kHz —
                            # the 'air' shelf needs the top octave
N = 1024                    # fft size (32ms window, same 31.25Hz bins)
# 4 bands (hz) -> pad columns left->right: sub / bass / mid / high.
# Edges meet exactly — no shared bins: the kick fundamental (31-94Hz)
# is sub alone, its harmonics are bass's own, and the two low columns
# pulse for different reasons instead of copying each other.
BANDS = ((30.0, 125.0), (125.0, 350.0), (350.0, 2500.0),
         (2500.0, 8000.0))
# 'air' sub-band: the high column may only touch red when there is
# real energy in the brilliance shelf — the top octave people can
# still hear: squeaks, ride shimmer, hats' tail. Its level gates
# band 4's ceiling, so ordinary 2.5-8k content (vocals, snare
# crack) animates the column but never pegs it.
AIR_BAND = (8000.0, 16000.0)
# calibrated on Speakerbox s51-55 (Bassnectar): its high squeak sits
# ~-20..-25dB in the shelf — loud enough to unlock the top row; room
# silence and ordinary hiss stay far under the -42dB floor
AIR_FLOOR_DB = -42.0
AIR_CEIL_DB = -16.0
PEAK_RELEASE = 0.05         # peak-cap fall, slower -> lingering cap
# Measured on real streams (Radioactive-level loudness): band RMS
# swings -35..-3dB; kicks must land near the top of the map so an
# onset has headroom to spike. -16dB had raw pegged 1.0 -> no beats.
FLOOR_DB = -32.0            # inter-beat lows map mid-scale, noise is 0
CEIL_DB = -4.0              # kick peaks reach ~0.95, leaving rise room
# Beat model: a beat is a RISE FROM THE RECENT DIP, not a level and
# not a single-frame delta — the trough follows dips instantly but
# climbs back slowly, so multi-tick attacks and rapid kick rolls
# still register one clean onset per hit (fast rolls of kicks used
# to be swallowed by the per-frame delta + inflating threshold).
TROUGH_UP = 0.03            # trough recovery per tick (dip anchors fast)
PEAK_DECAY = 0.90           # peak-rise memory ~0.16s half-life —
                          # drops fast so sustained sections re-open
                          # the floor for the next kick
ONSET_FLOOR = (0.07, 0.04, 0.04, 0.04)   # minimum rise — saturated
                            # kicks dip only ~0.05-0.1 but are still
                            # real hits. Sub's floor sits higher: a
                            # saturated drone wobbles ~0.05 and those
                            # recoveries are pumping, not beats —
                            # letting them fire kept its envelope
                            # pegged at ~4 rows with no drops
ONSET_RATIO = 0.35          # fire when rise > 35% of the recent peak
                          # rise — adapts to the song's own dynamics
ONSET_GAIN = 4.0            # impulse height per unit of rise
LVL_BOOST = 0.35            # a rise landing high is a loud hit even
                          # when the rise itself was shallow
# per-band envelope fall, longest on the left: sub holds a bit longer
# than bass so a kick reads as a wave, then progressive falloff to
# highs — gentle gradient, distinct hits still show. Sub decays
# faster than it used to: on a saturated drone its recoveries
# re-fire impulses constantly, and at 0.92 the envelope never fell
# below the floor — the column parked at ~4 rows with no drops.
ENV_DECAY = (0.85, 0.87, 0.82, 0.76)
# sustained-level floor: bass notes RING — a sub drone should hold
# its column near red for as long as it sounds, not collapse to a
# whisper. 'hold' is lvl smoothed with fast attack + per-band
# release (slow on lows, brisk on highs); display is the taller of
# the beat envelope and this floor.
HOLD_ATK = 0.5              # floor rise per tick toward level
HOLD_REL = (0.14, 0.15, 0.18, 0.35)   # floor fall toward level —
                            # lows linger just a little longer than
                            # mids; everything breathes up and down
HOLD_GAIN = (0.70, 0.78, 0.78, 0.78)  # floor caps below red — the
                            # kick's envelope still punches visibly
                            # through to the top. Sub rides lower:
                            # a saturated drone otherwise parks at
                            # ~3.3 rows and the drops never show
DEAD_ZONE = 0.10            # below this nothing lights — the bottom
                          # pad shouldn't idle-glow during music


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


_HANN = [0.5 - 0.5 * math.cos(2 * math.pi * i / (N - 1))
         for i in range(N)]
_BIN = RATE / N
_BAND_BINS = [range(max(1, int(lo / _BIN)),
                    min(N // 2, int(hi / _BIN)))
              for lo, hi in BANDS]
_AIR_BINS = range(max(1, int(AIR_BAND[0] / _BIN)),
                  min(N // 2, int(AIR_BAND[1] / _BIN)))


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
        self._win = [0.0] * N
        self._levels = [0.0] * len(BANDS)
        self._peaks = [0.0] * len(BANDS)
        self._trough = [0.0] * len(BANDS)  # recent dip per band
        self._dmax = [0.0] * len(BANDS)  # decaying peak rise per band
        self._env = [0.0] * len(BANDS)   # onset impulse envelope per band
        self._hold = [0.0] * len(BANDS)  # sustained-level floor per band
        self.raw = [0.0] * len(BANDS)    # pre-emphasis levels (gating)
        self.air = 0.0                   # AIR_BAND level, gates highs' red
        self._retry_at = 0.0
        self._source: str | None = None
        self._warned = False
        self._data_at = 0.0           # last PCM chunk timestamp

    # -- stream ---------------------------------------------------------------

    def start(self) -> None:
        t = self._thread
        if t is not None and t.is_alive():
            return
        # fresh event: a zombie thread must keep its old (set) event
        # and die, never see the new one's cleared state
        self._stop = threading.Event()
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
                 f"--rate={RATE}", "--channels=1",
                 "--latency-msec=25"],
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
        while not self._stop.is_set():
            p = self._proc = self._spawn()
            if p is None:
                self.available = False
                self._stop.wait(3.0)
                continue
            self.available = True
            buf = b""
            fd = p.stdout.fileno()
            want = self._source
            verify_at = time.time() + 1.5   # one-shot check once the
                                            # stream has had time to link
            last_verify = 0.0
            mislinked = False
            while not self._stop.is_set() and p.poll() is None:
                try:
                    r, _w, _x = select.select([fd], [], [], 1.0)
                except (OSError, ValueError):
                    break
                now = time.time()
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
                buf += chunk
                self._data_at = now
                whole = len(buf) - len(buf) % 2
                if whole >= 2:
                    samples = struct.unpack(
                        f"<{whole // 2}h", buf[:whole])
                    buf = buf[whole:]
                    with self._lock:
                        self._win = (self._win + [
                            s / 32768.0 for s in samples])[-N:]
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
            self._stop.wait(1.0)

    # -- bands ----------------------------------------------------------------

    def levels(self) -> tuple[list[float], list[float]]:
        """(levels, peaks) per band, 0..1, with gravity decay."""
        with self._lock:
            win = self._win[:]
        X = _fft([complex(v * _HANN[i]) for i, v in enumerate(win)])
        mags = [abs(X[k]) for k in range(N // 2)]
        # top-shelf energy — gates how high the high column may climb
        ea = sum(mags[k] * mags[k] for k in _AIR_BINS)
        db_a = 20 * math.log10(math.sqrt(8.0 * ea) / N + 1e-9)
        self.air = max(0.0, min(1.0,
                       (db_a - AIR_FLOOR_DB) / (AIR_CEIL_DB - AIR_FLOOR_DB)))
        out = []
        for i, bins in enumerate(_BAND_BINS):
            if not bins:
                out.append(0.0)
                continue
            # band RMS from the one-sided power spectrum: for a real
            # signal, mean-square = 2*sum|Xk|^2 / N^2 (k in band), and
            # the Hann window's 0.5 coherent gain needs a x2 back. A
            # full-scale sine (A=1) lands at rms = 1/sqrt(2) = -3dB.
            e = sum(mags[k] * mags[k] for k in bins)
            # paused playback stalls the monitor — the last window
            # would otherwise freeze the bars at their final levels
            if time.time() - self._data_at > 0.3:
                e = 0.0
            rms = math.sqrt(8.0 * e) / N
            db = 20 * math.log10(rms + 1e-9)
            lvl = max(0.0, min(1.0,
                               (db - FLOOR_DB) / (CEIL_DB - FLOOR_DB)))
            self.raw[i] = lvl            # for audio-presence gating
            # valley follower: trough snaps down on any dip and climbs
            # back slowly -> 'd' is the rise from the recent dip, so
            # fast successive kicks each re-anchor and fire
            tr = self._trough[i]
            tr = min(lvl, tr + TROUGH_UP)
            self._trough[i] = tr
            d = max(0.0, lvl - tr)
            # threshold = a fraction of the band's recent PEAK rise:
            # strong songs demand strong rises, quiet ones stay
            # sensitive — but a busy passage can't inflate the floor
            self._dmax[i] = max(d, self._dmax[i] * PEAK_DECAY)
            if d > max(ONSET_FLOOR[i], self._dmax[i] * ONSET_RATIO):
                # impulse: rise size + a boost for landing at a high
                # absolute level — a kick on saturated sub-bass is a
                # shallow rise but still a hard hit
                imp = min(1.0, d * ONSET_GAIN + lvl * LVL_BOOST)
                self._env[i] = min(1.0, self._env[i] * 0.55 + imp)
            self._env[i] *= ENV_DECAY[i]
            # sustained floor: tracks real level — attack fast,
            # release at the band's own rate so ringing lows linger
            # and clicky highs die fast
            h = self._hold[i]
            h += (lvl - h) * (HOLD_ATK if lvl > h else HOLD_REL[i])
            self._hold[i] = h
            # display = the taller of punch envelope and sustain floor
            cur = min(1.0, max(self._env[i], h * HOLD_GAIN[i]))
            if i == len(BANDS) - 1:
                # highs may only reach red when the air band is hot:
                # the ceiling opens with air (0.55 -> 1.0) and a hot
                # shelf also PUSHES the column up — a squeak slams it
                # to red, ordinary 2.5-8k content caps mid-column
                a = min(1.0, self.air * 1.25)
                cur = min(0.55 + 0.45 * a, cur + a * a * 0.25)
            if cur < DEAD_ZONE:
                cur = 0.0
            self._levels[i] = cur
            pk = self._peaks[i]
            self._peaks[i] = max(cur, pk - PEAK_RELEASE)
            out.append(cur)
        return out, list(self._peaks)
