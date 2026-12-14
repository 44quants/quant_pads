"""quant_pads — Maschine MK2 as a Hyprland/Omarchy workspace controller.

Pad grid (visual order, top row first):

    row 0 -> monitor block 0   row 1 -> block 1   row 2 -> block 2   row 3 -> block 3

Column = workspace slot 1-4 inside the monitor's block; SHIFT+pad = slot 5-8.
Pad press focuses the workspace (o.workspaces.focus, same as SUPER+<n>).
SHIFT+pad moves the active window to that workspace.

Colors: green -> yellow -> red by CPU% of the window trees on that workspace.
Blue = an agent (devin/opencode/...) lives there; blinking while it burns CPU.
"""

from __future__ import annotations

import argparse
import os
import signal
import sys
import threading
import time
import tomllib

from . import hypr, lcd, maschine, usage

DEFAULTS = {
    "poll_interval": 0.5,       # hyprland + cpu poll, seconds
    "screen_interval": 1.0,     # display redraw throttle
    "blink_hz": 1.6,            # agent-busy blink
    "cpu_full_scale": 80.0,     # cpu% that maps to full red
    "agent_busy_cpu": 10.0,     # cpu% above which an agent pad blinks
    "agent_comms": [
        "devin", "opencode", "claude", "aider", "codex", "gemini",
        "ollama", "cursor-agent", "amp", "goose",
    ],
    "agent_classes": ["devin", "opencode"],
}

CONFIG_PATH = os.path.expanduser("~/.config/quant_pads/config.toml")


def load_config() -> dict:
    cfg = dict(DEFAULTS)
    try:
        with open(CONFIG_PATH, "rb") as fh:
            cfg.update(tomllib.load(fh))
    except OSError:
        pass
    cfg["agent_comms"] = set(cfg["agent_comms"])
    cfg["agent_classes"] = set(cfg["agent_classes"])
    return cfg

MONITOR_LED = (0, 30, 50)    # group-button color for an existing monitor row


def _rgb(r: float, g: float, b: float) -> tuple[float, float, float]:
    return (r, g, b)


def util_color(t: float) -> tuple[float, float, float]:
    """green -> yellow -> red, t in 0..1."""
    t = max(0.0, min(1.0, t))
    if t < 0.5:
        f = t * 2
        return _rgb(110 * f, 100, 0)
    f = (t - 0.5) * 2
    return _rgb(110, 100 * (1 - f) + 10 * f, 0)


