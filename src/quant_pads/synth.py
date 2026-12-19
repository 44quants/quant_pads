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


def _fast_n(n: int) -> int:
    """Round up to a 5-smooth size — pocketfft factorizes, and a length
    with a large prime factor (101 in 43632 = 16*3*909, say) costs
    several times the transform of a slightly longer smooth one."""
    best = n
    while True:
        m = best
        for p in (2, 3, 5):
            while m % p == 0:
                m //= p
        if m == 1:
            return best
        best += 1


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
    if m > 0:
        x = x / m * peak
    # anti-click: a drum's attack is fast but never discontinuous —
    # noise voices especially start at arbitrary amplitude, and a
    # sample-zero step is a cheap digital click on every hit.
    # raised cosine over 16 samples (0.33ms): inaudible as time,
    # decisive as cleanup
    n = min(16, len(x))
    if n > 1:
        x = x.copy()
        ramp = (0.5 - 0.5 * np.cos(np.pi * np.arange(n) / n)
                ).astype(np.float32)
        x[:n] *= ramp
    return x.astype(np.float32)


# -- voices: v in 0..1, params per kit --------------------------------------
# Each returns mono f32. Duration heuristics keep cymbals long and
# drums tight; _trim drops what decayed to nothing.

def _ring(n: int, freq: float, tau_ms: float,
          sigh: float = 0.0, sigh_ms: float = 300.0,
          knock_ms: float = 0.0, phase0: float = 0.0) -> np.ndarray:
    """The bridged-T resonator as a decaying sinusoid, faithful to the
    808 measurements: `sigh` is the fractional pitch rise at strike
    amplitude, leaking away over sigh_ms (R161 in the real circuit —
    up to ~16% on a fully accented hit); `knock_ms` is the first half
    cycle at twice the frequency — the three transistors that make
    'a punchier crisp bass' for ~4ms."""
    t = _t(n)
    inst = np.full(n, freq, dtype=np.float64)
    if sigh > 0:
        inst *= 1.0 + sigh * np.exp(-t / (sigh_ms / 1000.0))
    if knock_ms > 0:
        inst[:int(SR * knock_ms / 1000)] = freq * 2 * (1 + sigh)
    phase = 2 * np.pi * np.cumsum(inst) / SR + phase0
    return (np.sin(phase) * exp_decay(n, tau_ms)).astype(np.float32)


def kick_808(v: float, tune: float = 1.0, decay: float = 1.0,
             attack: float = 0.5, drive: float = 0.0) -> np.ndarray:
    """Measured against the 808 service notes (simonklee.dk's manual
    measurements): rings near 55Hz, first half cycle doubled for 4ms,
    sigh up to 16% at full accent leaking over ~a second, middle decay
    falls 20dB in 300ms. Accent is loud: +9dB at full — velocity maps
    steeply."""
    # the ring is 50dB down at tau*5.81 — beyond that is render cost
    # without sound; 1.1s stays the musical ceiling
    n = _fast_n(min(int(1.1 * SR * decay),
                        int((130 * decay * 5.81 + 25) / 1000 * SR)))
    f = 55.0 * tune
    body = _ring(n, f, 130 * decay, sigh=0.05 + 0.11 * v, sigh_ms=350,
                 knock_ms=4.0)
    # pulse shaper's click contribution, levelled by `attack`
    cn = int(0.008 * SR)
    c = shape_noise(cn, [(1500, 0.0), (3500, 1.0), (7000, 0.4),
                         (12000, 0.0)]) * exp_decay(cn, 1.8)
    out = body
    out[:cn] += c * attack * (0.3 + 0.7 * v) * 0.35
    return _trim(_norm(out, 0.55 + 0.4 * v))


