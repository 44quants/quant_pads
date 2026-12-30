# Copyright (C) 2026 Krzysztof Suchcicki
# SPDX-License-Identifier: AGPL-3.0-or-later

"""Jam voices — drum synthesis and recorded instruments.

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

from pathlib import Path

import numpy as np

SR = 48000

_rng = np.random.default_rng()


# White noise is white noise: a long cached field read at random
# offsets is statistically identical to fresh generation per hit,
# and costs a memory copy instead of a gaussian draw (~1.3ms at
# cymbal lengths — the single biggest line item in a metal render).
# Overlaps between hits are partial and spectrally shaped beyond
# recognition; the field is 10s so collisions are rare anyway.
_NOISE_FIELD = _rng.standard_normal(int(10 * SR)).astype(np.float32)


def noise(n: int) -> np.ndarray:
    if n >= len(_NOISE_FIELD):
        return _rng.standard_normal(n).astype(np.float32)
    off = int(_rng.integers(0, len(_NOISE_FIELD) - n))
    return _NOISE_FIELD[off:off + n].copy()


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
    """Cut the silent tail — less memory, faster mixing. And fade the
    cut to zero: playback hard-stops at the buffer end, so a voice
    still ringing there steps to silence in one sample — a click on
    EVERY hit, the crackle a hit sequence never stops making (808
    voices were immune by sizing their buffers 50dB down; fixed-length
    voices were not). A raised cosine over the final 15ms is inaudible
    as truncation — the level there is already tens of dB down — and
    decisive as cleanup."""
    tail = np.abs(x[::-1]) > floor
    if not tail.any():
        return x[:256]
    last = len(x) - 1 - int(tail.argmax())
    end = min(len(x), last + int(0.01 * SR))
    x = x[:end].copy()
    nf = min(int(0.015 * SR), len(x) // 2)
    if nf > 1:
        x[-nf:] *= (0.5 + 0.5 * np.cos(np.pi * np.arange(nf) / nf)
                    ).astype(np.float32)
    return x


def _norm(x: np.ndarray, peak: float = 0.95) -> np.ndarray:
    m = np.max(np.abs(x))
    if m > 0:
        x = x * (peak / m)
    else:
        x = x.copy()
    # anti-click: a drum's attack is fast but never discontinuous —
    # noise voices especially start at arbitrary amplitude, and a
    # sample-zero step is a cheap digital click on every hit.
    # raised cosine over 16 samples (0.33ms): inaudible as time,
    # decisive as cleanup
    n = min(16, len(x))
    if n > 1:
        ramp = (0.5 - 0.5 * np.cos(np.pi * np.arange(n) / n)
                ).astype(np.float32)
        x[:n] *= ramp
    return x.astype(np.float32, copy=False)


# -- naturalness infrastructure ----------------------------------------------
# What makes synthesized drums scream "computer" is not the parts but
# the perfection: every hit identical, every envelope exact, and a
# vacuum where the room should be. Real drums vary — stick lands in a
# slightly different spot, tension fluctuates — and they sound IN a
# space. Two cheap, fully-vectorized fixes baked into render time.


def _vary(depth: float = 1.0) -> tuple[float, float]:
    """Per-hit round-robin micro-variation: (pitch_mult, decay_mult).
    A drummer never hits the same way twice; a sampler that does is
    the machine-gun effect. ±1% pitch and ±5% decay are each inaudible
    solo and decisive in a roll. depth scales for voices that should
    stay machine-tight (808) vs human (acoustic)."""
    pitch = float(np.exp(_rng.normal(0, 0.006 * depth)))
    dec = float(np.exp(_rng.normal(0, 0.045 * depth)))
    return pitch, dec


def _room_ir(n: int = int(0.09 * SR)) -> np.ndarray:
    """Small-room impulse response: the direct sound's neighbours —
    a few discrete early reflections inside 30ms (floor, walls, the
    kit itself) then a dense exponentially-decaying diffuse tail.
    Lengths and levels shaped by ear-in-the-literature: ERs -12..-18dB,
    tail RT60-ish 120ms, bandpassed — rooms don't reflect much air."""
    ir = np.zeros(n, dtype=np.float64)
    t = _t(n)
    # early reflections: discrete taps, diminishing
    for ms, amp in ((4.7, 0.42), (8.9, 0.34), (13.1, 0.28), (19.7, 0.22),
                    (27.3, 0.16)):
        ir[int(ms / 1000 * SR)] += amp
    # diffuse tail: decaying noise, tau ~25ms, under the ERs
    tail = noise(n).astype(np.float64) * np.exp(-t / 0.025)
    tail *= 0.045
    # fade the tail in after the ERs so the dense part doesn't
    # smear the attack
    fade = np.clip((t - 0.012) / 0.012, 0, 1)
    ir += tail * fade
    # bandpass the room: energy roughly 250-6000 — real rooms are dark
    spec = np.fft.rfft(ir)
    freqs = np.fft.rfftfreq(n, 1 / SR)
    gain = np.interp(freqs, [0, 180, 300, 2500, 6000, 9000],
                     [0.0, 0.4, 1.0, 1.0, 0.35, 0.0])
    ir = np.fft.irfft(spec * gain, n)
    # Unit energy keeps the wet/dry ratio predictable for broadband hits.
    # Peak normalization amplified the diffuse tail by roughly 9x.
    return (ir / np.linalg.norm(ir)).astype(np.float32)


_ROOM = _room_ir()
_ROOM_SPEC: np.ndarray | None = None