class App:
    def __init__(self, dev: maschine.MaschineMK2, cfg: dict,
                 use_screens: bool = True):
        self.dev = dev
        self.cfg = cfg
        self.use_screens = use_screens
        self.stop = threading.Event()
        self.meter = usage.CpuMeter()
        self.font = lcd.load_font()
        self.state = hypr.State()
        self.ws_cpu: dict[int, float] = {}
        self.ws_agents: dict[int, set[str]] = {}
        self._last_screen = 0.0
        self._screen_hash = [None, None]
        self._busy_ws: set[int] = set()
        self._notify_until: dict[int, float] = {}

        dev.on_pad = self._on_pad
        dev.on_button = self._on_button
        dev.on_encoder = self._on_encoder

    # -- maschine events (reader thread) --------------------------------------

    def _monitors(self):
        return self.state.monitors

    def _pad_target(self, idx: int):
        row, col = divmod(idx, 4)
        mons = self._monitors()
        if row >= len(mons):
            return None, None
        slot = col + 1 + (4 if self.dev.shift_held() else 0)
        return mons[row], slot

    def _on_pad(self, idx: int, down: bool, pressure: float) -> None:
        if not down:
            return
        mon, slot = self._pad_target(idx)
        if mon is None or slot is None:
            return
        try:
            if self.dev.shift_held():
                ws_id = mon.block * 10 + slot
                print(f"pad {maschine.PAD_LABELS[idx]}: move window -> ws {ws_id} "
                      f"({mon.name})", file=sys.stderr, flush=True)
                hypr.move_window_to(ws_id)
            else:
                print(f"pad {maschine.PAD_LABELS[idx]}: focus ws {slot} "
                      f"on {mon.name}", file=sys.stderr, flush=True)
                hypr.focus_workspace(slot, mon.name)
        except Exception as e:
            print(f"pad action failed: {e}", file=sys.stderr, flush=True)

    def _on_button(self, name: str, down: bool) -> None:
        if name == "shift":
            self.dev.set_button_led("shift", maschine.LED_MAX if down else 0)
            self.dev.flush_leds()

    def _on_encoder(self, idx: int, delta: int) -> None:
        if idx == 0:  # jog wheel: cycle workspaces on the focused monitor
            try:
                hypr.cycle_workspace(1 if delta > 0 else -1)
            except Exception:
                pass

    # -- state poll ------------------------------------------------------------

    def poll(self) -> None:
        self.state = hypr.poll()
        all_pids = {p for pids in self.state.ws_pids.values() for p in pids}
        cpu = self.meter.tick(all_pids)
        self.ws_cpu = {}
        self.ws_agents = {}
        for ws_id, pids in self.state.ws_pids.items():
            self.ws_cpu[ws_id] = sum(cpu.get(p, 0.0) for p in pids)
            agents = set()
            for p in pids:
                agents |= (
                    self.meter.tree_comms.get(p, set()) & self.cfg["agent_comms"]
                )
            for c in self.state.clients:
                if c.workspace_id != ws_id:
                    continue
                if c.klass in self.cfg["agent_classes"]:
                    agents.add(c.klass)
                else:
                    hit = next(
                        (a for a in self.cfg["agent_comms"]
                         if a in c.title.lower()),
                        None,
                    )
                    if hit:
                        agents.add(hit)
            if agents:
                self.ws_agents[ws_id] = agents

    # -- pads ------------------------------------------------------------------

    def update_pads(self) -> None:
        phase_on = int(time.time() * self.cfg["blink_hz"] * 2) % 2 == 0
        for idx in range(16):
            row, col = divmod(idx, 4)
            mons = self._monitors()
            if row >= len(mons):
                self.dev.set_pad_rgb(idx, 0, 0, 0)
                continue
            mon = mons[row]
            # one pad covers slots col+1 and col+5 (shift level); the color
            # follows the louder of the two, press selects which to hit.
            ws_a = mon.block * 10 + col + 1
            ws_b = mon.block * 10 + col + 5
            self._paint_pad(idx, mon, ws_a, ws_b, phase_on)

    def _paint_pad(self, idx, mon, ws_a, ws_b, phase_on) -> None:
        st = self.state
        active_a = st and mon.active_ws == ws_a
        active_b = st and mon.active_ws == ws_b
        active = active_a or active_b
        a = max(self.ws_cpu.get(ws_a, 0.0), self.ws_cpu.get(ws_b, 0.0))
        agents = self.ws_agents.get(ws_a, set()) | self.ws_agents.get(ws_b, set())
        windows = st.ws_windows.get(ws_a, 0) + st.ws_windows.get(ws_b, 0)

        now = time.time()
        busy = a > self.cfg["agent_busy_cpu"]
        for ws_id in (ws_a, ws_b):
            ws_busy = self.ws_cpu.get(ws_id, 0.0) > self.cfg["agent_busy_cpu"]
            was = ws_id in self._busy_ws
            if ws_busy and not was:
                self._busy_ws.add(ws_id)
            elif not ws_busy and was:
                self._busy_ws.discard(ws_id)
                if ws_id in self.ws_agents.get(ws_id, set()):
                    # agent finished: flash a few seconds to catch the eye
                    self._notify_until[ws_id] = now + 3.0
        notify = any(
            self._notify_until.get(w, 0) > now for w in (ws_a, ws_b)
        )

        if notify:
            rgb = _rgb(0, 90, 110) if phase_on else _rgb(0, 0, 0)
        elif agents:
            if busy:
                rgb = _rgb(0, 50, 127) if phase_on else _rgb(0, 0, 25)
            else:
                rgb = _rgb(0, 25, 70)
        elif windows == 0:
            rgb = _rgb(0, 14, 0)
        else:
            rgb = util_color(a / self.cfg["cpu_full_scale"])

        if not active and not agents and windows > 0:
            rgb = _rgb(*[v * 0.55 for v in rgb])
        if active_a:
            rgb = _rgb(*[min(127, v * 1.5 + 12) for v in rgb])
        elif active_b:
            # shifted slot is active: bright + cyan tinge to mark "upper level"
            rgb = _rgb(*[min(127, v * 1.5 + 20) for v in rgb[:2]], 60)
        self.dev.set_pad_rgb(idx, *rgb)

    def update_groups(self) -> None:
        for g in range(8):
            if g < len(self._monitors()):
                self.dev.set_group_rgb(g, *MONITOR_LED)
            else:
                self.dev.set_group_rgb(g, 0, 0, 0)

    # -- screens ---------------------------------------------------------------

    def update_screens(self, force: bool = False) -> None:
        if not self.use_screens:
            return
        now = time.time()
        if not force and now - self._last_screen < self.cfg["screen_interval"]:
            return
        self._last_screen = now

        st = self.state
        left = lcd.Canvas()
        right = lcd.Canvas()

        mons = st.monitors[:4]
        agents = sorted({a for s in self.ws_agents.values() for a in s})

        # with <=3 monitors keep a header line; with 4, every row is a monitor
        header = len(mons) <= 3
        if header:
            left.text(2, 0, "QUANT PADS", self.font)
            if agents:
                right.text(2, 0, f"AG:{' '.join(agents)}"[:31], self.font)
            else:
                right.text(2, 0, "WORKSPACES", self.font)

        row_h = 16
        start = 16 if header else 0
        for i, mon in enumerate(mons):
            y = start + i * row_h
            mon_cpu = sum(
                v for ws, v in self.ws_cpu.items()
                if mon.block * 10 < ws <= mon.block * 10 + 10
            )
            slot = mon.active_ws - mon.block * 10 if mon.active_ws > 0 else 0
            left.text(2, y, f"M{i + 1} {mon.name[:8]:8} ws{slot}", self.font)
            left.hbar(120, y + 4, 120, 8, mon_cpu / self.cfg["cpu_full_scale"])
            left.frame_rect(120, y + 4, 120, 8)

            # right: 10 slot boxes, filled = has windows, framed = active
            right.text(2, y, f"M{i + 1}", self.font)
            for s in range(1, 11):
                ws = mon.block * 10 + s
                x = 30 + (s - 1) * 20
                if st.ws_windows.get(ws, 0):
                    for yy in range(y + 3, y + 13):
                        for xx in range(x, x + 16):
                            right.set(xx, yy)
                if mon.active_ws == ws:
                    right.frame_rect(x - 2, y + 1, 20, 14)
                elif st.ws_windows.get(ws, 0) == 0:
                    right.frame_rect(x, y + 4, 16, 8)

        for disp, canv in ((0, left), (1, right)):
            h = hash(bytes(canv.buf))
            if h != self._screen_hash[disp]:
                try:
                    self.dev.send_display(disp, canv.buf)
                except OSError as e:
                    print(f"display {disp} write failed: {e}", file=sys.stderr)
                    self.use_screens = False
                    break
                self._screen_hash[disp] = h

    # -- run -------------------------------------------------------------------

    def splash(self) -> None:
        for i in range(16):
            r, g, b = util_color(i / 15)
            self.dev.set_pad_rgb(i, r, g, b)
            self.dev.flush_leds()
            time.sleep(0.02)

    def run(self) -> None:
        reader = threading.Thread(
            target=maschine.reader_loop, args=(self.dev, self.stop), daemon=True
        )
        reader.start()
        self.splash()
        self.update_screens(force=True)

        while not self.stop.is_set():
            if self.dev.dead:
                print("device lost — waiting for reconnect", flush=True)
                while not self.stop.is_set() and not self.dev.reopen():
                    time.sleep(2.0)
                if self.stop.is_set():
                    break
                print(f"reconnected on {self.dev.path}", flush=True)
                self._screen_hash = [None, None]
                self.update_screens(force=True)
            try:
                self.poll()
            except Exception as e:
                print(f"poll failed: {e}", file=sys.stderr, flush=True)
            self.update_pads()
            self.update_groups()
            self.update_screens()
            self.dev.flush_leds()
            time.sleep(self.cfg["poll_interval"])

    def shutdown(self) -> None:
        self.stop.set()
        self.dev.blackout()
        self.dev.close()