def kick_909(v: float, tune: float = 1.0, decay: float = 1.0,
             click: float = 1.0, drive: float = 0.3) -> np.ndarray:
    """Tighter, harder, more attack — pitch drop is faster and the
    click is a real transient; a bit of tanh drive by default."""
    n = int(0.7 * SR * decay)
    f = 55.0 * tune
    body = _ring(n, f, (200 - 40 * v) * decay,
                 sigh=0.08 + 0.12 * v, sigh_ms=90, knock_ms=3.0)
    cn = int(0.015 * SR)
    c = shape_noise(cn, [(2000, 0.0), (4500, 1.0), (10000, 0.6),
                         (16000, 0.1)]) * exp_decay(cn, 1.6)
    out = body
    out[:cn] += c * click * (0.5 + 0.5 * v) * 0.6
    if drive:
        out = np.tanh(out * (1 + 2.5 * drive)) / (1 + drive)
    return _trim(_norm(out, 0.55 + 0.4 * v))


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
              snappy: float = 0.5, tone: float = 0.5,
              **_: float) -> np.ndarray:
    """Service-manual exact: two bridged-T networks at 238/476Hz,
    lower dying to a tenth in 63ms (tau 27), upper in 44 (tau 19),
    wires' noise at ~5kHz falling to a tenth in 124ms (tau 54).
    tone is the networks' balance: 19dB down at 0, level at 100."""
    n = int(0.45 * SR * decay)
    ratio = 0.11 + 0.89 * tone           # 19dB down .. unity
    drum = (_ring(n, 238 * tune, 27 * decay, sigh=0.04 + 0.06 * v) +
            ratio * _ring(n, 476 * tune, 19 * decay,
                          sigh=0.04 + 0.06 * v))
    wires = shape_noise(n, [(2500, 0), (4500, 1.0), (6500, 1.0),
                            (9000, 0.2), (14000, 0)]) \
        * _amp_env(n, 0.5, 54 * decay)
    # snappy 0..1: silence .. noise level with the drum (+1dB)
    out = drum * 0.9 + wires * (snappy ** 1.5) * 0.9 * (0.6 + 0.4 * v)
    return _trim(_norm(out, 0.5 + 0.4 * v))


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
    """Noise through a ~1kHz bandpass into two parallel VCAs: one
    retriggered — three strikes 11ms apart each dying in 6ms, many
    hands not quite together — one slow: the room, to a tenth in
    120ms. Loudest voice of the machine, ~5dB over the kick."""
    n = int(0.5 * SR * decay)
    x = shape_noise(n, [(500, 0), (1000 * tune, 1), (1400 * tune, 0.9),
                        (3000, 0)])
    # the retriggered VCA dominates the first 30ms — the rattly clap
    # character is bursts standing ~3:1 over the room tail
    env = 0.3 * exp_decay(n, 52 * decay)
    for off, amp in ((0, 1.0), (0.011, 0.85), (0.022, 0.7)):
        start = int(off * SR)
        env[start:] += amp * exp_decay(n - start, 2.6)
    out = x * env * (0.7 + 0.3 * v)
    return _trim(_norm(out, 0.8 + 0.2 * v))


def rimshot(v: float, tune: float = 1.0, **_: float) -> np.ndarray:
    """Two networks at 1670/455Hz struck and stopped within 10ms —
    the shortest sound the 808 makes; the swing-type VCA bends the
    peaks, adding harmonics. High-passed at 300Hz: clicks, not thumps."""
    n = int(0.1 * SR)
    ring = (_ring(n, 1670 * tune, 4.3) +
            0.45 * _ring(n, 455 * tune, 4.3))
    tick = shape_noise(n, [(2000, 0), (5000, 1), (9000, 0.3),
                           (14000, 0)]) * exp_decay(n, 2.0)
    out = np.tanh((ring * 0.9 + tick * 0.35) * 1.7).astype(np.float32)
    return _trim(_norm(out, 0.65 + 0.25 * v))


def claves(v: float, tune: float = 1.0, **_: float) -> np.ndarray:
    """One network at 2500Hz, to a tenth in 25-35ms — a hard, high,
    wooden note."""
    n = int(0.12 * SR)
    body = _ring(n, 2500 * tune, 13)
    return _trim(_norm(body, 0.6 + 0.25 * v))


def cowbell(v: float, tune: float = 1.0, decay: float = 1.0,
            **_: float) -> np.ndarray:
    """Two square waves at 540/800Hz summed through the ~1.1kHz
    bandpass — the clank is their clash, not ring modulation. The
    envelope drops 12dB in the first 20ms then ~27dB/100ms."""
    n = int(0.4 * SR * decay)
    t = _t(n)
    ph1, ph2 = _rng.uniform(0, 2 * np.pi, 2)
    sq = (np.sign(np.sin(2 * np.pi * 540 * tune * t + ph1)) +
          np.sign(np.sin(2 * np.pi * 800 * tune * t + ph2)))
    out = sq.astype(np.float32)
    # bandpass shaping around 1.1kHz
    spec = np.fft.rfft(out)
    freqs = np.fft.rfftfreq(n, 1 / SR)
    gain = np.interp(freqs, [0, 500, 1100, 2000, 5000, 10000],
                     [0.02, 0.35, 1.0, 0.75, 0.25, 0.05])
    out = np.fft.irfft(spec * gain, n).astype(np.float32)
    # two-stage envelope: fast first 20ms, slower tail
    n1 = int(0.02 * SR)
    env = np.empty(n, dtype=np.float32)
    env[:n1] = np.linspace(1.0, 0.25, n1)
    env[n1:] = 0.25 * exp_decay(n - n1, 32 * decay)
    return _trim(_norm(out * env, 0.6 + 0.25 * v))


