# Copyright (C) 2025 Krzysztof Suchcicki
# SPDX-License-Identifier: GPL-3.0-or-later

"""Drum voice synthesis for Hypr Jam — everything generated, no samples.

The classic analog voices are one object in disguise: a bridged-T
network ringing as a decaying pseudo-sinusoid when struck (Werner et
al., DAFx-14 — the 808's kick, snare, toms, rimshot, claves are that
resonator; clap, cowbell, cymbal, hats use it as a band-pass). Here
voices are rendered as arrays at trigger time: damped sinusoids
generated directly, noise shaped spectrally through the FFT — no
per-sample recursion anywhere, so a hit costs ~1ms of numpy once,
not realtime CPU.

Every function returns mono float32 at SR, already velocity-shaped.
Velocity semantics are per-voice but share a spine: harder strikes
are louder, brighter, slightly tenser (higher initial pitch) and
sometimes shorter — what a real drumhead does.
"""

from __future__ import annotations

import numpy as np

SR = 48000

_rng = np.random.default_rng()


def noise(n: int) -> np.ndarray:
    return _rng.standard_normal(n).astype(np.float32)


def _t(n: int) -> np.ndarray:
    return np.arange(n, dtype=np.float32) / SR


def exp_decay(n: int, tau_ms: float) -> np.ndarray:
    """1 -> 0 exponential; tau = time to 1/e."""
    return np.exp(-_t(n) / (tau_ms / 1000.0)).astype(np.float32)


def _amp_env(n: int, attack_ms: float, decay_ms: float) -> np.ndarray:
    """Linear-ish attack into exponential decay, anti-click."""
    env = exp_decay(n, decay_ms / 2.2)
    a = max(1, int(SR * attack_ms / 1000))
    env[:a] *= np.linspace(0, 1, a) ** 0.5
    return env.astype(np.float32)


def _damped_sine(n: int, freq: float, tau_ms: float,
                 f0_ratio: float = 1.0, sigh_ms: float = 0.0,
                 phase: float = 0.0) -> np.ndarray:
    """Decaying sinusoid; optional downward pitch 'sigh': the 808
    kick's bridged-T center frequency is pushed up for the first few
    ms by the trigger envelope, then settles — f0_ratio is the start
    multiple, sigh_ms the settle time."""
    t = _t(n)
    if sigh_ms > 0 and f0_ratio != 1.0:
        # instantaneous freq glides f*ratio -> f exponentially
        k = 1.0 + (f0_ratio - 1.0) * np.exp(-t / (sigh_ms / 1000.0))
        phase_acc = 2 * np.pi * freq * np.cumsum(k) / SR
    else:
        phase_acc = 2 * np.pi * freq * t
    return (np.sin(phase_acc + phase)
            * exp_decay(n, tau_ms)).astype(np.float32)


def shape_noise(n: int, curve: list[tuple[float, float]],
                seed_noise: np.ndarray | None = None) -> np.ndarray:
    """White noise filtered by an arbitrary magnitude curve —
    [(freq, linear gain), ...] interpolated over the rfft bins.
    Spectrally shaped noise is indistinguishable from filter-banked
    noise at drum timescales, and it is fully vectorized."""
    x = seed_noise if seed_noise is not None else noise(n)
    spec = np.fft.rfft(x)
    freqs = np.fft.rfftfreq(n, 1 / SR)
    pts = sorted(curve)
    fp = [p[1] for p in pts]
    fx = [p[0] for p in pts]
    gain = np.interp(freqs, fx, fp, left=fp[0], right=fp[-1])
    out = np.fft.irfft(spec * gain, n)
    peak = np.max(np.abs(out))
    if peak > 0:
        out = out / peak
    return out.astype(np.float32)


def _trim(x: np.ndarray, floor: float = 1e-4) -> np.ndarray:
    """Cut the silent tail — less memory, faster mixing."""
    idx = np.nonzero(np.abs(x) > floor)[0]
    if len(idx) == 0:
        return x[:256]
    end = min(len(x), idx[-1] + int(0.01 * SR))
    return x[:end]


def _norm(x: np.ndarray, peak: float = 0.95) -> np.ndarray:
    m = np.max(np.abs(x))
    return (x / m * peak).astype(np.float32) if m > 0 else x