def main() -> None:
    ap = argparse.ArgumentParser(prog="quant-pads", description=__doc__)
    ap.add_argument("--no-screens", action="store_true",
                    help="don't touch the LCD displays")
    ap.add_argument("--selftest", action="store_true",
                    help="cycle all LEDs, print incoming events, then exit on Ctrl-C")
    ap.add_argument("--device", help="hidraw path (default: autodetect)")
    args = ap.parse_args()

    try:
        dev = maschine.MaschineMK2.open(args.device)
    except FileNotFoundError as e:
        print(e, file=sys.stderr)
        sys.exit(1)
    except PermissionError:
        print(
            f"cannot open {args.device or maschine.find_hidraw()}: permission denied",
            file=sys.stderr,
        )
        sys.exit(1)

    print(f"Maschine MK2 on {dev.path}", flush=True)

    if args.selftest:
        selftest(dev)
        return

    app = App(dev, load_config(), use_screens=not args.no_screens)

    def _sig(*_):
        app.shutdown()
        os._exit(0)

    signal.signal(signal.SIGINT, _sig)
    signal.signal(signal.SIGTERM, _sig)
    try:
        app.run()
    finally:
        app.shutdown()


def selftest(dev: maschine.MaschineMK2) -> None:
    print("selftest: cycling pad colors — press pads/buttons to see events")
    stop = threading.Event()
    dev.on_pad = lambda i, d, p: print(f"pad {maschine.PAD_LABELS[i]:2} "
                                       f"{'down' if d else 'up  '} p={p:.2f}")
    dev.on_button = lambda n, d: print(f"button {n} {'down' if d else 'up'}")
    dev.on_encoder = lambda i, d: print(f"encoder {i} delta {d}")
    t = threading.Thread(target=maschine.reader_loop, args=(dev, stop), daemon=True)
    t.start()
    for i in range(16):
        dev.set_pad_rgb(i, 0, 0, 90)
    for g in range(8):
        dev.set_group_rgb(g, 40, 0, 40)
    for name in maschine.BUTTON_LED_INDEX:
        dev.set_button_led(name, 30)
    for name in maschine.MISC_LED_INDEX:
        dev.set_button_led(name, 30)
    dev.flush_leds()
    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        pass
    finally:
        stop.set()
        dev.blackout()
        dev.close()


if __name__ == "__main__":
    main()
