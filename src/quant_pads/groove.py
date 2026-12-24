# SPDX-License-Identifier: GPL-3.0-or-later
"""Find the beat in the live spectrum and predict where it goes next.

The capture thread feeds one set of band levels per hop. Onsets from the
last eight seconds give the tempo, by autocorrelation, and the phase, by
folding them on that period. Dancers read a clock that runs ahead of the
music, so a nod lands on the kick instead of answering it.
"""

import math

try:
    import numpy as np
except ImportError:  # No beat without it. The dancers still feel the level.
    np = None

SLOWEST, FASTEST = 58, 185      # beats per minute
FAVORITE, SPREAD = 112, 0.62    # tempo people tap along to, and octaves around it
SPAN = 8.2                      # seconds of onsets behind every estimate
REFRESH = 0.36
LOCK = 0.34                     # confidence that counts as having found the beat
QUIET = 0.9                     # silence this long stops the music
SNARE = 2.0                     # extra say of the snare in where the beat falls
WEIGHTS = (1.0, 0.7, 0.8, 0.45)  # for counting only. Bodies follow sub and bass
STEPS = 16                      # sixteenths in the bar whose bass line we learn


class Groove:
    def __init__(self, step):
        self.step = step
        self.size = int(SPAN / step)
        self.every = max(1, round(REFRESH / step))
        self.reset()

    def reset(self):
        self.period = 0.0           # seconds per beat, 0 while listening
        self.confidence = 0.0
        self.drive = 0.0            # how hard the track pushes, 0 to 1
        self.drops = 0              # times the kick came back after a break
        self.break_length = 0.0     # how long the last one kept us waiting
        self.pattern = ()           # (beat in the bar, strength) of the low end
        self.hits = [0.0] * 4       # last onset per band, on the caller's clock
        self.force = [0.0] * 4
        self.heard_at = -1e9
        self._anchor = (0.0, 0)     # a beat's time and its number
        self._env = [[0.0] * 4 for _ in range(3)]
        self._mean = [0.0] * 4
        self._level = 0.0
        self._count = 0
        self._now = None
        self._rival = None
        self._votes = self._doubt = self._astray = 0
        self._low = self._usual_low = 0.0
        self._gone = 0.0
        self._punch = 0.0           # how high a usual kick reaches
        self._dropped = -99.0
        if np is not None:
            self._on = np.zeros((4, 2 * self.size))

    # -- capture thread -------------------------------------------------------

    def feed(self, levels, at):
        """One hop of band levels, 0 to 1 on a dB scale, heard at time at."""
        if self._now is None or abs(at - self._now - self.step) > 0.25:
            self.reset()            # first hop, or the stream was interrupted
            self._now = at
        else:
            # Hops arrive in bursts. The sample clock smooths them out.
            self._now += self.step
            self._now += 0.04 * (at - self._now)
        now = self._now
        loud = max(levels[:4])
        if loud > 0.04:
            self.heard_at = now
        i = self._count % self.size
        self._count += 1
        for band in range(4):
            level = levels[band]
            rise = max(0.0, level - min(past[band] for past in self._env))
            self._mean[band] += (rise - self._mean[band]) * self.step / 1.2
            onset = max(0.0, rise - 1.2 * self._mean[band])
            if np is not None:
                # Written twice, so the latest span is always one slice.
                self._on[band, i] = self._on[band, i + self.size] = onset
            if onset > 0.12 and now - self.hits[band] > 0.09:
                self.hits[band], self.force[band] = now, min(1.0, 0.35 + 1.6*onset)
        self._env = [*self._env[1:], list(levels[:4])]
        self._level += (loud - self._level) * self.step / (0.2 if loud > self._level else 1.0)
        self._feel_break(levels[0], now)
        if self._count % self.every == 0 and np is not None:
            self._listen(now)

    def _feel_break(self, low, now):
        """A kick that leaves for a while and returns is the drop."""
        self._low += (low - self._low) * self.step / 0.7
        change = self._low - self._usual_low
        self._usual_low += change * self.step / (6 if change > 0 else 25)
        if now - self.hits[0] < self.step / 2:
            self._punch += 0.2 * (low - self._punch)
        if self._low < 0.5 * self._usual_low:
            self._gone += self.step
        # Judge the first kick itself. Averages are a second late.
        if (self._gone > 1.5 and low > 0.3 and low > 0.8 * self._punch
                and now - self._dropped > 6):
            self.drops += 1
            self.break_length, self._dropped = self._gone, now
            self._gone = 0.0
        elif self._low > 0.72 * self._usual_low:
            self._gone = 0.0

    @property
    def breakdown(self):
        """The kick is missing, tension builds."""
        return self._gone > 1.6

    def _listen(self, now):
        filled = min(self._count, self.size)
        if filled * self.step < 2.6:
            return
        end = (self._count - 1) % self.size + self.size + 1
        bands = self._on[:, end - filled:end]
        env = np.array(WEIGHTS) @ bands
        energy = float(env.sum())
        self._measure_drive(bands, filled)
        if energy < 0.02 * filled * 0.1:
            self.confidence *= 0.8
            return
        x = env - env.mean()
        n = 1 << (2 * filled - 1).bit_length()
        spectrum = np.fft.rfft(x, n)
        acf = np.fft.irfft(spectrum.real**2 + spectrum.imag**2, n)[:filled]
        acf /= max(acf[0], 1e-9)
        acf /= np.maximum(0.25, 1 - np.arange(filled) / filled)

        lags = np.arange(60 / FASTEST, 60 / SLOWEST, self.step / 4) / self.step
        grid = np.arange(filled)
        score = np.zeros(len(lags))
        total = 0.0
        for k, w in ((1, 1.0), (2, 1.0), (3, 0.5), (4, 1.0), (6, 0.4), (8, 0.6)):
            if lags[-1] * k < filled * 0.9:
                score += w * np.interp(lags * k, grid, acf)
                total += w
        score /= total
        octaves = np.log2(60 / (lags * self.step) / FAVORITE)
        liking = np.exp(-0.5 * (octaves / SPREAD)**2)
        judged = np.maximum(0, score) * liking
        best = int(judged.argmax())
        lag = lags[best]
        clear = float(score[best])

        if self.period:
            mine = np.abs(lags * self.step / self.period - 1) < 0.045
            if mine.any():
                local = np.flatnonzero(mine)[judged[mine].argmax()]
                # Changing tempo mid-song looks like stumbling. The current
                # one stays until another is far better, or better for long.
                lead = judged[best] / max(1e-9, judged[local])
                self._doubt = self._doubt + 1 if lead > 1.04 else 0
                if lead < 1.25 and self._doubt < 8:
                    lag, clear = lags[local], float(score[local])
        if clear < 0.12:
            self.confidence *= 0.8
            return
        self._settle(env, bands, lag, clear, now)

    def _fold(self, env, lag, steps, span=1.0):
        """Strength of each phase, newest beats first and heaviest."""
        filled = len(env)
        back = np.arange(steps) * (lag * span / steps)
        total = np.zeros(steps)
        grid = np.arange(filled)
        for k in range(int(filled / (lag * span))):
            total += 0.9**(k*span) * np.interp(filled - 1 - back - k*lag*span,
                                               grid, env, left=0)
        return back, total

    def _settle(self, env, bands, lag, clear, now):
        # Kick and snare decide where the beat is. A bass line may not.
        # The snare matters most: pickup kicks are common, offbeat snares rare.
        snare = np.maximum(0, bands[2] - 0.5 * bands[0])
        soft = np.convolve(env + 0.8 * bands[0] + SNARE * snare, (0.25, 0.5, 0.25), "same")
        back, fold = self._fold(soft, lag, 64)
        k = int(fold.argmax())
        # Contrast between the beat and the space around it.
        contrast = float((fold[k] - fold.mean()) / (fold[k] + fold.mean() + 1e-9))
        found = min(1.0, clear * 1.1) * 0.6 + 0.4 * max(0.0, contrast)
        period = float(lag * self.step)
        beat = now - float(back[k]) * self.step
        if not self.period:
            self.period, self._anchor = period, (beat, 0)
        elif abs(period / self.period - 1) > 0.045:
            if self._rival and abs(period / self._rival - 1) < 0.045:
                self._votes += 1
            else:
                self._rival, self._votes = period, 1
            if self._votes >= 3:
                at, number = self._anchor
                self._anchor = (beat, round(number + (beat - at) / self.period))
                self.period, self._rival = period, None
                self._doubt = 0
            return
        else:
            self._rival = None
            at, number = self._anchor
            passed = (beat - at) / self.period
            off = passed - round(passed)
            current = int(round((back[k] / lag + off) % 1 * 64)) % 64
            lead = fold[k] / max(1e-9, fold[current])
            # A wrong start must not last. Better for long also turns it.
            self._astray = self._astray + 1 if abs(off) > 0.2 and lead > 1.1 else 0
            if abs(off) > 0.2 and (self._gone > 0.8 or
                                   lead < 1.3 and self._astray < 10):
                # An offbeat hat is no reason to turn around, least of all
                # in a break. Keep counting until the kick is back.
                off = 0.0
            elif abs(off) <= 0.2:
                off *= 0.35
            self.period += 0.3 * (period - self.period)
            whole = round(passed)
            self._anchor = (beat - (((passed - round(passed)) - off) * self.period),
                            number + whole)
        self.confidence += 0.45 * (found - self.confidence)
        self._backbeat(bands, lag, back[k])
        self._learn_bass(bands, now)

    def _backbeat(self, bands, lag, back):
        """Number the beats so that the snare falls on odd ones."""
        snare = bands[2] + 0.5 * bands[3] - 0.9 * bands[0]
        sums = [0.0, 0.0]
        at = self._count
        filled = snare.shape[0]
        number = self._anchor[1]
        for k in range(int((filled - back - 3) / lag)):
            i = int(round(filled - 1 - back - k*lag))
            sums[(number - k) % 2] += float(snare[max(0, i-3):i+4].max())
        if sums[0] > 1.25 * max(0.05, sums[1]) and at % (4 * self.every) == 0:
            self._anchor = (self._anchor[0], number + 1)

    def _learn_bass(self, bands, now):
        """Which sixteenths of the bar hit low, newest bars first."""
        low = bands[0] + 0.7 * bands[1]
        filled = len(low)
        ages = np.arange(filled - 1, -1, -1) * self.step
        at, number = self._anchor
        beats = number + (now - ages - at) / self.period
        slots = np.round(beats * 4).astype(int) % STEPS
        weight = low * 0.75**(ages / (4 * self.period))
        found = np.bincount(slots, weight, STEPS)
        top = float(found.max())
        self.pattern = tuple((i / 4, float(v / top)) for i, v in enumerate(found)
                             if v > 0.3 * top) if top > 0.05 else ()

    def bass(self, beat):
        """The low end expected at a beat, 0 to 1. Dives ahead of each hit."""
        value = 0.0
        for place, strength in self.pattern:
            d = (beat - place + 2) % 4 - 2
            if -0.24 < d < 0.6:
                shape = 1 - d/0.6 if d >= 0 else 1 + d/0.24
                value = max(value, strength * shape * shape)
        return value

    def _measure_drive(self, bands, filled):
        recent = bands[:, -min(filled, int(4 / self.step)):]
        seconds = recent.shape[1] * self.step
        punch = float(recent[0].sum() + 0.5 * recent[1].sum()) / seconds
        crisp = float(recent[2].sum() + 0.7 * recent[3].sum()) / seconds
        pace = 0.0
        if self.period:
            pace = max(0.0, min(1.0, (60 / self.period - 70) / 75))
        want = (0.52 * math.sqrt(min(1, punch / 9))
                + 0.16 * math.sqrt(min(1, crisp / 11))
                + 0.32 * pace * min(1.0, 2 * self.confidence))
        want *= min(1.0, self._level * 2.2)
        self.drive += 0.35 * (want - self.drive)

    # -- readers --------------------------------------------------------------

    def playing(self, t):
        return t - self.heard_at < QUIET

    @property
    def locked(self):
        return self.period > 0 and self.confidence > LOCK

    def beat(self, t):
        """Beats since the start at time t. Whole numbers fall on the beat."""
        at, number = self._anchor
        return number + (t - at) / self.period if self.period else 0.0