def _square_bank(n: int, freqs: tuple[float, ...]) -> np.ndarray:
    """The 808 cymbal's heart: six detuned Schmitt-trigger squares."""
    t = _t(n)
    out = np.zeros(n, dtype=np.float32)
    for f in freqs:
        ph = _rng.uniform(0, 2 * np.pi)
        out += np.sign(np.sin(2 * np.pi * f * t + ph))
    return out / len(freqs)


# The bank costs more than anything else in a metal render (six
# sign/sin passes over the whole tail) — but it depends only on the
# frequencies, not the hit. Cached per tuning and grown on demand;
# each hit reads from a random offset, which is exactly what the real
# machine does: its free-running oscillators keep their phase
# relationships and the strike catches them mid-cycle. First hit after
# a tune-knob turn pays the build, every hit after that is free.
_BANK_CACHE: dict[tuple[float, ...], np.ndarray] = {}
_BANK_PAD = int(0.35 * SR)     # random-phase headroom per hit


def _square_bank_cached(n: int, freqs: tuple[float, ...]) -> np.ndarray:
    need = n + _BANK_PAD
    buf = _BANK_CACHE.get(freqs)
    if buf is None or len(buf) < need:
        buf = _square_bank(max(need, int(2.5 * SR)), freqs)
        if len(_BANK_CACHE) >= 6:
            _BANK_CACHE.clear()     # knob twiddling mustn't leak memory
        _BANK_CACHE[freqs] = buf
    off = int(_rng.integers(0, _BANK_PAD))
    return buf[off:off + n]


# The six Schmitt-trigger squares, as measured by Werner, Abel & Smith
# (ICMC 2014): four fixed by their parts, two factory-trimmed to the
# cowbell's pair.
_CYMBAL_SQUARES = (205.3, 304.4, 369.6, 522.7, 540.0, 800.0)


def _metal(n: int, tune: float, bandpass: float) -> np.ndarray:
    """Square bank through the accentuating bandpasses — the 808's
    metal trick: overtones kept, fundamentals cut, so the ear hears
    no note, only metal. The low cut is steep: measured target is
    everything below 1.5kHz ~20dB under the rest."""
    x = _square_bank_cached(n, tuple(f * tune for f in _CYMBAL_SQUARES))
    spec = np.fft.rfft(x)
    freqs = np.fft.rfftfreq(n, 1 / SR)
    bp = bandpass
    gain = np.interp(freqs,
                     [0, bp * 0.2, bp * 0.45, bp, bp * 2.1, bp * 3.2,
                      16000],
                     [0.0, 0.015, 0.2, 1.0, 0.85, 0.5, 0.35])
    return np.fft.irfft(spec * gain, n).astype(np.float32)


def hat_closed(v: float, tune: float = 1.0, decay: float = 1.0,
               **_: float) -> np.ndarray:
    """The metal's upper band at 7.1kHz through a 7kHz high-pass —
    closed is the pedal cutting the ring to a tenth in ~25ms."""
    n = int(0.08 * SR)
    x = _metal(n, tune, 7100)
    env = exp_decay(n, 11 * decay)
    return _trim(_norm(x * env * (0.7 + 0.3 * v), 0.55 + 0.25 * v))


def hat_open(v: float, tune: float = 1.0, decay: float = 1.0,
             **_: float) -> np.ndarray:
    n = int(0.5 * SR * decay)
    x = _metal(n, tune, 7100)
    env = exp_decay(n, 95 * decay)
    return _trim(_norm(x * env * (0.7 + 0.3 * v), 0.55 + 0.25 * v))