def roomify(x: np.ndarray, amount: float) -> np.ndarray:
    """Bake a small room into a voice at render time — convolution is
    linear, so convolving each voice with the same IR is EXACTLY the
    mix played in that room, and it costs nothing realtime. amount is
    the wet level relative to dry (0.1-0.2 is a small live room)."""
    if amount <= 0.001:
        return x
    global _ROOM_SPEC
    n = len(x) + len(_ROOM) - 1
    nf = _fast_n(n)
    if _ROOM_SPEC is None or len(_ROOM_SPEC) != nf // 2 + 1:
        _ROOM_SPEC = np.fft.rfft(_ROOM, nf)
    wet = np.fft.irfft(np.fft.rfft(x, nf) * _ROOM_SPEC, nf)[:len(x)]
    return (x + wet.astype(np.float32) * amount).astype(np.float32)


def roomify_attack(x: np.ndarray, amount: float,
                   window_ms: float = 150.0) -> np.ndarray:
    """Room where the ear can hear it: the transient and early body.
    Convolving a whole ring-out doubles the FFT size for a diffuse
    improvement nobody can hear under the tail itself. The wet part
    is crossfaded out over the window's last 30ms — a hard wet/dry
    switch clicks at the boundary (measured: steps up to 0.18)."""
    if amount <= 0.001:
        return x
    k = min(len(x), int(window_ms / 1000 * SR))
    wet = roomify(x[:k], amount)
    fade = min(k, int(0.03 * SR))
    ramp = (0.5 + 0.5 * np.cos(np.pi * np.arange(fade) / fade)
            ).astype(np.float32)
    out = x.copy()
    wetpart = wet[:k] - x[:k]          # the room's contribution only
    wetpart[k - fade:] *= ramp
    out[:k] += wetpart
    return out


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
             attack: float = 0.5, drive: float = 0.0, **_: float) -> np.ndarray:
    """Measured against the 808 service notes (simonklee.dk's manual
    measurements): rings near 55Hz, first half cycle doubled for 4ms,
    sigh up to 16% at full accent leaking over ~a second, middle decay
    falls 20dB in 300ms. Accent is loud: +9dB at full — velocity maps
    steeply."""
    # the ring is 50dB down at tau*5.81 — beyond that is render cost
    # without sound; 1.1s stays the musical ceiling
    pv, dv = _vary(0.45)
    n = _fast_n(min(int(1.1 * SR * decay),
                        int((130 * decay * 5.81 + 25) / 1000 * SR)))
    f = 55.0 * tune * pv
    body = _ring(n, f, 130 * decay * dv, sigh=0.05 + 0.11 * v,
                 sigh_ms=350, knock_ms=4.0)
    # pulse shaper's click contribution, levelled by `attack`
    cn = int(0.008 * SR)
    c = shape_noise(cn, [(1500, 0.0), (3500, 1.0), (7000, 0.4),
                         (12000, 0.0)]) * exp_decay(cn, 1.8)
    out = body
    out[:cn] += c * attack * (0.3 + 0.7 * v) * 0.35
    if drive:
        out = np.tanh(out * (1 + drive))
    return _trim(_norm(out, 0.55 + 0.4 * v))


def kick_909(v: float, tune: float = 1.0, decay: float = 1.0,
             click: float = 1.0, drive: float = 0.3, **_: float) -> np.ndarray:
    """Tighter, harder, more attack — pitch drop is faster and the
    click is a real transient; a bit of tanh drive by default."""
    pv, dv = _vary(0.45)
    # sized like the 808: the ring is 50dB down at tau*5.81 — a fixed
    # 0.7s cut the 180ms tau at 2.5% amplitude, still ringing
    tau = (200 - 40 * v) * decay * dv
    n = _fast_n(min(int(1.1 * SR * decay),
                    int((tau * 5.81 + 25) / 1000 * SR)))
    f = 55.0 * tune * pv
    body = _ring(n, f, tau,
                 sigh=0.08 + 0.12 * v, sigh_ms=90, knock_ms=3.0)
    cn = int(0.015 * SR)
    c = shape_noise(cn, [(2000, 0.0), (4500, 1.0), (10000, 0.6),
                         (16000, 0.1)]) * exp_decay(cn, 1.6)
    out = body
    out[:cn] += c * click * (0.5 + 0.5 * v) * 0.6
    if drive:
        out = np.tanh(out * (1 + 2.5 * drive)) / (1 + drive)
    return _trim(_norm(out, 0.55 + 0.4 * v))


def _head_attack(out: np.ndarray, f: float, v: float) -> None:
    """Short upper modes excited differently as the contact point moves."""
    n = min(len(out), int(0.085 * SR))
    position = _rng.uniform(0.08, 0.36)
    for ratio, tau in ((3.91, 19), (5.24, 14), (7.36, 10), (9.63, 7)):
        weight = np.cos(position * ratio)
        out[:n] += (0.08 + 0.17 * v) * weight * _damped_sine(
            n, f * ratio, tau, f0_ratio=1.04 + 0.11 * v, sigh_ms=6)