# -- voices: v in 0..1, params per kit --------------------------------------
# Each returns mono f32. Duration heuristics keep cymbals long and
# drums tight; _trim drops what decayed to nothing.

def kick_808(v: float, tune: float = 1.0, decay: float = 1.0,
             click: float = 0.6, drive: float = 0.0) -> np.ndarray:
    """The bridged-T bass drum: pulse-struck resonator ~52Hz, pitch
    sigh from the trigger envelope, click from the pulse shaper.
    Harder strikes ring tenser (slightly higher, slightly shorter)."""
    n = int(0.9 * SR * decay)
    f = 52.0 * tune * (1.0 + 0.06 * v)
    body = _damped_sine(n, f, (320 - 60 * v) * decay,
                        f0_ratio=2.6 + 0.8 * v, sigh_ms=38)
    # pulse-shaper click: short filtered burst at the strike
    cn = int(0.012 * SR)
    c = shape_noise(cn, [(1000, 0.0), (3000, 1.0), (8000, 0.3),
                         (16000, 0.0)]) * exp_decay(cn, 2.0)
    out = body
    out[:cn] += c * click * (0.4 + 0.6 * v) * 0.5
    return _trim(_norm(out, 0.9 + 0.09 * v))


def kick_909(v: float, tune: float = 1.0, decay: float = 1.0,
             click: float = 1.0, drive: float = 0.3) -> np.ndarray:
    """Tighter, harder, more attack — pitch drop is faster and the
    click is a real transient; a bit of tanh drive by default."""
    n = int(0.7 * SR * decay)
    f = 55.0 * tune * (1.0 + 0.05 * v)
    body = _damped_sine(n, f, (240 - 40 * v) * decay,
                        f0_ratio=3.2, sigh_ms=25)
    cn = int(0.015 * SR)
    c = shape_noise(cn, [(2000, 0.0), (4500, 1.0), (10000, 0.6),
                         (16000, 0.1)]) * exp_decay(cn, 1.6)
    out = body
    out[:cn] += c * click * (0.5 + 0.5 * v) * 0.6
    if drive:
        out = np.tanh(out * (1 + 2.5 * drive)) / (1 + drive)
    return _trim(_norm(out, 0.9 + 0.09 * v))


def kick_acoustic(v: float, tune: float = 1.0, decay: float = 1.0,
                  **_: float) -> np.ndarray:
    """Membrane modes, not a resonator: the beater's thump excites
    inharmonic Bessel-ratio partials that die at different rates —
    plus the low boom mode doing most of the work. Velocity moves
    tension: hard hits start sharper and settle."""
    n = int(0.8 * SR * decay)
    f = 60.0 * tune
    modes = ((1.0, 300, 1.0), (1.59, 150, 0.35), (2.14, 90, 0.22),
             (2.65, 60, 0.1))
    out = np.zeros(n, dtype=np.float32)
    for ratio, tau, amp in modes:
        out += amp * _damped_sine(n, f * ratio * (1 + 0.08 * v),
                                  tau * decay * (1 - 0.15 * v),
                                  f0_ratio=1.0 + 0.1 * v, sigh_ms=20)
    # beater snap: felt mallet on skin — bandpassed noise transient
    cn = int(0.02 * SR)
    snap = shape_noise(cn, [(800, 0), (2200, 1), (5000, 0.5),
                            (9000, 0)]) * exp_decay(cn, 3.5)
    out[:cn] += snap * (0.25 + 0.45 * v)
    return _trim(_norm(out, 0.88 + 0.1 * v))


def snare_808(v: float, tune: float = 1.0, decay: float = 1.0,
              snappy: float = 0.7, **_: float) -> np.ndarray:
    """Two bridged-T networks (238 + 476Hz per the service manual)
    struck together, noise through a ~5kHz bandpass underneath —
    'snappy' is the wires' level."""
    n = int(0.45 * SR * decay)
    drum = (_damped_sine(n, 238 * tune, 63 * decay) +
            0.6 * _damped_sine(n, 476 * tune, 44 * decay))
    wires = shape_noise(n, [(2500, 0), (4500, 1.0), (6500, 1.0),
                            (9000, 0.2), (14000, 0)]) \
        * _amp_env(n, 0.5, 124 * decay)
    out = drum * 0.8 + wires * snappy * 0.55 * (0.5 + 0.5 * v)
    return _trim(_norm(out, 0.75 + 0.2 * v))