def cymbal(v: float, tune: float = 1.0, decay: float = 1.0,
           sustain: float = 1.6, **_: float) -> np.ndarray:
    """The square bank split into three bands — high-passed at 2k,
    4.5k, 10.5k — each with its own envelope: the highest dies within
    150ms whatever decay says (the sizzle), the middle at 70% of the
    low, the low carrying the wash. Middle decay falls 20dB in 0.8s."""
    low_tau = (350 / 2.3) * decay
    # render only what you can hear: the wash envelope is 50dB down —
    # lost in any jam — at tau*5.81, so the classic sustain*decay
    # buffer over-renders ~1.8x. At extreme decay-knob settings this
    # is the difference between metal that keeps up and metal that's
    # audibly late. sustain stays as the musical ceiling.
    n = _fast_n(min(int(sustain * SR * decay),
                    int((low_tau * 5.81 + 25) / 1000 * SR)))
    x = _square_bank_cached(n, tuple(f * tune for f in _CYMBAL_SQUARES))
    spec = np.fft.rfft(x)
    freqs = np.fft.rfftfreq(n, 1 / SR)
    # accentuate overtones, cut fundamentals — nothing below 1.5k
    base = np.interp(freqs, [0, 1400, 3440, 7100, 12000],
                     [0.0, 0.02, 1.0, 0.9, 0.6])
    # the three bands, split spectrally in one pass — masks compose
    # with the base curve, so this is 1 rfft + 3 irfft total and the
    # crash doesn't keep the render thread (a dropout's worth of FFT)
    hp2 = np.clip((freqs / 2000) ** 2, 0, 1)
    hp45 = np.clip((freqs / 4500) ** 2, 0, 1)
    low = np.fft.irfft(spec * base * (1 - hp2), n).astype(np.float32)
    mid = np.fft.irfft(spec * base * (hp2 - hp2 * hp45), n).astype(np.float32)
    high = np.fft.irfft(spec * base * hp2 * hp45, n).astype(np.float32)
    out = (low * exp_decay(n, low_tau) +
           mid * exp_decay(n, low_tau * 0.7) +
           high * exp_decay(n, 65))
    return _trim(_norm(np.tanh(out * 1.4) * (0.65 + 0.35 * v),
                       0.55 + 0.25 * v))


def tom(v: float, tune: float = 1.0, decay: float = 1.0,
        pitch: float = 1.0, **_: float) -> np.ndarray:
    """The bass drum's network tuned higher: sigh starts ~5% high,
    up to 20% at full velocity — the drop IS the 808 tom sound.
    Noise ~30dB under the drum is the artificial reverb breath."""
    n = int(0.5 * SR * decay)
    f = 130 * pitch * tune
    # higher networks damp sooner: service-manual taus fit 8000/f —
    # 185Hz falls to a tenth in 100ms, 135 in 130, 90 in 200
    tau = min(120.0, 8000.0 / f) * decay * (1 - 0.1 * v)
    body = _ring(n, f, tau,
                 sigh=0.05 + 0.15 * v, sigh_ms=120, knock_ms=4.0)
    breath = shape_noise(n, [(0, 0.4), (1500, 1), (3000, 0.2),
                             (6000, 0)]) * exp_decay(n, 110 * decay)
    out = body + breath * 0.03
    return _trim(_norm(out, 0.6 + 0.3 * v))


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
    """The 808 swaps the tom network for smaller parts: rings higher
    and shorter (hi/mid/lo at 400/280/185Hz), sighs less, no noise
    under it. pitch scales around the mid conga; slap transient on top."""
    n = int(0.45 * SR)
    f = 280 * pitch * tune
    out = (_ring(n, f, 43, sigh=0.02 + 0.05 * v, sigh_ms=60) +
           0.4 * _ring(n, f * 1.55, 25, sigh=0.02))
    cn = int(0.012 * SR)
    slap = shape_noise(cn, [(2000, 0), (4500, 1), (8000, 0)]) \
        * exp_decay(cn, 2.2)
    out[:cn] += slap * 0.35 * v
    return _trim(_norm(out, 0.6 + 0.25 * v))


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


VOICES = {
    "kick_808": kick_808, "kick_909": kick_909,
    "kick_acoustic": kick_acoustic,
    "snare_808": snare_808, "snare_acoustic": snare_acoustic,
    "clap": clap, "rimshot": rimshot, "claves": claves,
    "cowbell": cowbell, "hat_closed": hat_closed, "hat_open": hat_open,
    "cymbal": cymbal, "tom": tom, "tom_acoustic": tom_acoustic,
    "conga": conga, "shaker": shaker, "tambourine": tambourine,
    "zap": zap, "blip": blip,
}