def kick_acoustic(v: float, tune: float = 1.0, decay: float = 1.0,
                  room: float = 0.16, **_: float) -> np.ndarray:
    """A real membrane, after the Synth Secrets physics (Gordon Reid,
    SoS Jan 2002): the modes are quasi-harmonic — evenly spaced but
    shifted off integer ratios; the lowest mode is DOUBLED (the two
    membranes coupled through the trapped air produce two frequencies
    for the 0,1 mode) and the few-Hz beat between them is the slow
    organic wobble no single sine ever has. The pitch drop is
    quadratic in strike force — displacement stretches the membrane
    by its square, so hard hits start sharper and bend down more:
    velocity IS the pitch envelope depth. Plus round-robin variation
    and a small room baked in."""
    pv, dv = _vary(1.0)
    n = _fast_n(int(0.9 * SR * decay * dv))
    f = 62.0 * tune * pv
    # quasi-harmonic series: measured spacing ~43Hz shifted +7 — as
    # ratios against a 55-ish fundamental that is even spacing, not
    # integer multiples. Amplitudes fall fast with mode number;
    # decays are near-constant across partials but not identical —
    # identical is what sounds computer
    bend = 0.05 + 0.16 * v * v       # pitch drop depth ∝ displacement²
    out = np.zeros(n, dtype=np.float32)
    # the doubled 0,1 mode: two membranes + trapped air split it;
    # a few Hz apart, they beat — the slow wobble of a real drum
    beat_hz = 2.6 + _rng.uniform(-0.5, 0.9)
    for ratio, tau, amp in ((1.0, 280, 1.0),):
        out += amp * 0.62 * _damped_sine(n, f * ratio, tau * decay * dv,
                                         f0_ratio=1.0 + bend, sigh_ms=32)
        out += amp * 0.55 * _damped_sine(n, f * ratio + beat_hz,
                                         tau * 0.92 * decay * dv,
                                         f0_ratio=1.0 + bend, sigh_ms=32)
    # upper partials: quasi-harmonic spacing ~x1.86/x2.72/x3.58
    for ratio, tau, amp in ((1.86, 150, 0.30), (2.72, 95, 0.17),
                            (3.58, 60, 0.09)):
        out += amp * _damped_sine(n, f * ratio, tau * decay * dv,
                                  f0_ratio=1.0 + bend * 0.8, sigh_ms=28)
    # the beater click: hundreds of short-lived HF partials — shaped
    # noise burst, harder hits brighter (velocity opens the filter)
    cn = int(0.018 * SR)
    edge = 1800 + 1400 * v
    click = shape_noise(cn, [(600, 0), (edge, 1), (edge * 2.2, 0.5),
                             (9000, 0)]) * exp_decay(cn, 3.2)
    _head_attack(out, f, v)
    out[:cn] += click * (0.16 + 0.36 * v)
    out = roomify_attack(out, room * (0.6 + 0.4 * v))
    return _trim(_norm(out, 0.88 + 0.1 * v))


def snare_808(v: float, tune: float = 1.0, decay: float = 1.0,
              snappy: float = 0.5, tone: float = 0.5,
              **_: float) -> np.ndarray:
    """Service-manual exact: two bridged-T networks at 238/476Hz,
    lower dying to a tenth in 63ms (tau 27), upper in 44 (tau 19),
    wires' noise at ~5kHz falling to a tenth in 124ms (tau 54).
    tone is the networks' balance: 19dB down at 0, level at 100."""
    pv, dv = _vary(0.45)
    n = int(0.45 * SR * decay)
    ratio = 0.11 + 0.89 * tone           # 19dB down .. unity
    drum = (_ring(n, 238 * tune * pv, 27 * decay * dv,
                  sigh=0.04 + 0.06 * v) +
            ratio * _ring(n, 476 * tune * pv, 19 * decay * dv,
                          sigh=0.04 + 0.06 * v))
    wires = shape_noise(n, [(2500, 0), (4500, 1.0), (6500, 1.0),
                            (9000, 0.2), (14000, 0)]) \
        * _amp_env(n, 0.5, 54 * decay)
    # snappy 0..1: silence .. noise level with the drum (+1dB)
    out = drum * 0.9 + wires * (snappy ** 1.5) * 0.9 * (0.6 + 0.4 * v)
    return _trim(_norm(out, 0.5 + 0.4 * v))


def _rattle(n: int, v: float, decay: float) -> np.ndarray:
    """The snare cables: not smooth noise but a nonlinear chatter.
    The head and cables part company and re-collide at random times —
    each collision a small impact. Modelled as impact-weighted noise:
    an amplitude envelope that fluctuates randomly (the cable hits)
    over the overall energy decay, with bandwidth growing with strike
    force — measured fact: soft hits barely excite the snare at all,
    hard hits widen the modes into a complex noise spectrum."""
    x = noise(n)
    # random impact structure: smoothed noise gate that chatters —
    # the envelope never settles to smooth, that's the point
    t = _t(n)
    ch = noise(n)
    # smooth the chatter control heavily: impact rate ~300-500/s
    k = 24
    kernel = np.hanning(k)
    kernel /= kernel.sum()
    ch = np.convolve(ch, kernel, mode="same")
    ch = np.clip(ch * 3.2, -1, 1)
    # overall energy decay of the rattle
    env = exp_decay(n, (90 - 20 * v) * decay)
    # chatter is multiplicative — bursts of contact
    am = (0.55 + 0.75 * np.clip(ch, 0, None)).astype(np.float32)
    return (x * am * env).astype(np.float32)