def snare_acoustic(v: float, tune: float = 1.0, decay: float = 1.0,
                   snappy: float = 0.8, **_: float) -> np.ndarray:
    """Head modes + the wires' broadband rattle; hard hits choke the
    head slightly and drive the wires harder — the velocity split is
    most of the realism."""
    n = int(0.5 * SR * decay)
    f = 195 * tune
    head = (_damped_sine(n, f * (1 + 0.05 * v), 70 * decay) +
            0.5 * _damped_sine(n, f * 1.59, 42 * decay) +
            0.3 * _damped_sine(n, f * 2.3, 25 * decay))
    wires = shape_noise(n, [(3000, 0), (5500, 1), (9000, 0.9),
                            (15000, 0.2)]) \
        * _amp_env(n, 0.4, (95 - 25 * v) * decay)
    crack = shape_noise(int(0.008 * SR), [(2500, 0), (4000, 1),
                                          (7000, 0.4), (10000, 0)]) \
        * exp_decay(int(0.008 * SR), 1.2)
    out = head * 0.7 + wires * snappy * (0.35 + 0.5 * v)
    out[:len(crack)] += crack * 0.8 * v
    return _trim(_norm(out, 0.75 + 0.2 * v))


def clap(v: float, tune: float = 1.0, decay: float = 1.0,
         **_: float) -> np.ndarray:
    """Many hands, not quite together: noise through a ~1kHz bandpass,
    envelope = three fast bursts then the room answering."""
    n = int(0.5 * SR * decay)
    x = shape_noise(n, [(500, 0), (1000 * tune, 1), (1400 * tune, 0.9),
                        (3000, 0)])
    env = exp_decay(n, 120 * decay)
    t = _t(n) * 1000
    for delay, amp in ((0, 1.0), (11, 0.8), (23, 0.6)):
        burst = np.exp(-((t - delay) / 3.2) ** 2) * amp
        burst[t < delay] = 0
        env += burst * 0.7
    env /= np.max(env)
    out = x * env * (0.6 + 0.4 * v)
    return _trim(_norm(out, 0.7 + 0.2 * v))


def rimshot(v: float, tune: float = 1.0, **_: float) -> np.ndarray:
    """Small struck bridged-T — wood on metal: high resonator plus a
    noise tick, very short."""
    n = int(0.09 * SR)
    body = _damped_sine(n, 1720 * tune, 18) \
        + 0.4 * _damped_sine(n, 520 * tune, 12)
    tick = shape_noise(n, [(2000, 0), (5000, 1), (9000, 0.3),
                           (14000, 0)]) * exp_decay(n, 4)
    return _trim(_norm(body * 0.7 + tick * 0.5 * (0.4 + 0.6 * v),
                       0.65 + 0.25 * v))


def claves(v: float, tune: float = 1.0, **_: float) -> np.ndarray:
    n = int(0.1 * SR)
    body = _damped_sine(n, 2600 * tune, 22) \
        + 0.3 * _damped_sine(n, 3100 * tune, 15)
    return _trim(_norm(body, 0.6 + 0.25 * v))


def cowbell(v: float, tune: float = 1.0, decay: float = 1.0,
            **_: float) -> np.ndarray:
    """808: two ring-modulated square pairs (800/540Hz-ish ratios)
    through the shared bandpass — metallic beating is the point."""
    n = int(0.45 * SR * decay)
    t = _t(n)
    f1, f2 = 800 * tune, 540 * tune
    sq = lambda f: np.sign(np.sin(2 * np.pi * f * t))
    mod = sq(f1) * sq(f2)
    ring = np.sign(np.sin(2 * np.pi * (f1 + f2) * t / 2)) * mod
    env = exp_decay(n, 130 * decay * (1 - 0.2 * v))
    bp = shape_noise(n, [(700, 0.3), (1100, 1), (1600, 0.6),
                         (4000, 0.1)], seed_noise=None)
    out = ring * env * 0.6 + mod * env * 0.4
    # bandpass-ish shaping via fft magnitude
    spec = np.fft.rfft(out)
    freqs = np.fft.rfftfreq(n, 1 / SR)
    gain = np.interp(freqs, [0, 500, 900, 2000, 5000, 10000],
                     [0, 0.3, 1.0, 0.8, 0.25, 0.05])
    out = np.fft.irfft(spec * gain, n).astype(np.float32)
    return _trim(_norm(out, 0.6 + 0.25 * v))


