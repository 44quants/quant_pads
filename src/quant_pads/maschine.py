# Copyright (C) 2026 Krzysztof Suchcicki
# SPDX-License-Identifier: AGPL-3.0-or-later

"""Maschine MK2 (17cc:1140) hidraw protocol.

Reverse-engineered report layout, from shaduzlabs/cabl (input/output
reports) and elmokki/maschine-synth-editor's docs/PROTOCOL.md (display
feature reports), verified against the device's own HID report
descriptor — see THIRD_PARTY_NOTICES.md:

  in  0x01 : 7 bytes button bitmask, 1 byte jog encoder (4-bit), 8 x u16 encoders
  in  0x20 : 32 x u16 pad readings (pad index in high nibble, 12-bit pressure)
  out 0x80 : 16 pads x RGB          (48 bytes)
  out 0x81 : 8 groups x 2xRGB + 8 misc leds  (56 bytes)
  out 0x82 : 31 single-color button leds
  out 0xE0 / 0xE1 : display 0/1, 8 chunks of [hdr(9) + 256 bytes] = 2048 bytes
  feat 0xF8 / 0xF9 : display config, 11 bytes; [8]=contrast [9]=brightness
                     (HIDIOCGFEATURE/HIDIOCSFEATURE, not plain write)
"""

from __future__ import annotations

import fcntl
import glob
import math
import os
import select
import threading
import time
from collections.abc import Callable

NI_VID = 0x17CC
MK2_PID = 0x1140

# Two full LCDs and all LEDs are 19 consecutive reports. Give the
# controller time to service its continuous ~750 Hz pressure stream.
REPORT_INTERVAL = 0.001
INPUT_GAP = 0.050
SLOW_PACKET = 0.0005     # seconds between packets that make a unit slow
LED_REFRESH = 0.7        # one of the three LED reports is repeated this often

# One look for all units. Their own settings differ: contrast 25 and backlight
# 35 on one with firmware 32, a much brighter 55 and 65 on one with 34.
CONTRAST, BACKLIGHT = 25, 35
# The same number doesn't look the same on every unit, so each can have its own.
CONTRASTS, BACKLIGHTS = range(15, 66), range(10, 66)

LED_MAX = 0x7F          # HID report descriptor caps led values at 127
PAD_PRESS_THRESHOLD = 500   # 12-bit pressure; grazes/bounce stay below this

# Pad LEDs are ordered top row first: 13 14 15 16 / 9 10 11 12 / 5 6 7 8 / 1 2 3 4.
# Pad *input* reports use the same visual index (0 -> pad 13, ..., 15 -> pad 4).
PAD_LABELS = [13, 14, 15, 16, 9, 10, 11, 12, 5, 6, 7, 8, 1, 2, 3, 4]

BUTTON_NAMES = (
    [f"display{i}" for i in range(1, 9)]
    + [
        "control", "step", "browse", "sampling", "browse_left", "browse_right",
        "all", "auto_write", "volume", "swing", "tempo", "master_left",
        "master_right", "enter", "note_repeat", "main",
    ]
    + [f"group_{c}" for c in "ABCDEFGH"]
    + [
        "restart", "transport_left", "transport_right", "grid", "play", "rec",
        "erase", "shift", "scene", "pattern", "pad_mode", "navigate",
        "duplicate", "select", "solo", "mute",
    ]
)
BUTTON_BITS = {name: i for i, name in enumerate(BUTTON_NAMES)}

# Single-color button led indices in the 0x82 report (31 bytes).
BUTTON_LED_INDEX = {
    "control": 0, "step": 1, "browse": 2, "sampling": 3,
    "browse_left": 4, "browse_right": 5, "all": 6, "auto_write": 7,
    **{f"display{i}": 8 + i - 1 for i in range(1, 9)},
    "scene": 16, "pattern": 17, "pad_mode": 18, "navigate": 19,
    "duplicate": 20, "select": 21, "solo": 22, "mute": 23,
    "volume": 24, "swing": 25, "tempo": 26, "master_left": 27,
    "master_right": 28, "enter": 29, "note_repeat": 30,
}