def snare_acoustic(v: float, tune: float = 1.0, decay: float = 1.0,
                   snappy: float = 0.8, room: float = 0.18,
                   **_: float) -> np.ndarray:
    """The measured physics (SoS Mar 2002): the drum without wires is
    two quasi-harmonic series plus the DOUBLED 0,1 modes (~180/330Hz)
    that decay twice as fast as everything else — that's the depth
    that dies early. The cables are a band-limited noise generator
    hitting the head at random times. And the velocity split is the
    whole instrument: SOFT hits are mode-dominated (tonal, the wires
    barely move), HARD hits are noise-dominated with wider peaks.
    Round-robin and room on top."""
    pv, dv = _vary(1.0)
    n = _fast_n(int(0.55 * SR * decay * dv))
    f = 195 * tune * pv
    bend = 0.03 + 0.08 * v * v
    # the 0,1 pair: depth that dies at twice the rate
    deep = (0.8 * _damped_sine(n, f * 0.92, 34 * decay * dv,
                               f0_ratio=1 + bend, sigh_ms=18) +
            0.55 * _damped_sine(n, f * 1.7, 30 * decay * dv,
                                f0_ratio=1 + bend, sigh_ms=18))
    # the longer series: shell-coupled modes living twice as long
    body = (_damped_sine(n, f, 68 * decay * dv,
                         f0_ratio=1 + bend, sigh_ms=22) +
            0.45 * _damped_sine(n, f * 1.53, 48 * decay * dv,
                                f0_ratio=1 + bend, sigh_ms=22) +
            0.25 * _damped_sine(n, f * 2.32, 30 * decay * dv,
                                f0_ratio=1 + bend, sigh_ms=22))
    tonal = deep + body
    _head_attack(tonal, f, v)
    # the wires: chatter noise, bandwidth and level scale with force
    wires = _rattle(n, v, decay)
    cutoff = 4200 + 3800 * v
    spec = np.fft.rfft(wires)
    freqs = np.fft.rfftfreq(n, 1 / SR)
    lp = np.interp(freqs, [0, cutoff, cutoff * 1.8, 16000],
                   [1.0, 1.0, 0.15, 0.0])
    hp = np.clip((freqs / 2400) ** 1.5, 0, 1)
    wires = np.fft.irfft(spec * lp * hp, n).astype(np.float32)
    # velocity split — THE realism: tonal dominates soft, noise hard
    noise_share = snappy * (0.12 + 0.75 * v ** 1.4)
    tone_share = 0.85 - 0.35 * v ** 1.2
    # stick crack: the attack transient, brighter when harder
    cn = int(0.008 * SR)
    crack = shape_noise(cn, [(2500, 0), (4000 + 1500 * v, 1),
                             (8000, 0.4), (11000, 0)]) * exp_decay(cn, 1.2)
    out = tonal * tone_share + wires * noise_share * 1.4
    out[:cn] += crack * (0.3 + 0.6 * v)
    out = roomify_attack(out, room * (0.55 + 0.45 * v))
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
    j1, j2 = _rng.uniform(-0.0025, 0.0025, 2)
    for off, amp in ((0, 1.0), (0.011 + j1, 0.85), (0.022 + j2, 0.7)):
        start = max(0, int(off * SR))
        env[start:] += amp * exp_decay(n - start, 2.6)
    out = x * env * (0.7 + 0.3 * v)
    return _trim(_norm(out, 0.8 + 0.2 * v))


def rimshot(v: float, tune: float = 1.0, **_: float) -> np.ndarray:
    """Two networks at 1670/455Hz struck and stopped within 10ms —
    the shortest sound the 808 makes; the swing-type VCA bends the
    peaks, adding harmonics. High-passed at 300Hz: clicks, not thumps."""
    pv, dv = _vary(0.5)
    n = int(0.1 * SR)
    ring = (_ring(n, 1670 * tune * pv, 4.3 * dv) +
            0.45 * _ring(n, 455 * tune * pv, 4.3 * dv))
    tick = shape_noise(n, [(2000, 0), (5000, 1), (9000, 0.3),
                           (14000, 0)]) * exp_decay(n, 2.0)
    out = np.tanh((ring * 0.9 + tick * 0.35) * 1.7).astype(np.float32)
    return _trim(_norm(out, 0.65 + 0.25 * v))


def claves(v: float, tune: float = 1.0, **_: float) -> np.ndarray:
    """One network at 2500Hz, to a tenth in 25-35ms — a hard, high,
    wooden note."""
    pv, dv = _vary(0.5)
    n = int(0.12 * SR)
    body = _ring(n, 2500 * tune * pv, 13 * dv)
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
    n = _fast_n(int(0.5 * SR * decay))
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


# -- acoustic metals ----------------------------------------------------------
# VCSL and Salamander strikes, preloaded so the render thread never touches disk.
# Each family has two softer and two harder takes. The ride uses a
# stick on suspended bronze, the crash uses a broad strike.
with np.load(Path(__file__).with_name("metals.npz")) as _bank:
    _METALS = {key: _bank[key].astype(np.float64) / 32767 for key in _bank}
# Keep the CC BY-SA recordings separate from the CC0 bank on disk.
with np.load(Path(__file__).with_name("rock_crash.npz")) as _bank:
    _METALS.update({key: _bank[key].astype(np.float64) / 32767 for key in _bank})
_FRAMES = np.arange(max(map(len, _METALS.values())), dtype=np.float64)
_takes = {}


def _loudness(x) -> float:
    """Rough K-weighted level of the first 400 ms at unit peak, in dB."""
    n = 32768
    head = x[:int(0.4 * SR)] / np.max(np.abs(x))
    weight = np.interp(np.fft.rfftfreq(n, 1 / SR), [0, 30, 60, 1000, 2000, 4000],
                       [0, 0.2, 0.7, 1, 1.35, 1.55])
    return 10 * np.log10(np.sum(np.abs(np.fft.rfft(head, n) * weight) ** 2))


def _accent(velocity: float) -> float:
    """How much of the hard take a stroke gets, from ghost to accent."""
    t = min(1.0, max(0.0, (velocity - 0.25) / 0.70))
    return t * t * (3 - 2 * t)


def _blend(soft, hard, velocity):
    """Crossfade one matched pair of takes between ghost and accent."""
    mix = _accent(velocity)
    if mix == 0:
        return soft
    if mix == 1:
        return hard
    # Some drum takes have different natural tail lengths.
    out = np.zeros(max(len(soft), len(hard)))
    out[:len(soft)] = soft * (1 - mix)
    out[:len(hard)] += hard * mix
    return out


_MIXES = np.linspace(0, 1, 5)