def _square_bank(n: int, freqs: tuple[float, ...]) -> np.ndarray:
    """The 808 cymbal's heart: six detuned Schmitt-trigger squares."""
    t = _t(n)
    out = np.zeros(n, dtype=np.float32)
    for f in freqs:
        ph = _rng.uniform(0, 2 * np.pi)
        out += np.sign(np.sin(2 * np.pi * f * t + ph))
    return out / len(freqs)


_CYMBAL_SQUARES = (204.7, 310.1, 363.4, 420.9, 542.8, 717.1)


def hat_closed(v: float, tune: float = 1.0, decay: float = 1.0,
               **_: float) -> np.ndarray:
    """Six squares highpassed; closed = the pedal cutting the ring."""
    n = int(0.06 * SR)
    x = _square_bank(n, tuple(f * tune for f in _CYMBAL_SQUARES))
    spec = np.fft.rfft(x)
    freqs = np.fft.rfftfreq(n, 1 / SR)
    gain = np.interp(freqs, [0, 6000, 8000, 16000], [0, 0.4, 1.0, 1.0])
    x = np.fft.irfft(spec * gain, n).astype(np.float32)
    env = exp_decay(n, 11 * decay)
    return _trim(_norm(x * env * (0.7 + 0.3 * v), 0.55 + 0.25 * v))


def hat_open(v: float, tune: float = 1.0, decay: float = 1.0,
             **_: float) -> np.ndarray:
    n = int(0.5 * SR * decay)
    x = _square_bank(n, tuple(f * tune for f in _CYMBAL_SQUARES))
    spec = np.fft.rfft(x)
    freqs = np.fft.rfftfreq(n, 1 / SR)
    gain = np.interp(freqs, [0, 6000, 8000, 16000], [0, 0.4, 1.0, 1.0])
    x = np.fft.irfft(spec * gain, n).astype(np.float32)
    env = exp_decay(n, 95 * decay)
    return _trim(_norm(x * env * (0.7 + 0.3 * v), 0.55 + 0.25 * v))


def cymbal(v: float, tune: float = 1.0, decay: float = 1.0,
           sustain: float = 1.6, **_: float) -> np.ndarray:
    """Ride/crash family: the square bank plus inharmonic shimmer
    modes, long exponential wash."""
    n = int(sustain * SR * decay)
    x = _square_bank(n, tuple(f * tune for f in _CYMBAL_SQUARES))
    for ratio, tau in ((1.0, 900), (1.37, 700), (1.83, 500)):
        x += 0.25 * _damped_sine(n, 4200 * ratio * tune, tau)
    spec = np.fft.rfft(x)
    freqs = np.fft.rfftfreq(n, 1 / SR)
    gain = np.interp(freqs, [0, 4500, 6000, 9000, 16000],
                     [0, 0.3, 1.0, 0.9, 0.7])
    x = np.fft.irfft(spec * gain, n).astype(np.float32)
    env = _amp_env(n, 1.0, 500 * decay)
    return _trim(_norm(x * env * (0.65 + 0.35 * v), 0.6 + 0.25 * v))


def tom(v: float, tune: float = 1.0, decay: float = 1.0,
        pitch: float = 1.0, **_: float) -> np.ndarray:
    """Bridged-T drum with a milder sigh than the kick — pitch set
    per pad (high/mid/low)."""
    n = int(0.5 * SR * decay)
    f = 130 * pitch * tune * (1 + 0.05 * v)
    body = _damped_sine(n, f, (150 - 20 * v) * decay,
                        f0_ratio=1.6, sigh_ms=30)
    cn = int(0.008 * SR)
    c = shape_noise(cn, [(1500, 0), (3500, 1), (7000, 0)]) \
        * exp_decay(cn, 1.8)
    out = body
    out[:cn] += c * 0.3 * v
    return _trim(_norm(out, 0.75 + 0.2 * v))


