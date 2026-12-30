# Copyright (C) 2026 Krzysztof Suchcicki
# SPDX-License-Identifier: AGPL-3.0-or-later

"""Jam's audio engine: voice mixing into a low-latency PipeWire
playback stream.

pw-cat consumes stereo blocks at a 64-frame PipeWire quantum. A
separate worker renders voices. Jam uses the first available frame,
while scheduled game sounds retain a fixed lookahead for arpeggios.
"""

from __future__ import annotations

from collections.abc import Callable
import fcntl
import os
import struct
import subprocess
import tempfile
import termios
import threading
import time

import numpy as np

SR = 48000
BLOCK = 64                      # frames per mix block (1.3ms)
PREFILL = 3                     # startup fill and ceiling in blocks
MAX_VOICES = 32
CHOKE_MS = 4.0                  # fade applied to choked voices
MASTER_GAIN = 1.0     # tanh can't rail at any gain — drive for loudness
# Game audio schedules future notes against this common render budget.
PIPELINE_DELAY = (PREFILL + 1) * BLOCK / SR
BLOCK_BYTES = BLOCK * 2 * 4
_PW_CAT = ["pw-cat", "--playback", "--latency", str(BLOCK),
           "--properties", "{ node.name = quant-pads.drums }", "-"]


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
    def __init__(self, *, lookahead=PIPELINE_DELAY):
        self._lookahead = lookahead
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
        self._errors = None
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
            # A file, not a pipe: nobody reads it unless pw-cat dies.
            self._errors = tempfile.TemporaryFile()
            self._proc = subprocess.Popen(
                _PW_CAT, stdin=subprocess.PIPE,
                stdout=subprocess.DEVNULL, stderr=self._errors)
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
        with self._lock:
            # Hits from while the previous mode was closing are too late.
            self._trig_q.clear()
            self._ready.clear()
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
        self._close_stream()
        with self._lock:
            self._voices.clear()
            self._trig_q.clear()
            self._ready.clear()

    def _close_stream(self) -> None:
        proc, self._proc = self._proc, None
        if self._errors is not None:
            self._errors.close()            # pw-cat holds its own copy
            self._errors = None
        if proc is None:
            return
        try:
            if proc.stdin:
                proc.stdin.close()
        except OSError:
            pass
        try:
            proc.terminate()
            proc.wait(timeout=1.0)
        except (OSError, subprocess.TimeoutExpired):
            try:
                proc.kill()
                proc.wait(timeout=1.0)
            except (OSError, subprocess.TimeoutExpired):
                pass

    # -- triggering (HID thread) ------------------------------------------------

    def trigger(self, factory, velocity: float | Callable[[], float],
                pad: int, group: int,
                pan: float, gain: float = 1.0,
                when: float | None = None) -> None:
        """factory: callable(v) -> mono ndarray. `when` is the strike's
        monotonic timestamp — the mixer schedules the voice into the
        frame it belongs to, preserving relative hit timing. `pan` runs
        from 0 (left) to 1 (right), so the middle is 0.5."""
        with self._lock:
            self._trig_q.append((factory, velocity, pad, group, pan,
                                 gain, when or time.monotonic()))
        self._render_wake.set()
        self.hits += 1

    def _render_loop(self) -> None:
        """Render off the mixer thread. Long cymbal tails can take
        several quanta, while the mixer must keep feeding pw-cat."""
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
                    # Find just the last loud sample. Materializing every
                    # matching index costs time on long cymbal tails.
                    mag = np.abs(buf)
                    peak = float(np.max(mag))
                    if peak > 0:
                        last = len(buf) - 1 - int(np.argmax(mag[::-1] > peak * 0.003))
                        end = last + int(0.02 * SR)
                        if end < len(buf):
                            fade = int(0.005 * SR)
                            buf = buf[:end].copy()
                            buf[-fade:] *= np.linspace(1.0, 0.0, fade)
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
        ahead = time.monotonic()
        while not self._stop.is_set():
            if self._proc is None or self._proc.poll() is not None:
                self._restart_stream()
                ahead = time.monotonic()
                continue
            self._feed_pipe()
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

    def _feed_pipe(self) -> None:
        """Pace at one block per quantum with feedback from the real pipe.

        At startup pw-cat can take several quanta to begin reading. Let
        excess drain before mixing more. If the device catches up, feed
        an extra block immediately to recover the jitter margin.
        """
        try:
            raw = fcntl.ioctl(self._proc.stdin, termios.FIONREAD, bytes(4))
            queued = struct.unpack("I", raw)[0] // BLOCK_BYTES
        except OSError:
            queued = 1  # fall back to one block per clock tick
        if queued >= PREFILL:
            return
        self._write_block()
        if queued == 0:
            self._write_block()

    def _restart_stream(self) -> bool:
        """Reopen the process from inside the mix loop — spawning a
        second mix thread here would double-write the stream."""
        if self._stop.is_set():
            return False
        print(f"jam engine: pw-cat died ({self._last_words()}) — restarting",
              flush=True)
        self._close_stream()
        # PipeWire may take a while to come back. Keep trying, or Jam
        # would stay silent until the next mode change.
        if self._stop.wait(0.2):
            return False
        return self._open_stream()

    def _last_words(self) -> str:
        """Exit status (negative: the signal) and the end of its stderr."""
        if self._proc is None:
            return "not running"
        try:
            self._errors.seek(max(0, self._errors.seek(0, 2) - 200))
            said = " ".join(self._errors.read().decode(errors="replace").split())
        except (OSError, ValueError, AttributeError):
            said = ""
        return f"exit {self._proc.returncode}" + (f": {said}" if said else "")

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
                # Fade stolen voices and grouped game sounds without clicks.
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
                # Live strikes start at the first uncommitted frame.
                # Preserve offsets for future game notes.
                target = f0 + int((when + self._lookahead - now) * SR)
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
                excess = sum(v.choke_frame < 0 for v in self._voices) - MAX_VOICES
                for v in self._voices:
                    if excess <= 0:
                        break
                    if v.choke_frame < 0:
                        v.choke_frame = f0
                        excess -= 1

    def scope_wave(self) -> np.ndarray:
        """Latest mono waveform for the LCD oscilloscope."""
        return self._scope

    def peaks(self) -> tuple[float, float]:
        return self._peak[0], self._peak[1]
