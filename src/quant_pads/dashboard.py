# Copyright (C) 2026 Krzysztof Suchcicki
# SPDX-License-Identifier: AGPL-3.0-or-later

"""Control LCD. Keep CPU and RAM fixed across all device counts."""

from . import ui


def _percent(value):
    return f"{min(100, max(0, value*100)):.0f}%" if value is not None else "--"


def _rate(value):
    for unit in ("B", "K", "M", "G", "T"):
        if value < 1024:
            break
        value /= 1024
    return f"{value:.1f}{unit}/s"


def _memory(used, total):
    if not total:
        return "--"
    if total < 1024:
        return f"{used:.0f}/{total:.0f}M"
    if used and used < 100 and total < 102400:
        return f"{used:.0f}M/{total/1024:.0f}G"
    if total < 102400:
        capacity = f"{total/1024:.1f}".removesuffix(".0")
        return f"{used/1024:.1f}/{capacity}G"
    return f"{used/1024:.0f}/{total/1024:.0f}G"


def draw(c, f, sample, now):
    ram = sample.ram_used / sample.ram_total if sample.ram_total else None
    for x, name, frac in ((2, "CPU", sample.cpu/100), (130, "RAM", ram)):
        ui.badge(c, x, 0, 35, name, f)
        ui.label(c, x+87, 2, 37, _percent(frac), f, "right")
        ui.meter(c, x+39, 2, 45, 8, frac or 0)
    c.fill_rect(127, 0, 1, 12)
    gpus = sample.gpus
    if not gpus:
        for i, (name, rate, peak) in enumerate((
                ("NET", sample.net_rate, sample.net_max),
                ("DISK", sample.disk_rate, sample.disk_max))):
            y = 18 + i*15
            c.text(3, y, name, f)
            ui.meter(c, 48, y, 117, 8, rate/max(1, peak))
            ui.label(c, 168, y, 86, _rate(rate), f, "right")
        c.fill_rect(3, 47, 250, 1)
        ui.label(c, 2, 53, 252, "GPU data unavailable", f, "center")
        return

    # Page only the GPU region. The VRAM total always covers all devices.
    pages = (len(gpus)+7)//8
    page = int(now//4) % pages
    visible = gpus[page*8:page*8+8]
    total = sum(g.vram_total for g in gpus)
    used = sum(g.vram_used for g in gpus if g.vram_total)
    cols = 2 if len(gpus) > 4 else 1
    rows = (len(visible)+cols-1)//cols
    if len(gpus) == 1:
        for x, name, rate in ((2, "NET", sample.net_rate), (130, "DSK", sample.disk_rate)):
            c.text(x, 38, name, f)
            ui.label(c, x+31, 38, 90, _rate(rate), f, "right")
        c.fill_rect(127, 36, 1, 12)
    for i, gpu in enumerate(visible):
        x = 2 + i%cols * 128
        y = 14 + (2*(i//cols)+1)*38//(2*rows) - 4
        if len(gpus) == 1:
            y = 19
        if cols == 1:
            ui.label(c, x, y, 44, f"GPU{i}", f)
            ui.meter(c, 47, y, 77, 8, gpu.util/100)
            ui.label(c, 126, y, 36, _percent(gpu.util/100), f, "right")
            ui.label(c, 164, y, 90, _memory(gpu.vram_used, gpu.vram_total), f, "right")
        else:
            ui.label(c, x, y, 37, gpu.name, f)
            ui.meter(c, x+39, y+1, 44, 6, gpu.util/100)
            ui.label(c, x+88, y, 36, _percent(gpu.util/100), f, "right")
    c.fill_rect(2, 52, 252, 1)
    c.text(2, 55, "VRAM", f)
    frac = used/total if total else None
    if frac is not None:
        ui.meter(c, 47, 56, 77, 6, frac)
    ui.label(c, 126, 55, 36, _percent(frac), f, "right")
    detail = f"PAGE {page+1}/{pages}" if pages > 1 else _memory(used, total)
    ui.label(c, 164, 55, 90, detail, f, "right")