# Single-color leds living in the 0x81 report payload (indices 48..55).
MISC_LED_INDEX = {
    "restart": 48, "transport_left": 49, "transport_right": 50, "grid": 51,
    "play": 52, "rec": 53, "erase": 54, "shift": 55,
}


def find_units(base: str = "/sys/class/hidraw") -> dict[str, str]:
    """serial number -> /dev/hidrawN of every connected MK2."""
    want = f"0003:0000{NI_VID:04X}:0000{MK2_PID:04X}"
    units = {}
    for name in sorted(os.listdir(base), key=lambda n: (len(n), n)):
        try:
            with open(f"{base}/{name}/device/uevent") as fh:
                info = dict(line.split("=", 1) for line in fh.read().splitlines()
                            if "=" in line)
        except OSError:
            continue
        if info.get("HID_ID") == want:
            # Without a serial number the port has to do.
            port = info.get("HID_PHYS", name).split("/")[0]
            units[info.get("HID_UNIQ") or port.replace(":", ".")] = f"/dev/{name}"
    return units


def output_interval(path: str, base: str = "/sys/class/hidraw") -> float:
    """Seconds between two 64-byte packets to the unit, from its firmware."""
    try:
        ends = glob.glob(f"{base}/{os.path.basename(path)}/device/../ep_0*/interval")
        with open(ends[0]) as fh:
            text = fh.read().strip()
        number = float(text.rstrip("mus"))
        return number / (1e6 if text.endswith("us") else 1e3)
    except (OSError, IndexError, ValueError):
        return 0.0


def find_hidraw(serial: str = "") -> str | None:
    """The node of one controller, or of the first one found."""
    units = find_units()        # the caller reports a permission error
    return units.get(serial) if serial else next(iter(units.values()), None)


