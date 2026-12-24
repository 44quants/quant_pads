# SPDX-License-Identifier: GPL-3.0-or-later
"""SWING: the agents throw a party on both LCDs.

They walk in, put a hand to an ear and show the raw onsets on their visors
until the beat is found. The tempo pops up, and everyone starts to dance,
each with their own step on the shared clock. Nobody dances in pairs, but
they look at each other, answer glances and greet whoever walks in.
Everything here exists only while the party lasts.
"""

import math
import random

from . import clock, console, groove, lcd, moves, personas, robot, spectrum, stage

# Onset windows, display polling and the panel all lag. The dancers read
# the beat this far ahead, so the nod and the kick meet.
LEAD = 0.055
CURTAIN = 0.55                  # the info and tape screens sink out of view
EXIT = 2.6                      # nobody stays longer than this after the lights
SLOTS = (44, 128, 212, 324, 408, 492)
BOOTH = 4                       # the DJ's place, the middle of the right screen
CAST = 5
OFF = 70                        # pixels past the edge where nobody is visible

_BITS = {"0": ("###", "#.#", "#.#", "#.#", "###"), "1": (".#.", "##.", ".#.", ".#.", "###")}

# Which clock makes each headgear step on the beat. See personas.py.
_GEAR = {"claude": 1/6, "codex": 1/4, "opencode": 1/5, "gemini": 1/5, "devin": 1/3,
         "cursor-agent": 1/2, "amp": 1/3, "goose": 1/5, "ollama": 1.25,
         "chatgpt": 1/4, "perplexity": math.pi/3, "copilot": 1/2, "grok": math.pi/8}


def _line(c, x, y, u, v, size=2):
    n = max(1, round(max(abs(u - x), abs(v - y))))
    for i in range(n + 1):
        c.fill_rect(round(x + (u-x)*i/n), round(y + (v-y)*i/n), size, size)


# -- sprites -----------------------------------------------------------------

def _helmet(name, frame):
    t = frame / 4 * _GEAR.get(name, 0.25)
    return lambda c, x, y: robot.helmet(c, x, y, t + 0.001, True, name)


def _band(c, x, y):
    # Behind the helmet, so the headgear stays in view.
    for i, half in enumerate((20, 25, 28, 31)):
        c.fill_rect(x - half, y - 2 + i, 2*half + 1, 1)
    for side in (-1, 1):
        c.fill_rect(x + side*32 - 1, y + 1, 3, 9)


def _cups(c, x, y):
    for side in (-1, 1):
        robot._rounded(c, x + side*34 - 5, y + 8, 11, 19)
        c.fill_rect(x + side*34 - 1, y + 13, 3, 9, False)


def _torso(blink):
    def draw(c, x, y):
        c.fill_rect(x - 5, y, 11, 4)
        for i, half in enumerate((15, 19, 21, 22, 23, 23)):
            c.fill_rect(x - half, y + 3 + i, 2*half + 1, 1)
        c.fill_rect(x - 23, y + 9, 47, 10)
        c.fill_rect(x - 20, y + 6, 41, 13, False)
        c.fill_rect(x - 3, y + 8, 7, 4)
        if not blink:
            c.fill_rect(x - 2, y + 9, 5, 2, False)
    return draw