def tom_acoustic(v: float, tune: float = 1.0, decay: float = 1.0,
                 pitch: float = 1.0, **_: float) -> np.ndarray:
    n = int(0.55 * SR * decay)
    f = 140 * pitch * tune
    out = np.zeros(n, dtype=np.float32)
    for ratio, tau, amp in ((1.0, 160, 1.0), (1.59, 95, 0.4),
                            (2.14, 55, 0.2)):
        out += amp * _damped_sine(n, f * ratio * (1 + 0.06 * v),
                                  tau * decay, f0_ratio=1.15,
                                  sigh_ms=25)
    cn = int(0.01 * SR)
    stick = shape_noise(cn, [(1200, 0), (3000, 1), (6000, 0)]) \
        * exp_decay(cn, 2.0)
    out[:cn] += stick * 0.35 * v
    return _trim(_norm(out, 0.75 + 0.2 * v))


def conga(v: float, tune: float = 1.0, pitch: float = 1.0,
          **_: float) -> np.ndarray:
    """Skin membrane, stronger modes than a tom, slap transient."""
    n = int(0.4 * SR)
    f = 230 * pitch * tune
    out = (_damped_sine(n, f * (1 + 0.05 * v), 120) +
           0.45 * _damped_sine(n, f * 1.6, 70) +
           0.2 * _damped_sine(n, f * 2.2, 40))
    cn = int(0.012 * SR)
    slap = shape_noise(cn, [(2000, 0), (4500, 1), (8000, 0)]) \
        * exp_decay(cn, 2.2)
    out[:cn] += slap * 0.4 * v
    return _trim(_norm(out, 0.7 + 0.2 * v))


def shaker(v: float, tune: float = 1.0, decay: float = 1.0,
           **_: float) -> np.ndarray:
    """Seeds in a gourd: bandpassed noise with a fast attack swell —
    the shake is the envelope, not the hit."""
    n = int(0.14 * SR * decay)
    x = shape_noise(n, [(3500, 0), (5500 * tune, 1), (8000, 0.8),
                        (12000, 0)])
    env = _amp_env(n, 18, 60 * decay)
    return _trim(_norm(x * env, 0.5 + 0.3 * v))


def tambourine(v: float, tune: float = 1.0, **_: float) -> np.ndarray:
    """Skin slap + jingle: noise burst plus sparse inharmonic metal
    modes that ring a touch longer."""
    n = int(0.25 * SR)
    jingles = np.zeros(n, dtype=np.float32)
    for f in (6800, 8900, 11200, 13400):
        jingles += _damped_sine(n, f * tune, 55) * _rng.uniform(0.5, 1)
    skin = shape_noise(n, [(2000, 0), (4000, 1), (7000, 0)]) \
        * exp_decay(n, 18)
    out = jingles * 0.5 + skin * 0.6 * (0.5 + 0.5 * v)
    return _trim(_norm(out, 0.55 + 0.3 * v))


def zap(v: float, tune: float = 1.0, pitch: float = 1.0,
        **_: float) -> np.ndarray:
    """Toybox: laser chirp — fast exponential pitch dive."""
    n = int(0.3 * SR)
    t = _t(n)
    k = np.exp(-t / 0.09)
    phase = 2 * np.pi * 2400 * pitch * tune * np.cumsum(
        0.2 + 1.8 * k) / SR
    out = np.sin(phase) * exp_decay(n, 110) \
        + 0.3 * np.sign(np.sin(phase)) * exp_decay(n, 60)
    return _trim(_norm(out.astype(np.float32), 0.6 + 0.3 * v))


def blip(v: float, tune: float = 1.0, pitch: float = 1.0,
         **_: float) -> np.ndarray:
    """Toybox: FM-ish percussive blip — carrier with a decaying
    modulation index sweep."""
    n = int(0.22 * SR)
    t = _t(n)
    fc = 700 * pitch * tune
    fm = 2.3 * fc
    idx = 6 * np.exp(-t / 0.03)
    phase = 2 * np.pi * fc * t + idx * np.sin(2 * np.pi * fm * t)
    out = np.sin(phase) * exp_decay(n, 85)
    return _trim(_norm(out.astype(np.float32), 0.6 + 0.3 * v))