class MaschineMK2:
    serial = ""
    # Firmware 34 takes a packet per millisecond at best, 32 eight. Both
    # screens in full need 126 ms there, so it only gets what changed.
    slow = False
    last_in: float | None = None  # monotonic, only while streaming
    input_gaps = 0
    _next_write = 0.0
    _refresh_at = 0.0             # when the next LED report is repeated
    _refreshed = 0                # which one it was last
    _reader_stop: threading.Event | None = None
    brightness = 1.0              # dims LEDs and LCDs (encoder 8)
    contrast = CONTRAST           # of the LCDs
    backlight = BACKLIGHT         # of the LCDs at full brightness
    _lit: tuple[int, int] | None = None   # contrast and backlight sent last
    # Asked between LCD strips. True after repainting pads that can't wait.
    urgent_pads: Callable[[], bool] = staticmethod(lambda: False)

    def __init__(self, path: str, serial: str = ""):
        self.path = path
        self.serial = serial          # finds the same unit again on another port
        self.fd = os.open(path, os.O_RDWR | os.O_NONBLOCK)
        self.dead = False
        self._wlock = threading.Lock()
        self._rlock = threading.Lock()

        self._pad_leds = bytearray(48)   # 16 x RGB, PAD_LABELS order
        self._group_leds = bytearray(56)  # 8 groups x 6 + 8 misc
        self._button_leds = bytearray(31)

        self._pad_leds_dirty = True
        self._group_leds_dirty = True
        self._button_leds_dirty = True

        self._prev_buttons = bytes(7)
        self._pad_pressed = [False] * 16
        self._pad_hot = [False] * 16       # nonzero-pressure tracking
        self._enc_values = [0] * 9
        self._enc_init = False
        self.slow = output_interval(path) >= SLOW_PACKET
        self._sent: list = [None] * 16   # LCD strips the unit should be showing
        self._healed = 0                 # the next one to repeat unchanged

        # callbacks (set by the app)
        self.on_pad: Callable[[int, bool, float], None] = lambda i, d, p: None
        # continuous pressure stream, normalized 0..1: fires while a
        # pad reports nonzero pressure, one final 0.0 when it falls —
        # jam mode's velocity capture / aftertouch feed. on_pad's
        # threshold semantics are unchanged.
        self.on_pad_pressure: Callable[[int, float], None] = lambda i, p: None
        self.on_button: Callable[[str, bool], None] = lambda n, d: None
        self.on_encoder: Callable[[int, int], None] = lambda i, d: None

    # -- lifecycle ----------------------------------------------------------

    @classmethod
    def open(cls, path: str | None = None) -> "MaschineMK2":
        path = path or find_hidraw()
        if path is None:
            raise FileNotFoundError("Maschine MK2 (17cc:1140) hidraw node not found")
        serials = {node: serial for serial, node in find_units().items()}
        return cls(path, serials.get(path, ""))

    def close(self) -> None:
        # A retry may run long after another thread reused the old number.
        with self._rlock, self._wlock:
            self.dead = True
            fd, self.fd = self.fd, -1
            if fd >= 0:
                try:
                    os.close(fd)
                except OSError:
                    pass

    def reopen(self) -> bool:
        """Re-scan for the device after an unplug. True if reconnected."""
        self.close()
        path = find_hidraw(self.serial)
        if path is None:
            return False
        try:
            fd = os.open(path, os.O_RDWR | os.O_NONBLOCK)
        except OSError:
            return False
        self.path = path
        self.fd = fd
        self.last_in = None
        # fresh device state: old button/encoder baselines would fire
        # phantom diffs and one giant encoder jump on the first report
        self._prev_buttons = bytes(7)
        self._pad_pressed = [False] * 16
        self._pad_hot = [False] * 16
        self._enc_init = False
        self.slow = output_interval(path) >= SLOW_PACKET
        self._sent = [None] * 16
        self._lit = None
        self.mark_leds_dirty()
        self.dead = False  # publish only after resetting the input baselines
        return True

    # -- input --------------------------------------------------------------

    def read_report(self, size: int = 1024) -> bytes | None:
        """Read one input report; None if nothing pending (nonblocking fd)."""
        try:
            return os.read(self.fd, size)
        except BlockingIOError:
            return None

    def dispatch(self, buf: bytes) -> None:
        if not buf:
            return
        now = time.monotonic()
        previous, self.last_in = self.last_in, now
        if previous is not None and now - previous >= INPUT_GAP:
            self.input_gaps += 1
            print(f"reader: input resumed after {now - previous:.3f}s", flush=True)
        if buf[0] == 0x01 and len(buf) >= 25:
            self._dispatch_buttons(buf)
        elif buf[0] == 0x20 and len(buf) >= 65:
            self._dispatch_pads(buf)

    def _dispatch_buttons(self, buf: bytes) -> None:
        cur = bytes(buf[1:8])
        release_main = False
        if cur != self._prev_buttons:
            bits = int.from_bytes(cur, "little")
            diff = bits ^ int.from_bytes(self._prev_buttons, "little")
            # A chord can arrive in one report. Callbacks must see its SHIFT.
            self._prev_buttons = cur
            for bit, name in enumerate(BUTTON_NAMES):
                if diff >> bit & 1:
                    down = bool(bits >> bit & 1)
                    if name == "main" and not down:
                        release_main = True
                    else:
                        self.on_button(name, down)

        # A final twist in the release report must cancel click-to-close.
        self._dispatch_encoders(buf)
        if release_main:
            self.on_button("main", False)

    def _dispatch_encoders(self, buf: bytes) -> None:
        # jog wheel: low nibble wraps at 16
        jog = buf[8] & 0x0F
        # encoders 1..8: u16 LE, wraps at 1024
        encs = [jog] + [
            buf[9 + 2 * i] | (buf[10 + 2 * i] << 8) for i in range(8)
        ]
        if not self._enc_init:
            self._enc_values = encs
            self._enc_init = True
            return
        wraps = (16, *(1024 for _ in range(8)))
        for i, (old, new) in enumerate(zip(self._enc_values, encs)):
            if new == old:
                continue
            delta = new - old
            half = wraps[i] // 2
            if delta > half:
                delta -= wraps[i]
            elif delta < -half:
                delta += wraps[i]
            elif delta == half or delta == -half:
                # exactly half a wrap — direction is unknowable
                delta = 0
            self._enc_values[i] = new
            if delta:
                self.on_encoder(i, max(-4, min(4, delta)))

    def _dispatch_pads(self, buf: bytes) -> None:
        pressure = [0] * 16
        for i in range(1, 64, 2):
            lo, hi = buf[i], buf[i + 1]
            pad = hi >> 4
            if pad < 16:
                val = ((hi & 0x0F) << 8) | lo
                if val > pressure[pad]:
                    pressure[pad] = val
        for pad in range(16):
            val = pressure[pad]
            if val or self._pad_hot[pad]:
                self.on_pad_pressure(pad, val / 4095.0)
            self._pad_hot[pad] = bool(val)
            if val > PAD_PRESS_THRESHOLD and not self._pad_pressed[pad]:
                self._pad_pressed[pad] = True
                self.on_pad(pad, True, val / 4095.0)
            elif val <= PAD_PRESS_THRESHOLD and self._pad_pressed[pad]:
                self._pad_pressed[pad] = False
                self.on_pad(pad, False, 0.0)

    def shift_held(self) -> bool:
        return bool(
            int.from_bytes(self._prev_buttons, "little") >> BUTTON_BITS["shift"] & 1
        )

    # -- leds ----------------------------------------------------------------

    def _clamp(self, v: float) -> int:
        return max(0, min(LED_MAX, int(v * self.brightness)))

    def set_pad_rgb(self, pad_idx: int, r: float, g: float, b: float) -> None:
        off = pad_idx * 3
        vals = (self._clamp(r), self._clamp(g), self._clamp(b))
        if tuple(self._pad_leds[off:off + 3]) != vals:
            self._pad_leds[off:off + 3] = bytes(vals)
            self._pad_leds_dirty = True

    def set_button_led(self, name: str, value: float) -> None:
        v = self._clamp(value)
        if name in BUTTON_LED_INDEX:
            i = BUTTON_LED_INDEX[name]
            if self._button_leds[i] != v:
                self._button_leds[i] = v
                self._button_leds_dirty = True
        elif name in MISC_LED_INDEX:
            i = MISC_LED_INDEX[name]
            if self._group_leds[i] != v:
                self._group_leds[i] = v
                self._group_leds_dirty = True

    def set_group_rgb(self, group_idx: int, r: float, g: float, b: float) -> None:
        """group_idx 0..7 -> group A..H (two RGB leds each)."""
        off = group_idx * 6
        vals = bytes((self._clamp(r), self._clamp(g), self._clamp(b))) * 2
        if self._group_leds[off:off + 6] != vals:
            self._group_leds[off:off + 6] = vals
            self._group_leds_dirty = True

    def _write(self, data: bytes) -> bool:
        # Called under _wlock. Never catch up with a burst after a delay.
        if self.dead:
            return False
        delay = self._next_write - time.monotonic()
        if delay > 0:
            time.sleep(delay)
        now = time.monotonic()
        last = self.last_in
        if (last is not None and now - last >= INPUT_GAP
                and not (self._reader_stop and self._reader_stop.is_set())):
            return False
        self._next_write = now + REPORT_INTERVAL
        try:
            return os.write(self.fd, data) == len(data)
        except OSError:
            self.dead = True
            return False

    def _flush_pads(self) -> bool:
        if self._pad_leds_dirty:
            self._pad_leds_dirty = False
            if not self._write(b"\x80" + bytes(self._pad_leds)):
                self._pad_leds_dirty = True
                return False
        return True

    def _refresh_leds(self) -> None:
        """Repeat one LED report now and then, also when nothing changed.

        A unit can show other LEDs than it was sent, without a write error or a
        gap. Pads that should stay dark would keep the wrong light for good."""
        now = time.monotonic()
        if now < self._refresh_at:
            return
        if self._refresh_at:            # the first flush sends everything anyway
            self._refreshed = (self._refreshed + 1) % 3
            what = ("_pad", "_group", "_button")[self._refreshed]
            setattr(self, f"{what}_leds_dirty", True)
        self._refresh_at = now + LED_REFRESH

    def flush_leds(self) -> None:
        if self.dead:
            return
        with self._wlock:
            self._refresh_leds()
            if not self._flush_pads():
                return
            if self._group_leds_dirty:
                self._group_leds_dirty = False
                if not self._write(b"\x81" + bytes(self._group_leds)):
                    self._group_leds_dirty = True
                    return
            if self._button_leds_dirty:
                self._button_leds_dirty = False
                if not self._write(b"\x82" + bytes(self._button_leds)):
                    self._button_leds_dirty = True
                    return

    def mark_leds_dirty(self) -> None:
        self._pad_leds_dirty = self._group_leds_dirty = self._button_leds_dirty = True

    def blackout(self) -> None:
        self._pad_leds[:] = b"\x00" * 48
        self._group_leds[:] = b"\x00" * 56
        self._button_leds[:] = b"\x00" * 31
        self.mark_leds_dirty()
        self.flush_leds()

    # -- displays ------------------------------------------------------------

    def _stale_strips(self, display: int, buf: bytes) -> list[int]:
        """What a slow unit has to get: the changed strips and one more.

        A strip can get lost without a trace. A full picture repairs that by
        itself, here every strip gets its turn."""
        shown = self._sent[display*8:display*8 + 8]
        self._healed = (self._healed + 1) % 8
        return [i for i in range(8)
                if i == self._healed or shown[i] != buf[i*256:(i + 1)*256]]

    def send_display(self, display: int, buf: bytes | bytearray,
                     full: bool = False) -> bool:
        """True only if hidraw accepted every LCD report that was needed."""
        if len(buf) != 2048:
            raise ValueError("framebuffer must be 2048 bytes (256x64 1bpp)")
        rid = 0xE0 | display
        with self._wlock:
            for chunk in (self._stale_strips(display, buf) if self.slow and not full
                          else range(8)):
                if self.urgent_pads() and not self._flush_pads():
                    return False
                hdr = bytes((rid, 0x00, 0x00, chunk * 8, 0x00, 0x20, 0x00, 0x08, 0x00))
                # HID reports are indivisible. A short write needs a fresh
                # frame on a later tick, never a headerless remainder.
                strip = bytes(buf[chunk * 256:(chunk + 1) * 256])
                self._sent[display*8 + chunk] = None
                if not self._write(hdr + strip):
                    return False
                self._sent[display*8 + chunk] = strip
        return True

    def set_display_backlight(self, on: bool) -> None:
        """Follow the brightness, or go dark. Cheap when nothing changed."""
        if self.dead:
            return
        # Rounded up: the first step from zero has to show something.
        b = math.ceil(self.backlight * self.brightness) if on else 0
        c = self.contrast if b else 0        # dimming it would wash the picture out
        if self._lit == (c, b):
            return
        self._lit = c, b                # a refused one isn't tried on every frame
        for rid in (0xF8, 0xF9):
            try:
                fcntl.ioctl(
                    self.fd, 0xC0004806 | (11 << 16),
                    bytes([rid, 0, 1, 0x40, 0, 1, 1, 0, c, b, 0]),
                )
            except OSError:
                return


