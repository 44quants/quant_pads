# Copyright (C) 2026 Krzysztof Suchcicki
# SPDX-License-Identifier: AGPL-3.0-or-later

"""Shared layout primitives for both monochrome displays."""

from . import lcd


def label(c, x, y, width, text, font, align="left", on=True):
    """Fit after glyph expansion, including ligatures and punctuation."""
    text = lcd.display_text(text)
    step = font.width + 1
    limit = (width + 1) // step
    if limit <= 0:
        return
    if len(text) > limit:
        text = text[:limit-1] + "~"
    spare = width - (len(text)*step - 1)
    if align == "center":
        x += spare // 2
    elif align == "right":
        x += spare
    c.text(x, y, text, font, on=on)


def badge(c, x, y, width, text, font):
    h = font.height + 4
    c.fill_rect(x+2, y, width-4, h)
    c.fill_rect(x, y+1, 2, h-2)
    c.fill_rect(x+width-2, y+1, 2, h-2)
    label(c, x+1, y+2, width-2, text, font, "center", False)


def header(c, font, title, detail=""):
    w = min(248, len(title)*(font.width+1) + 10)
    badge(c, 2, 0, w, title, font)
    end = max(w+6, 254 - len(detail)*(font.width+1))
    if end > w+10:
        c.fill_rect(w+6, 6, end-w-10, 1)
    if detail:
        label(c, end, 2, 254-end, detail, font, "right")


def meter(c, x, y, width, height, frac):
    """A segmented gauge with tick marks that stay visible at zero."""
    value = round(max(0, min(1, frac))*width)
    for dx in range(0, width, 6):
        w = min(5, width-dx)
        c.fill_rect(x+dx, y+height//2, w, 1)
        if dx < value:
            c.fill_rect(x+dx, y, min(w, value-dx), height)


def rails(c, font, buttons, knobs):
    """Keep the top and bottom legends on the hardware's 64 px pitch."""
    for i, (button, knob) in enumerate(zip(buttons, knobs)):
        x = i*64
        if button:
            if len(lcd.display_text(button)) <= 6:
                badge(c, x+2, 0, 60, button, font)
            else:
                badge(c, x, 0, 64, button, font)
        else:
            c.fill_rect(x+28, 5, 8, 2)
        c.fill_rect(x+2, 51, 60, 1)
        if knob:
            c.fill_rect(x+28, 50, 8, 3)
            label(c, x, 55, 64, knob, font, "center")


def keys(c, font, rows, y=14, height=50, split=83):
    """Aligned control/action columns between a title and the bottom edge."""
    for i, (key, action) in enumerate(rows):
        top = y + (2*i+1)*height//(2*len(rows)) - font.height//2
        label(c, 3, top, split-8, key, font, "right")
        c.fill_rect(split, top+1, 2, font.height-2)
        label(c, split+8, top, 246-split, action, font)
