# Copyright (C) 2025 Krzysztof Suchcicki
# SPDX-License-Identifier: GPL-3.0-or-later

"""Jam's audio engine: voice mixing into a low-latency PipeWire
playback stream.

Output is pw-cat reading a streamable WAV on stdin — `--latency 128`
requantizes the whole PipeWire graph to 2.7ms while we stream
(verified live; it restores when the stream closes). Voices render
as arrays at trigger time on the mixer thread and mix in vectorized
blocks, so steady-state CPU is trivial and a hit costs ~1ms once.

Trigger timing is frame-accurate: the HID thread enqueues the
strike's monotonic timestamp; the mixer maps it into the output
timeline at a fixed pipeline delay — hits keep their exact relative
timing, which is most of what makes software drums feel tight.
"""

from __future__ import annotations

from collections.abc import Callable
import os
import struct
import subprocess
import threading
import time

import numpy as np

SR = 48000
BLOCK = 64                      # frames per mix block (1.3ms)
PREFILL = 3                     # blocks of standing buffer ahead
MAX_VOICES = 32
CHOKE_MS = 4.0                  # fade applied to choked voices
MASTER_GAIN = 1.0     # tanh can't rail at any gain — drive for loudness
# strike-to-ear estimate used to place hits in the output timeline:
# prefill + one quantum of stream buffering. Measured against the
# Yamaha monitor during tuning (see tests/jam_latency.py).
PIPELINE_DELAY = (PREFILL + 1) * BLOCK / SR

_PW_CAT = ["pw-cat", "--playback", "--latency", "64", "-"]


def _wav_header() -> bytes:
    """Streamable WAV: f32 stereo 48kHz, lengths maxed out so
    libsndfile reads forever."""
    byte_rate = SR * 2 * 4
    return (b"RIFF" + struct.pack("<I", 0xFFFFFFF0) + b"WAVEfmt " +
            struct.pack("<IHHIIHH", 16, 3, 2, SR, byte_rate, 8, 32) +
            b"data" + struct.pack("<I", 0xFFFFFFC0))


class Voice:
    """One ringing hit: mono buffer being played with pan/gain."""

    __slots__ = ("buf", "pos", "gain", "pan_l", "pan_r", "pad",
                 "group", "start_frame", "choke_frame", "active")

    def __init__(self, buf: np.ndarray, gain: float, pan: float,
                 pad: int, group: int, start_frame: int):
        self.buf = buf
        self.pos = 0
        self.gain = gain
        ang = pan * np.pi / 2          # constant-power pan
        self.pan_l = float(np.cos(ang))
        self.pan_r = float(np.sin(ang))
        self.pad = pad
        self.group = group
        self.start_frame = start_frame
        self.choke_frame = -1
        self.active = True