def reader_loop(dev: MaschineMK2, stop: threading.Event) -> None:
    """Read reports, draining the queue each wakeup (the MK2 streams ~750/s)."""
    dev._reader_stop = stop
    warned = False
    while not stop.is_set():
        fd = dev.fd
        if dev.dead or fd < 0:
            stop.wait(0.05)
            continue
        try:
            r, _, _ = select.select([fd], [], [], 0.05)
        except OSError:
            with dev._rlock:
                if fd == dev.fd:
                    dev.dead = True
            continue
        if not r:
            last = dev.last_in
            if last is not None and not warned and time.monotonic() - last >= INPUT_GAP:
                print("reader: no input, pausing LCD and LED writes", flush=True)
                warned = True
            continue
        warned = False
        while not stop.is_set():
            # Never read from a closed descriptor after a write-side unplug.
            # Keep reads independent of paced LCD writes and slow callbacks.
            with dev._rlock:
                if dev.dead or fd != dev.fd:
                    break
                try:
                    buf = dev.read_report(2048)
                except OSError:
                    dev.dead = True
                    break
                if buf is None:
                    break
                if not buf:  # EOF otherwise spins forever on a readable fd
                    dev.dead = True
                    break
            try:
                dev.dispatch(buf)
            except Exception as e:
                # reports stream ~750/s — log each distinct failure once
                msg = str(e)
                if msg != getattr(reader_loop, "_last_err", None):
                    reader_loop._last_err = msg
                    print(f"dispatch error: {e}", flush=True)
