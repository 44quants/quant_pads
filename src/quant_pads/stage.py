# SPDX-License-Identifier: GPL-3.0-or-later
"""One stage across both LCDs, with sprites as rows of integers.

A robot costs about a millisecond to rasterize and there are up to six on
stage 28 times a second. Each pose is drawn once, kept as integers, then
shifted into place. The gap keeps a walk between the screens believable.
"""

from collections import OrderedDict

from . import lcd

GAP = 24                                # pixels hidden by the bezel
WIDTH = 2 * lcd.WIDTH + GAP
MARGIN = 256                            # room for sprites beyond the edges
TOTAL = WIDTH + 2 * MARGIN
FULL = (1 << TOTAL) - 1
CENTER, TOP = 128, 14                   # sprite origin on its own canvas
LEFT_SHIFT = TOTAL - MARGIN - lcd.WIDTH
_PANEL = (1 << lcd.WIDTH) - 1


class Sprite:
    """Lit pixels and the silhouette that hides whatever stands behind."""

    def __init__(self, draw, solid=(), outline=True):
        c = lcd.Canvas()
        draw(c, CENTER, TOP)
        size = lcd.ROW_BYTES
        on = [0, *(int.from_bytes(c.buf[i:i + size], "big")
                   for i in range(0, len(c.buf), size)), 0]
        mask = list(on)
        if outline:
            wide = [row | row << 1 | row >> 1 for row in on]
            mask = [0] + [wide[i-1] | wide[i] | wide[i+1]
                          for i in range(1, len(on) - 1)] + [0]
        for x, y, w, h in solid:
            block = (1 << w) - 1 << lcd.WIDTH - CENTER - x - w
            for row in range(y + TOP, y + TOP + h):
                if 0 <= row < lcd.HEIGHT:
                    mask[row + 1] |= block
        self.rows = tuple((y - TOP, on[y+1], mask[y+1] & _PANEL)
                          for y in range(lcd.HEIGHT) if mask[y+1])


class Sprites:
    """The poses used lately. Dropped as a whole when the party is over."""

    def __init__(self, limit=700):
        self.limit = limit
        self.kept = OrderedDict()

    def get(self, key, draw, solid=(), outline=True):
        sprite = self.kept.get(key)
        if sprite is None:
            sprite = self.kept[key] = Sprite(draw, solid, outline)
            if len(self.kept) > self.limit:
                self.kept.popitem(last=False)
        else:
            self.kept.move_to_end(key)
        return sprite


class Stage:
    def __init__(self):
        self.on = [0] * lcd.HEIGHT
        self.mask = [0] * lcd.HEIGHT

    def clear(self):
        self.on = [0] * lcd.HEIGHT
        self.mask = [0] * lcd.HEIGHT

    def put(self, sprite, x, y, lean=0.0, foot=48):
        """Blit with the origin at x, y. Lean shears everything above foot."""
        x, y = round(x), round(y)
        if not -CENTER < x < WIDTH + CENTER:
            return
        shift = TOTAL - MARGIN - x - (lcd.WIDTH - CENTER)
        on, mask = self.on, self.mask
        for dy, lit, shape in sprite.rows:
            row = y + dy
            if 0 <= row < lcd.HEIGHT:
                s = shift
                if lean:
                    s -= round(lean * (foot - row) / foot)
                on[row] = on[row] & ~(shape << s) | lit << s
                mask[row] |= shape << s

    def bar(self, x, y, w, h=1, lit=True):
        """A plain rectangle in stage coordinates."""
        x, y = round(x), round(y)
        left, right = max(-MARGIN, x), min(WIDTH + MARGIN, x + w)
        if left >= right:
            return
        block = (1 << right - left) - 1 << WIDTH + MARGIN - right
        for row in range(max(0, y), min(lcd.HEIGHT, y + h)):
            self.mask[row] |= block
            self.on[row] = self.on[row] | block if lit else self.on[row] & ~block

    def panel(self, half, under=None):
        """One LCD framebuffer, over the given one where the stage is empty."""
        shift = LEFT_SHIFT if half == 0 else MARGIN
        size = lcd.ROW_BYTES
        out = bytearray()
        for row in range(lcd.HEIGHT):
            bits = self.on[row] >> shift & _PANEL
            if under is not None:
                below = int.from_bytes(under[row*size:(row+1)*size], "big")
                bits |= below & ~(self.mask[row] >> shift)
            out += (bits & _PANEL).to_bytes(size, "big")
        return out