def _eyes(kind, gx, gy):
    def draw(c, x, y):
        for side in (-1, 1):
            ex = x + side*12
            if kind == "smile" or (kind == "wink" and side == 1):
                robot.smiling_eye(c, ex, y)
            elif kind == "closed":
                for i in range(-6, 7):          # lashes down, lost in the music
                    c.fill_rect(ex + i, y + 2 - abs(i)*2//4, 1, 2)
            elif kind == "flat":
                c.fill_rect(ex - 7, y - 2, 15, 5)
                c.fill_rect(ex + gx - 2, y - 1, 5, 3, False)
            else:
                robot._rounded(c, ex - 7, y - 6, 15, 13)
                c.fill_rect(ex + gx - 3, y + gy - 3, 7, 7, False)
                c.fill_rect(ex + gx - 2, y + gy - 2, 2, 2)
        if kind == "shades":
            c.fill_rect(x - 25, y - 8, 51, 17, False)
            robot.sunglasses(c, x, y - 7)
    return draw


def _mouth(kind):
    def draw(c, x, y):
        fill = c.fill_rect
        if kind.startswith("sing"):
            h = int(kind[4:])
            fill(x - 3, y - 1, 7, 2 + h)
            if h:
                fill(x - 1, y, 3, h, False)
        elif kind == "o":
            fill(x - 2, y - 1, 5, 6)
            fill(x - 1, y, 3, 4, False)
        elif kind == "flat":
            fill(x - 5, y + 2, 11, 2)
        elif kind == "smirk":
            fill(x - 4, y + 2, 9, 2)
            fill(x + 4, y, 3, 3)
        else:
            fill(x - 4, y + 2, 9, 2)
            for side in (-1, 1):
                fill(x + 5*side - 1, y, 3, 3)
            if kind == "grin":
                fill(x - 3, y, 7, 6)
        for side in (-1, 1):
            for i in (-2, 1):
                fill(x + side*20 + i, y + 1, 2, 3)
    return draw


def _hand(shape, frame):
    def draw(c, x, y):
        fill = c.fill_rect
        if shape == "mitt":                     # the pair from the keyboard
            fill(x - 7, y + 2, 15, 5)
            for i in (-5, 0, 5):
                fill(x + i - 1, y, 3, 8)
                fill(x + i - 2, y + 5, 1, 3, False)
            return
        if shape == "palm":                     # flat, pushing the ceiling
            fill(x - 9, y, 19, 3)
            fill(x - 6, y + 3, 13, 4)
            return
        fingers = int(shape[1]) if shape[0] == "f" else 0
        fill(x - 7, y + 2, 15, 6)
        fill(x - 6, y + 1, 13, 8)
        for i in range(3):
            fx = x - 6 + 5*i
            if fingers >> (2 - i) & 1:
                fill(fx, y - 5, 3, 8)
            else:
                fill(fx + 3, y + 1, 1, 4, False)
        if shape == "baton":
            _line(c, x, y, x + 9, y - 12, 2)
        elif shape == "stick":
            _line(c, x, y + 3, x + (-13 if frame else 13), y + 1, 2)
        elif shape == "glow":
            angle = frame * math.pi / 8
            u, v = 15*math.cos(angle), 15*math.sin(angle)
            _line(c, x - u, y + 4 - v, x + u, y + 4 + v, 3)
        elif shape == "lamp":                   # everyone, cursors in the air
            c.frame_rect(x - 6, y - 13, 13, 15)
            fill(x - 5, y - 12, 11, 13, False)
            if frame:
                fill(x - 3, y - 10, 7, 9)
    return draw


def _keys(c, x, y):
    c.fill_rect(x - 34, y, 69, 9)
    c.fill_rect(x - 36, y + 3, 73, 5)
    for i in range(11):
        c.fill_rect(x - 31 + i*6, y + 2, 3, 2, False)
        if i < 3 or i > 7:
            c.fill_rect(x - 31 + i*6, y + 5, 3, 2, False)
    c.fill_rect(x - 13, y + 5, 27, 2, False)


def _bubble(text, font):
    w = len(text) * (font.width + 1) + 5

    def draw(c, x, y):
        c.fill_rect(x - w//2, y, w, font.height + 3)
        c.fill_rect(x - 2, y + font.height + 3, 5, 1)
        c.fill_rect(x - 1, y + font.height + 4, 3, 1)
        c.text(x - w//2 + 3, y + 2, text, font, on=False)
    return draw


def _digit(bit):
    return lambda c, x, y: console.stamp(c, x, y, _BITS[bit])


def _star(c, x, y):
    console.stamp(c, x - 3, y - 3, robot.STAR)


# -- cast --------------------------------------------------------------------

class Dancer:
    def __init__(self, rng, name, x, slot, now):
        self.name = name
        self.x = float(x)
        self.slot = slot
        self.state = "walk"         # walk, listen, dance
        self.since = now
        self.arrived = False
        self.leaving = False
        self.found = None           # when this one got the beat
        self.patience = rng.uniform(1.4, 3.0)
        self.phones = rng.random() < 0.5 and name != "aider"
        self.shades = rng.random() < 0.2
        self.flair = rng.uniform(0.85, 1.15)
        self.offset = rng.choice((0, 2, 4, 6))
        self.step = self.last = None
        self.changed = -9.0         # beat of the last change of step
        self.until = 0.0
        self.turn = self.gaze = self.gaze_y = 0.0
        self.eyes_on = None         # another dancer, or None for the listener
        self.glance_until = 0.0
        self.reply = None           # (beat, dancer) who looked at us
        self.greet_until = 0.0
        self.grin_until = 0.0
        self.visor = ""
        self.visor_until = 0.0
        self.warm = 0.0             # grows from first nod to full dance
        self.blink = rng.uniform(0, 4)

    def walk_to(self, slot, now):
        self.slot, self.state, self.since = slot, "walk", now


class Party:
    def __init__(self, font, now, rng=None):
        self.font = font
        self.rng = rng or random.Random()
        self.groove = groove.Groove(spectrum.STEP)
        self.sprites = stage.Sprites()
        self.stage = stage.Stage()
        self.began = now
        self.wanted = True          # the SWING button, set by the HID thread
        self.leaving_at = None
        self.done = False
        self._at = now
        self._drawn = None
        self.pos = 0.0              # the beat everyone is on, never runs back
        self.pace = 1.0             # seconds per beat of that clock
        self.vigor = 0.0            # how much the music moves them right now
        self.dancers = []
        self.bench = list(personas.PERSONAS)
        self.rng.shuffle(self.bench)
        self.dj = None
        self.booth = 0.0            # 0 under the floor, 1 in place
        self.spin = 0.0
        self._drops = 0
        self.party_until = 0.0      # everyone jumps until this beat
        self.wave_from = None
        self.confetti = []
        self.wall = [0.0] * (stage.WIDTH // 8 + 2)
        self._wall_at = 0.0
        self.levels = [0.0] * 4
        self._next_scene = 8.0
        self._dj_since = 0.0
        self._quiet_since = None
        self._arrivals = [now + d for d in (0.15, 0.6, 1.2, 4.5, 8.0)]

    # -- lifecycle ------------------------------------------------------------

    def feed(self, levels, age):
        """Capture thread. Age is how long ago the hop was heard."""
        self.groove.feed(levels, clock.now() - age)

    def _leave(self, now):
        """Lights on. Everyone walks out by the nearest door."""
        self.leaving_at = now
        self._arrivals = []
        for d in self.dancers:
            self._send_off(d, now)

    def _rejoin(self, now):
        """SWING again before the last one is out. Turn around."""
        self.leaving_at = None
        self.began = now - CURTAIN * (1 - self._curtain(now))
        for d in self.dancers:
            d.leaving = False
            d.walk_to(d.slot, now)
        self._arrivals = [now + 1.5*i for i in range(1, CAST + 1 - len(self.dancers))]

    def _send_off(self, d, now):
        d.leaving = True
        d.state, d.since = "walk", now

    # -- one frame ------------------------------------------------------------

    def frame(self, now, levels):
        """Move everybody to time now and paint the stage. Once per frame."""
        if self._drawn == now:
            return
        dt = max(0.0, min(0.1, now - self._at))
        self._at = self._drawn = now
        self.levels = levels
        if self.wanted != (self.leaving_at is None):
            (self._rejoin if self.wanted else self._leave)(now)
        self._keep_time(now, dt)
        self._direct(now)
        for d in self.dancers:
            self._move(d, now, dt)
        gone = [d for d in self.dancers if d.leaving and
                not -OFF < d.x < stage.WIDTH + OFF]
        for d in gone:
            self.dancers.remove(d)
            self.bench.append(d.name)
            if d is self.dj:
                self.dj = None
        if self.leaving_at is not None and (
                not self.dancers and self.booth <= 0 or now - self.leaving_at > EXIT):
            self.done = True
        self._paint(now, dt)

    def _keep_time(self, now, dt):
        g = self.groove
        playing = g.playing(now)
        if g.period and playing:
            self.pace += (g.period - self.pace) * min(1, dt * 6)
            # Slide onto the predicted beat. Jumping there would look broken.
            error = g.beat(now + LEAD) - self.pos
            error = (error + 1) % 2 - 1
            self.pos += dt / self.pace * (1 + max(-0.45, min(0.45, 2.2 * error)))
        else:
            self.pace += (1.05 - self.pace) * min(1, dt)
            self.pos += dt / self.pace
        want = 0.0
        if playing:
            self._quiet_since = None
            want = 0.35 + 0.65 * g.drive if g.period else 0.3
        elif self._quiet_since is None:
            self._quiet_since = now
        self.vigor += (want - self.vigor) * min(1, dt * (4 if want < self.vigor else 2))
        self.spin += dt * (3.5 if playing else 0.0)
        if g.drops != self._drops:
            self._drops = g.drops
            if g.locked:
                self._drop()

    def _drop(self):
        """The kick is back. Hands up, bits everywhere."""
        self.party_until = math.ceil(self.pos) + 4
        for d in self.dancers:      # one shared jump, then everyone's own thing
            d.until = min(d.until, self.party_until)
        self.confetti = [[self.rng.uniform(0, stage.WIDTH), self.rng.uniform(-50, -4),
                          self.rng.uniform(28, 55), self.rng.choice("01")]
                         for _ in range(44)]

    # -- directing ------------------------------------------------------------

    def _free(self):
        taken = {d.slot for d in self.dancers if not d.leaving}
        return [s for s in range(len(SLOTS)) if s not in taken]

    def _invite(self, now, slot=None):
        free = self._free()
        if not free or not self.bench:
            return None
        if slot is None:
            # Spread out first. The booth belongs to the DJ.
            free = [s for s in free if s != BOOTH] or free
            crowd = [d.slot for d in self.dancers]
            slot = max(free, key=lambda s: (min((abs(s-o) for o in crowd), default=9),
                                            self.rng.random()))
        x = -OFF + 4 if slot < 3 else stage.WIDTH + OFF - 4
        d = Dancer(self.rng, self.bench.pop(0), x, slot, now)
        self.dancers.append(d)
        # Somebody notices who comes through the door.
        near = [o for o in self.dancers if o is not d and o.state != "walk"]
        if near:
            host = min(near, key=lambda o: abs(o.x - SLOTS[slot]))
            host.greet_until = now + 2.6
            host.eyes_on, host.glance_until = d, now + 3.2
        return d

    def _direct(self, now):
        g = self.groove
        if self.leaving_at is not None:
            return
        while self._arrivals and now >= self._arrivals[0]:
            self._arrivals.pop(0)
            if len(self.dancers) < CAST:
                self._invite(now)
        settled = [d for d in self.dancers if d.state != "walk"]
        if self.dj is None and settled and now - self.began > 3.0:
            self._new_dj(now, settled)
        if not (g.period and g.playing(now)) or self.pos < max(
                self._next_scene, self.party_until):
            return
        calm = g.drive < 0.42
        self._next_scene = 4 * math.floor(self.pos / 4) + (8 if calm else self.rng.choice((4, 8)))
        dancing = [d for d in self.dancers if d.state == "dance" and d is not self.dj]
        if not dancing:
            return
        if self.pos - self._dj_since > 72 and not g.breakdown and len(dancing) > 1:
            self._new_dj(now, dancing)
            return
        scene = self.rng.choices(
            ("stroll", "swap", "visor", "wave", "trick"),
            (3, 3, 2, 0 if calm else 1.6, 1))[0]
        d = self.rng.choice(dancing)
        if scene == "stroll":
            free = [s for s in self._free() if s != BOOTH]
            if free:
                d.walk_to(self.rng.choice(free), now)
        elif scene == "swap" and len(self.dancers) >= CAST - 1:
            self._send_off(d, now)
            self._arrivals.append(now + 1.2)
        elif scene == "visor":
            d.visor = self.rng.choice(("levels", "scope", "bits"))
            d.visor_until = self.pos + 8
        elif scene == "wave":
            self.wave_from = math.ceil(self.pos)
        else:
            d.shades = not d.shades
            d.grin_until = now + 2

    def _new_dj(self, now, candidates):
        """The booth changes hands. The old DJ goes back to the floor."""
        d = min(candidates, key=lambda o: (abs(o.x - SLOTS[BOOTH]) > 170,
                                           self.rng.random()))
        old, self.dj = self.dj, d
        self._dj_since = self.pos
        place = d.slot
        d.walk_to(BOOTH, now)
        d.phones = d.name != "aider"
        if old is not None:
            old.walk_to(place if place != BOOTH else 3, now)

    # -- one dancer -----------------------------------------------------------

    def _move(self, d, now, dt):
        g = self.groove
        if d.state == "walk":
            self._walk(d, now, dt)
        elif d.state == "listen":
            ready = now - d.since > d.patience
            if g.locked and ready and g.playing(now):
                d.found = now
                d.visor, d.visor_until = "tempo", self.pos + 4
                d.state, d.since = "dance", now
                d.changed, d.last = self.pos, None
                d.step, d.until = "nod", 4*math.floor(self.pos/4) + 8 + d.offset
            elif now - d.since > 6 and g.playing(now) and not g.period:
                # No beat in here. Float along with it instead.
                d.state, d.since = "dance", now
                d.step, d.until, d.changed = "float", self.pos + 8, self.pos
        elif not g.playing(now) and now - (self._quiet_since or now) > 0.4:
            d.state, d.since, d.found = "listen", now, None
            d.visor = ""
        d.warm = max(0.0, min(1.0, d.warm + (dt/6 if d.state != "listen" else -dt)))
        if d.state == "dance" and self.pos >= d.until:
            taken = {o.step for o in self.dancers if o is not d}
            drive = g.drive * (0.6 + 0.4*d.warm) if g.period else 0.0
            d.last, d.step = d.step, moves.pick(self.rng, d.name, drive, taken)
            d.changed = self.pos
            d.until = 4*math.floor(self.pos/4) + self.rng.choice((8, 8, 16))
        if d.visor and self.pos >= d.visor_until:
            d.visor = ""
            d.grin_until = now + 1.2
        self._attend(d, now, dt)

    def _walk(self, d, now, dt):
        goal = SLOTS[d.slot]
        if d.leaving:
            goal = -OFF - 6 if d.x < stage.WIDTH/2 else stage.WIDTH + OFF + 6
        way = goal - d.x
        speed = 76 if self.leaving_at is None else 215
        if self.leaving_at is None and not d.arrived and not d.leaving:
            speed = 100
        # Each stride pushes off on the half beat.
        speed *= 1 + 0.45 * math.cos(4 * math.pi * self.pos)
        if not d.leaving:
            speed *= min(1, 0.25 + abs(way) / 30)
        d.x += math.copysign(min(abs(way), speed * dt), way)
        if abs(goal - d.x) < 0.5 and not d.leaving:
            first, d.arrived = not d.arrived, True
            if d.found and not first:
                d.state, d.changed, d.last = "dance", self.pos, None
            else:
                d.state = "listen"
            d.since = now

    def _attend(self, d, now, dt):
        """Look at somebody, notice being looked at, or face the listener."""
        if d.reply and self.pos >= d.reply[0]:
            d.eyes_on, d.glance_until = d.reply[1], now + 1.4
            d.grin_until = now + 1.4
            d.reply = None
        if d.eyes_on is not None and (now > d.glance_until or
                                      d.eyes_on not in self.dancers):
            d.eyes_on = None
        if d.eyes_on is None and self.rng.random() < dt / 3.2 and len(self.dancers) > 1:
            others = [o for o in self.dancers if o is not d]
            walkers = [o for o in others if o.state == "walk"]
            other = (self.rng.choice(walkers) if walkers else
                     self.dj if self.dj in others and self.rng.random() < 0.3 else
                     min(others, key=lambda o: abs(o.x - d.x) * self.rng.uniform(0.6, 1.6)))
            d.eyes_on, d.glance_until = other, now + self.rng.uniform(1.0, 2.4)
            if other.eyes_on is None and self.rng.random() < 0.65:
                other.reply = (math.floor(self.pos) + 2, d)     # a beat to notice
        turn = 0.0
        if d.state == "walk":
            goal = SLOTS[d.slot] if not d.leaving else (
                -OFF if d.x < stage.WIDTH/2 else stage.WIDTH + OFF)
            turn = math.copysign(0.8, goal - d.x)
        if d.eyes_on is not None:
            turn = max(-1, min(1, (d.eyes_on.x - d.x) / 70))
        ease = min(1, dt * 11)
        d.turn += (turn - d.turn) * ease
        d.gaze += (turn - d.gaze) * min(1, dt * 20)

    def _pose(self, d, now):
        """Where the dancer's body is on this beat."""
        b, a = self.pos, self.vigor * d.flair * (0.35 + 0.65*d.warm)
        g = self.groove
        if d.state == "walk":
            s = math.sin(2 * math.pi * b)
            way = 1 if d.turn > 0 else -1
            pose = moves.Pose(1.5 + 1.5 * math.cos(4 * math.pi * b), 3*way + s, 0,
                              ((-25, 48 - 4*s, "mitt"), (25, 48 + 4*s, "mitt")))
        elif d.state == "listen":
            if not g.playing(now):
                return self._puzzled(d, now)
            # Hand to the ear, head tilted. The nod creeps in before the lock.
            side = 1 if d.offset % 4 else -1
            near = 34 + round(math.sin(now * 5 + d.blink) > 0.6)
            cup, rest = (near*side, 27, "f7"), (-21*side, 50, "mitt")
            return moves.Pose(1.5 * g.confidence, 4*side, 0,
                              (rest, cup) if side > 0 else (cup, rest),
                              "closed" if (now + d.blink) % 3 < 1.6 else "",
                              "flat", (0.4*side, -0.9))
        elif d is self.dj:
            pose = self._spin(d, b, a, now)
        elif b < self.party_until and g.locked:
            pose = moves._jump(b + (d.offset % 4 == 2), a)
        elif g.breakdown and g.locked and d.offset % 4 == 0:
            # The kick is gone. Rise with the tension, shaking.
            rise = min(1, g._gone / 8)
            shake = math.sin(now * 40) * rise
            wave = 4 * math.sin(math.pi * b / 2)
            y = 46 - 34*rise + 4*moves.hit(b)
            pose = moves.Pose(2, wave, 0, ((-42 + wave, y + shake, "f7"),
                                           (42 + wave, y - shake, "f7")),
                              "", "o", (0, -1))
        else:
            pose = moves.MOVES[d.step](b, a)
            blend = moves.smooth((b - d.changed) / 1.0)
            if d.last and blend < 1:
                old = moves.MOVES[d.last](b, a)
                pose = pose._replace(
                    lean=old.lean + (pose.lean - old.lean)*blend,
                    shift=old.shift + (pose.shift - old.shift)*blend,
                    hands=tuple((o[0] + (n[0]-o[0])*blend, o[1] + (n[1]-o[1])*blend, n[2])
                                for o, n in zip(old.hands, pose.hands)),
                    prop=pose.prop if pose.prop == "keys" else "")
        if self.wave_from is not None and d.state == "dance" and d is not self.dj:
            # A wave rolls across both screens, one place per half beat.
            crest = (b - self.wave_from) - d.x / stage.WIDTH * 3
            up = max(0.0, 1 - abs(crest - 0.5) / 0.75)
            if up > 0:
                pose = pose._replace(hands=tuple(
                    (h[0] + (side*42 - h[0])*up, h[1] + (8 - h[1])*up, "f7" if up > 0.3 else h[2])
                    for side, h in zip((-1, 1), pose.hands)), mouth="grin", prop="")
        if now < d.greet_until and pose.prop != "keys" and d.eyes_on is not None:
            side = 1 if d.eyes_on.x > d.x else 0
            hands = list(pose.hands)
            hands[side] = ((side*2-1)*44 + 4*math.sin(2*math.pi*b), 17, "f7")
            pose = pose._replace(hands=tuple(hands), mouth="grin")
        return pose

    def _puzzled(self, d, now):
        """The music stopped. Who touched the cable?"""
        quiet = now - (self._quiet_since or now)
        breath = math.sin(now * 2 + d.blink)
        look = 0.9 * math.sin(now * 1.4 + d.blink)
        up = 9 if 1.5 + d.offset/4 < quiet % 9 < 3.5 + d.offset/4 else 0
        return moves.Pose(1 + breath, 0, 0, ((-24 - up, 50 - up, "f7" if up else "mitt"),
                                             (24 + up, 50 - up, "f7" if up else "mitt")),
                          "", "flat", (look, 0), "?" if up else "")

    def _spin(self, d, b, a, now):
        """Behind the decks. The scratch hand follows the real snare."""
        g = self.groove
        heard = max(g.hits[2], g.hits[3])
        jerk = 9 * math.exp(-(now - heard) / 0.09) * (1 if int(b*2) % 2 else -1)
        bar = int(b // 4) % 4
        if b < self.party_until and g.locked:
            up = 30 - 22*moves.hit(b)
            return moves.Pose(5, 0, 0, ((-25 + jerk, 43, "mitt"), (43, up, "f0")),
                              "smile", "grin")
        left = (-25 + jerk, 43, "mitt")
        if bar in (0, 2) or a < 0.35:
            right = (35, 25 + 2*moves.hit(b), "f0")                 # cueing
        elif bar == 1:
            right = (8 + 2*math.sin(math.pi*b/2), 43, "f0")         # riding the filter
        else:
            right = (43, 28 - 20*moves.hit(b), "f4" if a < 0.7 else "f0")
        look = (-0.5, 0.9) if bar % 2 == 0 else None
        return moves.Pose(2 + 4*a, 3*math.cos(math.pi*b/2), 0, (left, right), "", "", look)

    # -- painting -------------------------------------------------------------

    def _curtain(self, now):
        """1 while the info and tape screens are fully up, 0 once they sank."""
        if self.leaving_at is not None:
            return moves.smooth((now - self.leaving_at - 0.25) / CURTAIN)
        return 1 - moves.smooth((now - self.began) / CURTAIN)

    def screen(self, half, now, draw_ui):
        """The finished panel. The normal screen is drawn only while it moves."""
        up = self._curtain(now)
        under = None
        if up > 0:
            c = lcd.Canvas()
            draw_ui(c)
            sink = round((1 - up) * lcd.HEIGHT) * lcd.ROW_BYTES
            under = (bytes(sink) + bytes(c.buf))[:len(c.buf)]
        return self.stage.panel(half, under)

    def _paint(self, now, dt):
        st = self.stage
        st.clear()
        self._paint_wall(now, dt)
        self._paint_confetti(dt)
        # Those standing further from their place walk in front.
        for d in sorted(self.dancers, key=lambda d: (d.state == "walk", d is not self.dj)):
            if d is not self.dj or d.state == "walk":
                self._paint_dancer(d, now)
            else:
                self._paint_dancer(d, now, hands=False)
        here = self.dj is not None and self.dj.state != "walk" and self.leaving_at is None
        self.booth = max(0.0, min(1.0, self.booth + (dt if here or (
            self.dj and self.booth > 0 and self.leaving_at is None) else -dt) * 2.5))
        if self.booth > 0:
            self._paint_booth(now)
        if self.dj is not None and self.dj.state != "walk":
            self._paint_hands(self.dj, self._pose(self.dj, now), self.dj.x, now)

    def _paint_wall(self, now, dt):
        """An LED wall. The sound rolls out from the booth across both screens."""
        fade = 1 - self._curtain(now)
        self._wall_at += dt
        while self._wall_at > 0.02:
            self._wall_at -= 0.02
            low, _, mid, high = self.levels
            self.wall.insert(0, max(low, 0.8*mid, 0.6*high))
            self.wall.pop()
        rows = [0] * 8
        for k in range(4, stage.WIDTH, 8):
            level = self.wall[abs(k - SLOTS[BOOTH]) // 8] * fade
            for r in range(min(8, int(level * 7.5))):
                rows[r] |= 1 << stage.TOTAL - stage.MARGIN - 1 - k
        for r, bits in enumerate(rows):
            self.stage.on[60 - 8*r] |= bits

    def _paint_dancer(self, d, now, hands=True):
        st, get = self.stage, self.sprites.get
        g = self.groove
        pose = self._pose(d, now)
        beat = moves.hit(self.pos) if d.state != "listen" else moves.hit(self.pos) * g.confidence
        drop = pose.dip * beat if g.playing(now) else pose.dip
        if pose.mouth == "grin" and self.pos < self.party_until and d.state == "dance":
            drop = -7 * math.sin(math.pi * (self.pos % 1))
        x = d.x + pose.shift
        y = 12.5 + drop
        blink = beat > 0.55
        st.put(get(("torso", blink), _torso(blink), ((-20, 3, 41, 20),)),
               d.x + pose.shift/2, 47 + max(-2, drop/3))
        lean = pose.lean
        if d.name == "amp":         # a level meter for hair, wired to the music
            tall = tuple(round(4 * v) for v in self.levels)
            helmet = get(("amp", tall), self._amp(tall), ((-29, 0, 59, 35),))
        else:
            loop = {"ollama": 8, "copilot": 36, "opencode": 24, "aider": 1,
                    "perplexity": 8}.get(d.name, 16)
            frame = int(self.pos * 4) % loop
            helmet = get((d.name, frame), _helmet(d.name, frame), ((-29, 0, 59, 35),))
        lift = 14 * (1 - self._phones_on(d, now)) if d.phones else 14
        if lift < 14:
            st.put(get("band", _band), x, y - lift, lean)
        st.put(helmet, x, y, lean)
        if lift < 14:
            st.put(get("cups", _cups), x, y - lift, lean)
        self._paint_face(d, pose, x, y, lean, beat, now)
        if pose.prop == "?":
            st.put(get("?", _bubble("?", self.font)), x + 38, 2)
        if hands:
            if pose.prop == "keys":
                st.put(get("keys", _keys, ((-36, 0, 73, 9),)), d.x, 54)
            self._paint_hands(d, pose, x, now)

    @staticmethod
    def _phones_on(d, now):
        """They go on during the first moments at a new place."""
        if not d.arrived:
            return 0.0
        return moves.smooth((now - d.since) / 0.5) if d.state == "listen" else 1.0

    @staticmethod
    def _amp(tall):
        def draw(c, x, y):
            robot.helmet(c, x, y, 0.001, False, "amp")
            c.fill_rect(x - 21, y - 14, 43, 14, False)
            for i, band in enumerate((0, 1, 2, 3, 2, 1, 0)):
                h = 1 + round(2.2 * tall[band])
                c.fill_rect(x - 20 + i*6, y - h, 4, h)
        return draw

    def _paint_face(self, d, pose, x, y, lean, beat, now):
        st, get = self.stage, self.sprites.get
        fx = round(4 * d.turn)
        # The face slides down the visor as the head nods forward.
        fy = round(1.6 * beat * min(1, pose.dip / 4))
        # The helmet leans, so the features need the same shear.
        visor = d.visor if d.state == "dance" else ""
        if d.state == "listen" and self.groove.playing(now) and now - d.since > 0.9:
            visor = "scope"         # still searching for the beat in there
        if visor:
            self._paint_visor(visor, x + lean*0.55, y, now)
            return
        eyes, mouth = pose.eyes, pose.mouth
        if d.eyes_on is not None and eyes in ("closed", "flat"):
            eyes = ""               # nobody greets a friend with closed eyes
        if now < d.grin_until:
            mouth = "grin"
            eyes = "smile" if not eyes and d.eyes_on is None else eyes
        look = pose.look if d.eyes_on is None else None
        gx, gy = look or (d.gaze, 0.3*beat)
        if (now + d.blink) % 3.9 < 0.13 and not eyes:
            eyes = "closed"
        if d.shades and d.state == "dance":
            eyes = "shades"
        if not mouth:
            # Humming along with whatever is in the middle of the mix.
            mid = self.levels[2] if d.offset in (2, 6) and self.vigor > 0.5 else 0
            mouth = f"sing{round(3*mid)}" if mid > 0.4 else "smile"
        gx, gy = round(4 * gx), round(3 * gy)
        if eyes in ("smile", "closed", "shades"):
            gx = gy = 0
        st.put(get(("eyes", eyes, gx, gy), _eyes(eyes, gx, gy), outline=False),
               x + fx, y + 14 + fy, lean)
        st.put(get(("mouth", mouth), _mouth(mouth), outline=False),
               x + fx, y + 22 + fy, lean)

    def _paint_visor(self, kind, x, y, now):
        """What the agent hears, straight from the analyzer."""
        bar = self.stage.bar
        left, top = round(x) - 23, round(y) + 6
        g = self.groove
        if kind == "tempo" and g.period:
            text = f"{60/g.period:.0f}"
            w = len(text) * (self.font.width + 1)
            sprite = self.sprites.get(("tempo", text), lambda c, cx, cy: (
                c.text(cx - w//2 + 1, cy, text, self.font),
                c.text(cx - 13, cy + 12, "BPM", self.font)), outline=False)
            self.stage.put(sprite, x, top)
        elif kind == "bits":
            n = math.floor(self.pos) % 16
            for i in range(4):
                on = n >> (3 - i) & 1
                bar(left + 1 + i*12, top + 3, 9, 15)
                bar(left + 3 + i*12, top + 5, 5, 11, False)
                if on:
                    bar(left + 1 + i*12, top + 3, 9, 15)
        elif kind == "scope":
            for i in range(23):
                h = round(10 * self.wall[i])
                bar(left + 1 + i*2, top + 10 - h, 1, 2*h + 1)
        else:
            for i, band in enumerate((0, 0, 1, 1, 2, 2, 3, 3)):
                h = round(20 * self.levels[band] * (1 if i % 2 == 0 else 0.8))
                for k in range(0, max(2, h), 3):
                    bar(left + i*6, top + 19 - k, 5, 2)

    def _paint_hands(self, d, pose, x, now):
        st, get = self.stage, self.sprites.get
        for side, (hx, hy, shape) in enumerate(pose.hands):
            frame = 0
            if shape == "glow":
                frame = int(self.pos * 4 + side*3) % 8
            elif shape == "lamp":
                frame = int(self.pos % 1 < 0.6)
            elif shape == "stick":
                frame = side
            solid = ((-7, 0, 15, 8),)
            st.put(get((shape, frame), _hand(shape, frame), solid), x + hx, hy)
        if pose.prop == "clap":
            for dx, dy in ((-20, 34), (20, 34), (0, 30)):
                st.put(get("star", _star), x + dx, dy)
        elif pose.prop == "snap":
            for hx, hy, _ in pose.hands:
                st.put(get("star", _star), x + hx + math.copysign(12, hx), hy - 6)

    def _paint_booth(self, now):
        """Two decks and a mixer. The front panel is the live spectrum."""
        st, bar = self.stage, self.stage.bar
        x, y = SLOTS[BOOTH], 48 + round(20 * (1 - moves.smooth(self.booth)))
        bar(x - 47, y - 1, 95, 18, False)
        for side in (-1, 1):
            cx = x + side*27
            for i, half in enumerate((9, 13, 15, 13, 9)):
                bar(cx - half, y - 1 + i, 2*half + 1, 1)
            # A label mark going round shows the record turning.
            mark = math.cos(self.spin * 2 + side)
            bar(cx + round(9*mark) - 2, y + 1, 5, 1, False)
            bar(cx - 1, y + 1, 3, 1, False)
        bar(x - 47, y + 5, 95, 13)
        bar(x - 45, y + 7, 91, 11, False)
        for i in range(15):
            band = min(3, abs(i - 7) // 2)
            h = round(8 * self.levels[band] * (1 - 0.12 * (i % 2)))
            bar(x - 43 + i*6, y + 15 - h, 4, h + 1)
        for i in (-6, 0, 6):
            bar(x + i - 1, y - round(2*self.levels[1 + (i > 0)]), 3, 4)

    def _paint_confetti(self, dt):
        for bit in self.confetti:
            bit[1] += bit[2] * dt
            self.stage.put(self.sprites.get(bit[3], _digit(bit[3])), bit[0], bit[1])
        self.confetti = [b for b in self.confetti if b[1] < lcd.HEIGHT]