def _match_takes(bank) -> dict:
    """Gain per take that brings an alternating pair down to its quieter one.

    Peaks say little about loudness. Equal strokes on a closed hat came out
    2.4 dB apart and on a quinto 3.2 dB, so a steady roll limped. Halfway
    between soft and hard the peaks add up differently again, so each pair
    is matched at five points along the blend.
    """
    levels = {}
    for key in bank:
        name, take = key[:-1], int(key[-1])
        if take < 2 and name + "1" in bank:
            hard = bank.get(name + str(take + 2), bank[key])
            size = min(len(bank[key]), len(hard), int(0.4 * SR))
            levels[key] = np.array([_loudness(bank[key][:size] * (1 - mix) + hard[:size] * mix)
                                    for mix in _MIXES])
    return {key: 10 ** ((np.minimum(level, levels[key[:-1] + str(1 - int(key[-1]))])
                         - level) / 20) for key, level in levels.items()}


_TRIMS = _match_takes(_METALS)


def _pair_gain(name: str, take: int, mix: float) -> float:
    return float(np.interp(mix, _MIXES, _TRIMS[name + str(take)]))


def _bronze(kind: str, v: float, tune: float, decay: float, plate=None) -> np.ndarray:
    level = 1.0
    if plate is None:
        take = _takes.get(kind, 0)
        _takes[kind] = 1 - take
        # open0/1 are loose hats. Keep the fully open takes dominant
        # even on ghost notes so a lighter attack retains its sustain.
        blend = 0.75 + 0.25 * v if kind == "open" else v
        source = _blend(_METALS[kind + str(take)], _METALS[kind + str(take + 2)], blend)
        level = _pair_gain(kind, take, _accent(blend))
    else:
        # Keep the instrument's pitch consistent throughout a ride pattern.
        # Blend stick dynamics on the same physical plate.
        soft = _METALS[kind + str(plate)]
        hard = _METALS[kind + str(plate + 2)]
        mix = min(1, max(0, (v - 0.3) * 1.4 + _rng.uniform(-0.06, 0.06)))
        source = soft * (1 - mix) + hard * mix
    # Slight pitch scatter also keeps alternating repetitions from
    # phase-locking when the previous stroke is still ringing.
    speed = tune * _rng.uniform(0.996, 1.004)
    # Apply damping before the render cap so low tuning with short
    # decay still reaches the quiet part of the recording.
    length = int(len(source) * min(1, decay) / speed)
    length = max(1, min(length, len(source) * 2))
    positions = np.arange(length, dtype=np.float64) * speed
    out = np.interp(positions, _FRAMES[:len(source)], source).astype(np.float32)
    # Leave the recorded attack intact. Shorter settings damp the tail
    # progressively, longer settings restore sustain from the recording.
    if decay != 1:
        tau = {"closed": 0.071, "open": 0.65, "crash": 1.8, "rock": 1.8, "ride": 1.45}[kind]
        out *= np.exp(_t(length) * speed * (1 - 1 / decay) / tau)
    # At high tune and minimum decay a closed hat can be only 9 ms.
    # Give the shortened envelope a smooth landing before the final ms.
    if decay < 1:
        fade = min(length // 2, SR // 40)
        out[-fade:] *= np.linspace(1, 0, fade, dtype=np.float32) ** 2
    if kind in ("closed", "open"):
        # Resampling clips a hat's narrow peak differently on every hit.
        # Normalizing to that peak turned pitch scatter into level scatter.
        level *= np.max(np.abs(out)) / np.max(np.abs(source))
    return _trim(_norm(out, (0.54 + 0.28 * v) * level))


def cymbal_acoustic(v: float, tune: float = 1, decay: float = 1,
                    sustain: float = 1, plate: int = 0, rock: bool = False,
                    **_: float) -> np.ndarray:
    if rock:
        return _bronze("rock", v, tune, decay * sustain)
    return _bronze("crash", v, tune, decay * sustain, plate)


def ride_acoustic(v: float, tune: float = 1, decay: float = 1,
                  plate: int = 0, **_: float) -> np.ndarray:
    return _bronze("ride", v, tune, decay, plate)


def hat_acoustic(v: float, tune: float = 1, decay: float = 1,
                 open_hat: float = 0, **_: float) -> np.ndarray:
    return _bronze("open" if open_hat else "closed", v, tune, decay)


def tom(v: float, tune: float = 1.0, decay: float = 1.0,
        pitch: float = 1.0, **_: float) -> np.ndarray:
    """The bass drum's network tuned higher: sigh starts ~5% high,
    up to 20% at full velocity — the drop IS the 808 tom sound.
    Noise ~30dB under the drum is the artificial reverb breath."""
    n = int(0.5 * SR * decay)
    f = 130 * pitch * tune
    # higher networks damp sooner: service-manual taus fit 8000/f —
    # 185Hz falls to a tenth in 100ms, 135 in 130, 90 in 200
    pv, dv = _vary(0.5)
    f = f * pv
    tau = min(120.0, 8000.0 / f) * decay * dv * (1 - 0.1 * v)
    body = _ring(n, f, tau,
                 sigh=0.05 + 0.15 * v, sigh_ms=120, knock_ms=4.0)
    breath = shape_noise(n, [(0, 0.4), (1500, 1), (3000, 0.2),
                             (6000, 0)]) * exp_decay(n, 110 * decay)
    out = body + breath * 0.03
    return _trim(_norm(out, 0.6 + 0.3 * v))


def tom_acoustic(v: float, tune: float = 1.0, decay: float = 1.0,
                 pitch: float = 1.0, room: float = 0.16,
                 **_: float) -> np.ndarray:
    pv, dv = _vary(1.0)
    n = _fast_n(int(0.55 * SR * decay * dv))
    f = 140 * pitch * tune * pv
    bend = 0.06 + 0.1 * v * v
    out = np.zeros(n, dtype=np.float32)
    # doubled low mode — the coupling beat is the organic wobble
    beat_hz = 2.2 + _rng.uniform(-0.4, 0.8)
    out += 0.6 * _damped_sine(n, f, 160 * decay * dv,
                              f0_ratio=1.0 + bend, sigh_ms=25)
    out += 0.45 * _damped_sine(n, f + beat_hz, 150 * decay * dv,
                               f0_ratio=1.0 + bend, sigh_ms=25)
    for ratio, tau, amp in ((1.59, 95, 0.4), (2.14, 55, 0.2)):
        out += amp * _damped_sine(n, f * ratio, tau * decay * dv,
                                  f0_ratio=1.0 + bend * 0.85, sigh_ms=22)
    cn = int(0.01 * SR)
    stick = shape_noise(cn, [(1200, 0), (3000 + 800 * v, 1), (6000, 0)]) \
        * exp_decay(cn, 2.0)
    _head_attack(out, f, v)
    out[:cn] += stick * (0.2 + 0.3 * v)
    out = roomify_attack(out, room * (0.6 + 0.4 * v))
    return _trim(_norm(out, 0.75 + 0.2 * v))


def conga(v: float, tune: float = 1.0, pitch: float = 1.0,
          **_: float) -> np.ndarray:
    """The 808 swaps the tom network for smaller parts: rings higher
    and shorter (hi/mid/lo at 400/280/185Hz), sighs less, no noise
    under it. pitch scales around the mid conga; slap transient on top."""
    pv, dv = _vary(0.8)
    n = int(0.45 * SR)
    f = 280 * pitch * tune * pv
    out = (_ring(n, f, 43 * dv, sigh=0.02 + 0.05 * v, sigh_ms=60) +
           0.4 * _ring(n, f * 1.55, 25 * dv, sigh=0.02))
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
    pv, dv = _vary(0.5)
    n = int(0.3 * SR)
    t = _t(n)
    k = np.exp(-t / 0.09)
    phase = 2 * np.pi * 2400 * pitch * tune * pv * np.cumsum(
        0.2 + 1.8 * k) / SR
    out = np.sin(phase) * exp_decay(n, 110 * dv) \
        + 0.3 * np.sign(np.sin(phase)) * exp_decay(n, 60 * dv)
    return _trim(_norm(out.astype(np.float32), 0.6 + 0.3 * v))


def game_chime(v: float, pitch: float = 1.0) -> np.ndarray:
    """Tuned wooden bar with a short, bright strike and a soft octave."""
    t = _t(int(SR * 0.32))
    phase = 2 * np.pi * 392 * pitch * t
    tone = (np.sin(phase) * np.exp(-t / 0.085)
            + 0.32 * np.sin(2 * phase) * np.exp(-t / 0.05)
            + 0.24 * v * np.sin(4.17 * phase) * np.exp(-t / 0.016))
    tone *= 1 - np.exp(-t / 0.001)
    return _trim(_norm(tone.astype(np.float32), 0.72))


def blip(v: float, tune: float = 1.0, pitch: float = 1.0,
         **_: float) -> np.ndarray:
    """Toybox: FM-ish percussive blip — carrier with a decaying
    modulation index sweep."""
    pv, dv = _vary(0.5)
    n = int(0.22 * SR)
    t = _t(n)
    fc = 700 * pitch * tune * pv
    fm = 2.3 * fc
    idx = 6 * np.exp(-t / 0.03)
    phase = 2 * np.pi * fc * t + idx * np.sin(2 * np.pi * fm * t)
    out = np.sin(phase) * exp_decay(n, 85 * dv)
    return _trim(_norm(out.astype(np.float32), 0.6 + 0.3 * v))


def punch(v: float, tune: float = 1, decay: float = 1, attack: float = 0.5,
          drive: float = 0.35, sweep: float = 2.4, **_: float) -> np.ndarray:
    """Short club bass drum. The transient and sub share one phase trajectory."""
    pv, dv = _vary(0.55)
    n = int(SR * 0.74 * decay * dv)
    t = _t(n)
    f = 53 * tune * pv
    phase = 2 * np.pi * f * (t + sweep * (0.65 + 0.35*v) * 0.012 *
                              (1 - exp_decay(n, 12)))
    body = np.sin(phase) * exp_decay(n, 130 * decay * dv)
    body += 0.26 * np.sin(2 * phase) * exp_decay(n, 46 * decay)
    k = int(SR * 0.02)
    body[:k] += attack * v * exp_decay(k, 2.8) * shape_noise(
        k, [(300, 0), (1500, 1), (3800, 0.6), (7000, 0)])
    return _trim(_norm(np.tanh(body * (1 + drive)), 0.82 + 0.16*v))


def backbeat(v: float, tune: float = 1, decay: float = 1, snappy: float = 0.6,
             spread: float = 0.5, drive: float = 0.4, **_: float) -> np.ndarray:
    """Snare and handclaps. Spread moves the players away from unison."""
    pv, dv = _vary()
    n = _fast_n(int(SR * 0.49 * decay * dv))
    f = 185 * tune * pv
    out = _damped_sine(n, f, 57 * decay, 1.24, 12)
    out += 0.54 * _damped_sine(n, f * 1.82, 31 * decay, 1.12, 8)
    env = exp_decay(n, decay * 72 * dv)
    for ms in (0, 9, 21):
        i = int(SR * 0.001 * ms * spread * _rng.uniform(0.88, 1.12))
        env[i:] += 1.6 * exp_decay(n - i, 5)
    grit = shape_noise(n, [(300, 0), (1150*tune, 1), (2800, 0.75),
                           (6000 + v * 4300, 0.45), (15500, 0)])
    out += grit * env * snappy * (0.6 + v)
    return _trim(_norm(np.tanh(out * (1 + drive)), 0.73 + 0.21*v))


def hand_drum(v: float, tune: float = 1, decay: float = 1, slap: float = 0.3,
              **_: float) -> np.ndarray:
    """Palm bass to edge slap. Contact damps the lowest mode first."""
    pv, dv = _vary()
    f = 186 * tune * pv
    n = int(0.68 * SR * decay * dv)
    out = _damped_sine(n, f, 118 * decay * dv * (1 - 0.72*slap),
                       1.04 + 0.11*v*v, 19)
    for ratio, amp in ((1.58, 0.47), (2.16, 0.31), (2.71, 0.2)):
        out += (0.5 + slap) * amp * _damped_sine(
            n, f * ratio, 108 * decay / ratio, 1 + v*0.09, 13)
    _head_attack(out, f, v)
    k = int(SR * 0.035)
    fingers = shape_noise(k, [(450, 0), (1800, 1), (5600, slap), (9500, 0)])
    env = exp_decay(k, 3)
    delay = int(SR * _rng.uniform(0.002, 0.005))
    env[delay:] += 0.65 * exp_decay(k - delay, 4)
    out[:k] += fingers * env * (0.2 + 2.4*slap*v)
    return _trim(_norm(roomify_attack(out, 0.15), 0.68 + 0.26*v))


def mallet(v: float, tune: float = 1, decay: float = 1, ratio: float = 3.99,
           attack: float = 0.5, **_: float) -> np.ndarray:
    """Tuned wood or glass with a velocity-sensitive FM attack."""
    pv, dv = _vary(0.25)
    n = int(SR * decay * dv)
    phase = 2 * np.pi * 261.63 * tune * pv * _t(n)
    mod = (0.12 + attack * v) * np.sin(phase * ratio) * exp_decay(n, 24)
    out = np.sin(phase + mod) * exp_decay(n, 165 * decay * dv)
    out += (0.12 + 0.32*v) * np.sin(phase * ratio) * exp_decay(n, 70 * decay)
    return _trim(_norm(out, 0.58 + 0.25*v))


# Preload the same way as the cymbals. No decoding, file access or
# resampling libraries on the HID thread or audio thread.
with np.load(Path(__file__).with_name("drums.npz")) as _bank:
    _DRUMS = {key: _bank[key].astype(np.float64) / 32767 for key in _bank}


def _prompt(x):
    """Skip a slow swell. The shaker spoke 20 ms after the pad and the
    swish 45 ms, late enough to drag any groove played on them."""
    rise = int(np.argmax(np.abs(x) >= np.max(np.abs(x)) / 2))
    x = x[max(0, rise - int(0.005 * SR)):].copy()
    fade = int(0.003 * SR)
    x[:fade] *= 0.5 - 0.5 * np.cos(np.pi * np.arange(fade) / fade)
    return x


for _key in _DRUMS:
    if _key[:-1] in ("shaker", "swish"):
        _DRUMS[_key] = _prompt(_DRUMS[_key])
_TRIMS.update(_match_takes(_DRUMS))

# Light strokes excite fewer overtones. Most of the bank holds one dynamic
# per instrument, so without this a ghost note is just a quiet accent.
def _touch(x: np.ndarray, v: float) -> np.ndarray:
    """Darken light strokes. Full force leaves the recording untouched.

    Slices instead of np.convolve and np.linalg.norm: BLAS wakes its thread
    pool for those, which turned 1.5 ms renders into 15 ms ones.
    """
    dark = 0.8 * (1 - v) * float(_rng.uniform(0.85, 1.15))
    if dark < 0.01 or len(x) < 16:
        return x
    soft = x
    for gap in (1, 2, 3):  # [1 2 1]/4, widening
        y = soft * 0.5
        y[gap:] += soft[:-gap] * 0.25
        y[:-gap] += soft[gap:] * 0.25
        soft = y
    soft = x + dark * (soft - x)
    energy = float(np.square(soft).sum())
    return soft * float(np.sqrt(np.square(x).sum() / max(1e-9, energy)))


def recorded(v: float, sample: str = "snare", tune: float = 1,
             decay: float = 1, drive: float = 0, attack: float = 0.5,
             soft: bool = False, take: int | None = None, **_: float) -> np.ndarray:
    """VCSL drum hits. Four-take instruments alternate within each dynamic."""
    level = 1.0
    if sample in ("marimba", "high", "bell", "clave", "tamb"):
        source = _blend(_DRUMS[sample + "0"], _DRUMS[sample + "1"], v)
    else:
        if take is None:
            take = _takes.get(sample, 0)
            _takes[sample] = 1 - take
        source = _DRUMS[sample + str(take)]
        level = _pair_gain(sample, take, 0 if soft else _accent(v))
        if not soft and sample + "2" in _DRUMS:
            source = _blend(source, _DRUMS[sample + str(take + 2)], v)
    scatter = 0.001 if sample in ("marimba", "high") else 0.006
    speed = tune * _rng.uniform(1 - scatter, 1 + scatter)
    n = int(len(source) * min(1, decay) / speed)
    positions = np.arange(n, dtype=np.float64) * speed
    out = np.interp(positions, _FRAMES[:len(source)], source).astype(np.float32)
    if decay != 1:
        out *= np.exp(positions * (1 - 1 / decay) * (4 / len(source)))
    if attack != 0.5:
        out *= 1 + (attack - 0.5) * exp_decay(n, 6)
    # Rattles are as peaky as hats, see _bronze.
    peak = np.max(np.abs(source if sample in ("shaker", "swish", "tamb") else out))
    out = _touch(out, min(1.0, v))
    # Darker is not louder. Undo what peak normalization would add.
    level = min(level * np.max(np.abs(out)) / peak, 1.0)
    if drive:
        out = np.tanh(out * (1 + drive))
    return _trim(_norm(out, (0.68 + 0.26 * v) * level))


def layered(v: float, sample: str = "bass", body=kick_808,
            blend: float = 0.35, rate: float = 1, take: int | None = None,
            **kw) -> np.ndarray:
    """Keep the tuned electronic body under a recorded attack.

    Machine voices can hold one take. Two takes meet the body in different
    phase, which made every other hit up to 1.4 dB weaker."""
    tone = body(v, **kw)
    hit = recorded(v, sample, tune=rate * kw.get("tune", 1),
                   decay=0.58 * kw.get("decay", 1), take=take)
    out = np.zeros(max(len(hit), len(tone)), dtype=np.float32)
    out[:len(tone)] = tone
    out[:len(hit)] += hit * blend
    return _trim(_norm(out, 0.71 + 0.25 * v))


def dust(v: float, source=snare_acoustic, **kw) -> np.ndarray:
    """Sampler colour without vinyl clicks. Saturate, then roll off the top."""
    x = source(v, **kw)
    # Symmetric short FIR with zero padding, no circular wrap into the attack.
    x = np.convolve(np.tanh(1.9 * x), np.hanning(11) / 5, mode="same")
    return _trim(_norm(x, 0.72 + 0.22*v))


VOICES = {
    "recorded": recorded, "layered": layered,
    "punch": punch, "backbeat": backbeat, "hand_drum": hand_drum,
    "mallet": mallet, "dust": dust,
    "kick_808": kick_808, "kick_909": kick_909,
    "kick_acoustic": kick_acoustic,
    "snare_808": snare_808, "snare_acoustic": snare_acoustic,
    "clap": clap, "rimshot": rimshot, "claves": claves,
    "cowbell": cowbell, "hat_closed": hat_closed, "hat_open": hat_open,
    "cymbal": cymbal, "cymbal_acoustic": cymbal_acoustic,
    "hat_acoustic": hat_acoustic, "ride_acoustic": ride_acoustic,
    "tom": tom, "tom_acoustic": tom_acoustic,
    "conga": conga, "shaker": shaker, "tambourine": tambourine,
    "zap": zap, "blip": blip,
}


def torpedo(v: float, pitch: float = 1.0) -> np.ndarray:
    """Compressed-air launch into a rising, pulsing propeller whine."""
    t = _t(int(SR * 1.15))
    air = noise(len(t)) * (0.25 * np.exp(-t*18) + 0.025)
    phase = 2*np.pi*pitch*(83*t + 72*t*t)
    motor = np.sin(phase) + 0.35*np.sin(phase*2)
    out = air + motor * (0.22 + 0.1*np.sin(phase/6))
    return _trim(_norm(out * (1-np.exp(-t*850)), 0.77))


def sea_spray(v: float, pitch: float = 1.0) -> np.ndarray:
    """Splash with a scattering of pitched air bubbles."""
    t = _t(int(SR * 0.69))
    out = noise(len(t)) * np.exp(-t*6)
    for i in range(5):
        a = np.maximum(0, t-0.09*i)
        out += 0.65*np.sin(2*np.pi*pitch*(320+89*i)*a*(1+a*3))*np.exp(-a*27)
    return _trim(_norm(out * (1-np.exp(-t*230)), 0.91))


def hull_burst(v: float, pitch: float = 1.0) -> np.ndarray:
    """Short detonation. The sharp crack dies before the low rolling blast."""
    n = _fast_n(int(SR * 0.32))
    t = _t(n)
    blast = shape_noise(n, [(0, 0), (40, 0.1), (105*pitch, 1),
                            (260*pitch, 0.48), (800, 0.16), (4000, 0.02), (9000, 0)])
    shock = _damped_sine(n, 68*pitch, 62, f0_ratio=3.6, sigh_ms=15)
    out = (1.7*blast*np.exp(-t*10) + 0.48*shock
           + 0.23*noise(n)*np.exp(-t*48))
    # A saturated pressure front keeps the body audible after the first peak.
    return _trim(_norm(np.tanh(1.7*out) * (1-np.exp(-t*2200)), 0.92))


def foundering(v: float, pitch: float = 1.0) -> np.ndarray:
    """Steel buckles downward under a rush of water, leaving bubbles."""
    n = _fast_n(int(SR * 0.90))
    t = _t(n)
    wash = shape_noise(n, [(0, 0), (95, 0.4), (360, 1), (1200, 0.34),
                           (3800, 0.08), (7500, 0)])
    out = wash * (1-np.exp(-t*16)) * np.exp(-t*3.4)
    phase = 2*np.pi*pitch*(208*t - 101*t*t)
    groan = np.sin(phase) + 0.46*np.sin(phase*1.52) + 0.19*np.sin(phase*3.07)
    out += 0.24*groan*(1 + 0.22*np.sin(phase/12))*np.exp(-t*4.5)
    # Individual bubbles chirp upward as the overall pitch falls.
    b = _t(int(SR * 0.10))
    for i in range(19):
        at = int(SR * (0.12 + i*0.036 + _rng.uniform(0, 0.025)))
        freq = pitch * (720-25*i) * _rng.uniform(0.65, 1.4)
        bubble = np.sin(2*np.pi*freq*b*(1+5*b)) * np.exp(-b*46)
        out[at:at+len(b)] += (0.19-0.007*i)*bubble
    return _trim(_norm(out * (1-np.exp(-t*180)), 0.76))