class Engine:
    def __init__(self):
        self._voices: list[Voice] = []
        self._trig_q: list[tuple] = []
        self._ready: list[tuple] = []   # rendered, awaiting scheduling
        self._lock = threading.Lock()

        # debug recording: when /tmp/qp_rec exists at engine start, the
        # raw mix + every voice spawn are dumped for forensic analysis
        self._rec = os.path.exists("/tmp/qp_rec")
        if self._rec:
            self._rec_f = open("/tmp/qp_mix.raw", "wb")
            self._rec_log = open("/tmp/qp_hits.log", "w")
            self._rec_last = [0.0]
        self._render_wake = threading.Event()
        self._frame = 0               # absolute frames mixed so far
        self._proc: subprocess.Popen | None = None
        self._thread: threading.Thread | None = None
        self._rthread: threading.Thread | None = None
        self._stop = threading.Event()
        self._scope = np.zeros(1024, dtype=np.float32)   # LCD feed
        self._scope_pos = 0
        self._peak = [0.0, 0.0]       # stereo peak for the VU strip
        self.master = MASTER_GAIN
        self.hits = 0                 # lifetime triggers (stats/tests)

    # -- lifecycle -------------------------------------------------------------

    def _open_stream(self) -> bool:
        """pw-cat process only — the mix thread is start()'s job."""
        try:
            self._proc = subprocess.Popen(
                _PW_CAT, stdin=subprocess.PIPE,
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            assert self._proc.stdin is not None
            self._proc.stdin.write(_wav_header())
            self._proc.stdin.flush()
        except (OSError, BrokenPipeError, AssertionError) as e:
            print(f"jam engine: pw-cat failed: {e}", flush=True)
            self._proc = None
            return False
        return True

    def start(self) -> bool:
        if self._proc is not None:
            return True
        if not self._open_stream():
            return False
        self._stop.clear()
        self._thread = threading.Thread(target=self._mix_loop,
                                        daemon=True)
        self._thread.start()
        self._rthread = threading.Thread(target=self._render_loop,
                                         daemon=True)
        self._rthread.start()
        print("jam engine: streaming (64-frame quantum)", flush=True)
        return True

    def stop(self) -> None:
        if self._rec:
            try:
                self._rec_f.close()
                self._rec_log.close()
            except Exception:
                pass
            self._rec = False
        self._stop.set()
        self._render_wake.set()
        if self._thread is not None:
            self._thread.join(timeout=1.5)
            self._thread = None
        if self._rthread is not None:
            self._rthread.join(timeout=1.0)
            self._rthread = None
        if self._proc is not None:
            try:
                if self._proc.stdin:
                    self._proc.stdin.close()
            except OSError:
                pass
            try:
                self._proc.terminate()
                self._proc.wait(timeout=1.0)
            except (OSError, subprocess.TimeoutExpired):
                try:
                    self._proc.kill()
                except OSError:
                    pass
            self._proc = None
        with self._lock:
            self._voices.clear()
            self._trig_q.clear()

    # -- triggering (HID thread) ------------------------------------------------

    def trigger(self, factory, velocity: float | Callable[[], float],
                pad: int, group: int,
                pan: float, gain: float = 1.0,
                when: float | None = None) -> None:
        """factory: callable(v) -> mono ndarray. `when` is the strike's
        monotonic timestamp — the mixer schedules the voice into the
        frame it belongs to, preserving relative hit timing."""
        with self._lock:
            self._trig_q.append((factory, velocity, pad, group, pan,
                                 gain, when or time.monotonic()))
        self._render_wake.set()
        self.hits += 1

    def _render_loop(self) -> None:
        """Synthesis happens HERE — never on the mixer thread: a long
        cymbal costs ~10ms of numpy, six times the block budget, and
        paying it mid-mix is a dropout exactly on the hit. Rendered
        buffers go to _ready; the mixer only schedules. A voice whose
        render outlives its pipeline-delay target simply starts a few
        ms late — imperceptible on slow-attack metal, and the kick and
        snare (fast renders) are never late."""
        while not self._stop.is_set():
            with self._lock:
                due, self._trig_q = self._trig_q, []
            if not due:
                self._render_wake.wait(0.05)
                self._render_wake.clear()
                continue
            for factory, vel, pad, group, pan, gain, when in due:
                try:
                    # Resolve a pressure-sensitive hit exactly once for
                    # both timbre and mix gain, outside the queue lock.
                    if callable(vel):
                        vel = vel()
                    buf = factory(vel)
                    # render cost scales with tail length, and the deep
                    # tail is inaudible in a jam: cut 20ms after the
                    # voice falls 50dB under its own peak, with a short
                    # fade so the cut itself can't click. At extreme
                    # decay-knob settings this halves the render time —
                    # the difference between a hit landing inside the
                    # pipeline-delay budget and audibly late metal.
                    peak = float(np.max(np.abs(buf)))
                    if peak > 0:
                        hot = np.nonzero(
                            np.abs(buf) > peak * 0.003)[0]
                        if len(hot):
                            end = min(len(buf),
                                      int(hot[-1]) + int(0.02 * SR))
                            if end < len(buf):
                                fade = min(int(0.005 * SR), end)
                                if fade:
                                    buf = buf[:end].copy()
                                    buf[end - fade:] *= \
                                        np.linspace(1.0, 0.0, fade)
                except Exception as e:
                    print(f"jam voice render failed: {e}", flush=True)
                    continue
                with self._lock:
                    self._ready.append((buf, vel, pad, group, pan,
                                        gain, when))

    # -- mixing (engine thread) ---------------------------------------------------

    def _mix_loop(self) -> None:
        blk_s = BLOCK / SR
        # prefill so consumption jitter never catches us empty-handed,
        # then pace one block per quantum against the monotonic clock —
        # the pipe stays nearly empty: what you hit is what you hear
        for _ in range(PREFILL):
            self._write_block()
        ahead = time.monotonic() + blk_s
        while not self._stop.is_set():
            if self._proc is None or self._proc.poll() is not None:
                if not self._restart_stream():
                    break
            self._write_block()
            ahead += blk_s
            delay = ahead - time.monotonic()
            if delay > 0:
                time.sleep(delay)
            elif delay < -2 * blk_s:
                # genuinely stalled — the prefill is drained, the pipe
                # has been starving for quanta already; jumping the
                # schedule forward costs one click instead of a
                # permanent latency bubble of backlogged blocks
                ahead = time.monotonic()
            # small negative delays are the NORMAL case: python sleeps
            # overshoot by tens of microseconds, and re-anchoring here
            # was the crackle bug — every overshoot went unrecovered,
            # production ran ~1% slow, the pipe drained in ~20s and
            # the stream starved into underrun noise. Carrying the
            # schedule makes the next sleeps shorter: rate locks exact.

    def _restart_stream(self) -> bool:
        """Reopen the process from inside the mix loop — spawning a
        second mix thread here would double-write the stream."""
        if self._stop.is_set():
            return False
        print("jam engine: pw-cat died — restarting", flush=True)
        self._proc = None
        time.sleep(0.2)
        return self._open_stream()

    def _write_block(self) -> None:
        mix = self._mix_block()
        if self._rec:
            now = time.monotonic()
            gap = now - self._rec_last[0] if self._rec_last[0] else 0.0
            self._rec_last[0] = now
            self._rec_log.write(f"W {now:.5f} gap={gap*1000:.2f}\n")
            self._rec_f.write(mix)
        if self._proc is None or self._proc.stdin is None:
            return
        try:
            self._proc.stdin.write(mix)
            self._proc.stdin.flush()
        except (BrokenPipeError, OSError):
            pass                    # next loop iteration restarts

    def _mix_block(self) -> bytes:
        out = np.zeros((BLOCK, 2), dtype=np.float32)
        f0 = self._frame
        self._spawn_due(f0)
        with self._lock:
            voices = [v for v in self._voices if v.active]
            self._voices = [v for v in self._voices if v.active]
        ramp_len = int(SR * CHOKE_MS / 1000)
        for v in voices:
            start = max(0, v.start_frame - f0)
            if start >= BLOCK:
                continue
            avail = len(v.buf) - v.pos
            if avail <= 0:
                v.active = False
                continue
            n = min(BLOCK - start, avail)
            seg = v.buf[v.pos:v.pos + n]
            if v.choke_frame >= 0:
                # gain ramps out over CHOKE_MS from the choke frame —
                # no click, and no hat ringing under its closed sibling
                frames = f0 + start + np.arange(n)
                past = frames - v.choke_frame
                env = np.clip(1.0 - past / ramp_len, 0.0,
                              1.0).astype(np.float32)
                seg = seg * env
                if past[-1] >= ramp_len:
                    v.active = False
            out[start:start + n, 0] += seg * (v.gain * v.pan_l)
            out[start:start + n, 1] += seg * (v.gain * v.pan_r)
            v.pos += n
            if v.pos >= len(v.buf):
                v.active = False
        # master bus: drum transients sum hot — soft clip, NEVER hard.
        # tanh asymptotes to +-1.0, so without a makeup gain the rail
        # below is dead code and the bus cannot crackle; the old x1.1
        # pushed dense grooves past 1.0 and flat-topped ~1.5% of frames
        # — digital clipping, worst on the loud ringing voices
        out = np.tanh(out * self.master)
        np.clip(out, -1.0, 1.0, out)
        self._peak[0] = max(self._peak[0] * 0.9,
                            float(np.max(np.abs(out[:, 0]))))
        self._peak[1] = max(self._peak[1] * 0.9,
                            float(np.max(np.abs(out[:, 1]))))
        mono = out.mean(axis=1)
        end = self._scope_pos + BLOCK
        if end <= len(self._scope):
            self._scope[self._scope_pos:end] = mono
        self._scope_pos = end % len(self._scope)
        self._frame += BLOCK
        return out.astype("<f4").tobytes()

    def _spawn_due(self, f0: int) -> None:
        """Move rendered voices into the mix, frame-placed from their
        strike timestamps. Cheap numpy-free bookkeeping — the mixer
        thread's budget goes to summing, never to synthesis."""
        with self._lock:
            if not self._ready:
                return
            ready, self._ready = self._ready, []
        now = time.monotonic()
        with self._lock:
            for buf, vel, pad, group, pan, gain, when in ready:
                # map the strike timestamp into the output timeline at
                # the fixed pipeline delay; older than the current
                # block means we fell behind — start at the next frame
                target = f0 + int((when + PIPELINE_DELAY - now) * SR)
                frame = max(f0, target)
                if group >= 0:
                    for v in self._voices:
                        if v.group == group and v.choke_frame < 0:
                            v.choke_frame = frame
                if self._rec:
                    self._rec_log.write(
                        f"{frame} pad{pad} vel={vel:.3f} "
                        f"gain={gain:.2f} len={len(buf)} g{group}\n")
                self._voices.append(
                    # amplitude dynamics: vel^1.5 gives ~19dB between a
                    # brush and a full strike — the old linear-ish map
                    # (0.35+0.65v) compressed everything into 9.5dB,
                    # and drummers feel only "soft" and "hard". Timbre
                    # already scales with vel inside the voices; this
                    # is the loudness half of the feel.
                    Voice(buf, gain * vel ** 1.5, pan, pad,
                          group, frame))
            if len(self._voices) > MAX_VOICES:
                # steal the oldest with a choke fade — never a hard cut
                self._voices.sort(key=lambda x: x.start_frame)
                excess = len(self._voices) - MAX_VOICES
                for v in self._voices:
                    if excess <= 0:
                        break
                    if v.choke_frame < 0:
                        v.choke_frame = f0
                        excess -= 1

    def choke_pad(self, pad: int) -> bool:
        """The cymbal grab: fade whatever this pad has ringing. True
        if anything was choked — a grab on silence is just a touch."""
        choked = False
        with self._lock:
            for v in self._voices:
                if v.pad == pad and v.active and v.choke_frame < 0:
                    v.choke_frame = self._frame
                    choked = True
        return choked

    def pad_ringing(self, pad: int) -> bool:
        with self._lock:
            return any(v.pad == pad and v.active and v.choke_frame < 0
                       for v in self._voices)

    def scope_wave(self) -> np.ndarray:
        """Latest mono waveform for the LCD oscilloscope."""
        return self._scope

    def peaks(self) -> tuple[float, float]:
        return self._peak[0], self._peak[1]
