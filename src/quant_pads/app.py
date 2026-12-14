"""quant_pads — Maschine MK2 as a Hyprland/Omarchy workspace controller.

Group buttons A-H select a monitor (spatial order, top-left to bottom-right).
The 16 pads then show that monitor's workspaces, slots 1-10:

    [ 1][ 2][ 3][ 4]
    [ 5][ 6][ 7][ 8]
    [ 9][10][ .][ .]
    [ .][ .][ .][ .]

Pad colors (solid, highest priority wins):
    red    — a working AI agent lives there (devin/opencode/... busy)
    blue   — an idle agent lives there
    yellow — a browser window
    green  — a terminal
    purple — any other window
    gray   — empty

A group button's LED takes its monitor's highest-priority workspace color.
Jog wheel cycles workspaces on the focused monitor. Left LCD shows system
stats; right LCD shows an animated robot when the active workspace hosts
an agent.
"""

from __future__ import annotations

import argparse
import glob
import math
import os
import signal
import sqlite3
import subprocess
import sys
import threading
import time
import tomllib

from . import hypr, lcd, maschine, stats, usage

DEFAULTS = {
    "poll_interval": 0.5,       # hyprland + cpu poll, seconds
    "tick": 0.1,                # main loop tick (led/anim refresh)
    "agent_busy_cpu": 8.0,      # cpu% above which an agent counts as typing
    "agent_io_bps": 800.0,      # rchar+wchar B/s of agent procs = thinking
    "agent_io_typing": 4000.0,  # io rate above which it counts as typing
    "agent_think_secs": 6.0,    # log activity this recent = thinking
    "agent_log_dirs": {         # comm -> glob; {pid} expands to tree pids
        "opencode": "~/.local/share/opencode/log/opencode.log",
        "claude": "~/.claude/projects/*/*.jsonl",
        "aider": "~/.aider.chat.history.md",
        "codex": "~/.codex/log/codex-tui.log",
    },
    "agent_comms": [
        "devin", "opencode", "claude", "aider", "codex", "gemini",
        "ollama", "cursor-agent", "amp", "goose",
    ],
    "agent_classes": ["devin", "opencode"],
    "browser_classes": [
        "chrome", "google-chrome", "chromium", "firefox", "brave",
        "vivaldi", "opera", "microsoft-edge", "zen", "qutebrowser",
        "helium", "epiphany",
    ],
    "terminal_classes": [
        "foot", "alacritty", "kitty", "ghostty", "wezterm", "xterm",
        "st", "urxvt", "rio", "contour", "konsole", "gnome-terminal",
        "kgx", "tilix", "terminator", "cosmic-term", "yakuake",
    ],
}

CONFIG_PATH = os.path.expanduser("~/.config/quant_pads/config.toml")
DEVIN_DIR = os.path.expanduser("~/.local/share/devin/cli")

# priority order: index = rank, first = highest
PRIORITY = ["agent_busy", "agent_idle", "browser", "term", "other", "empty"]
COLORS = {
    "agent_busy": (127, 0, 0),
    "agent_idle": (0, 30, 127),
    "browser":    (110, 75, 0),
    "term":       (0, 85, 0),
    "other":      (65, 0, 90),
    "empty":      (10, 10, 12),
}


def load_config() -> dict:
    cfg = dict(DEFAULTS)
    try:
        with open(CONFIG_PATH, "rb") as fh:
            cfg.update(tomllib.load(fh))
    except OSError:
        pass
    for k in ("agent_comms", "agent_classes", "browser_classes",
              "terminal_classes"):
        cfg[k] = set(cfg[k])
    return cfg


def dim(rgb, f):
    return tuple(int(v * f) for v in rgb)


def boost(rgb):
    return tuple(min(127, int(v * 1.7) + 12) for v in rgb)


def fmt_rate(bps: float) -> str:
    for unit in ("B", "KB", "MB", "GB"):
        if bps < 1024 or unit == "GB":
            return f"{bps:.0f}{unit}" if bps >= 10 else f"{bps:.1f}{unit}"
        bps /= 1024
    return f"{bps:.0f}GB"


class App:
    def __init__(self, dev: maschine.MaschineMK2, cfg: dict,
                 use_screens: bool = True):
        self.dev = dev
        self.cfg = cfg
        self.use_screens = use_screens
        self.stop = threading.Event()
        self.meter = usage.CpuMeter()
        self.sys = stats.SystemStats()
        self.sys_sample = stats.Sample()
        self.font = lcd.load_font()
        self.font_s = lcd.load_font(max_height=9)
        self.state = hypr.State()
        self.ws_cpu: dict[int, float] = {}
        self.ws_io: dict[int, float] = {}
        self.ws_agents: dict[int, set[str]] = {}
        self.ws_state: dict[int, str] = {}
        self._last_logged_state: dict[int, str] = {}
        self._io_ema: dict[int, float] = {}
        self._io_hi: dict[int, int] = {}
        self._last_io_log = 0.0
        self._screen_hash = [None, None]
        self.sleeping = False

        dev.on_pad = self._on_pad
        dev.on_button = self._on_button
        dev.on_encoder = self._on_encoder

    # -- helpers --------------------------------------------------------------

    def focused_monitor(self) -> hypr.Monitor | None:
        for m in self.state.monitors:
            if m.focused:
                return m
        return self.state.monitors[0] if self.state.monitors else None

    def ws_class(self, ws_id: int) -> str:
        """Highest-priority class of a workspace."""
        agents = self.ws_agents.get(ws_id, set())
        if agents:
            if self.ws_state.get(ws_id) in ("typing", "thinking"):
                return "agent_busy"
            return "agent_idle"
        klasses = self.state.ws_klasses.get(ws_id, set())
        if klasses & self.cfg["browser_classes"]:
            return "browser"
        if klasses & self.cfg["terminal_classes"]:
            return "term"
        if self.state.ws_windows.get(ws_id, 0) > 0:
            return "other"
        return "empty"

    # -- maschine events (reader thread) ---------------------------------------

    def _on_pad(self, idx: int, down: bool, pressure: float) -> None:
        if not down or idx > 9:
            return
        mon = self.focused_monitor()
        if mon is None:
            return
        slot = idx + 1
        try:
            print(f"pad {maschine.PAD_LABELS[idx]}: focus ws {slot} "
                  f"on {mon.name}", file=sys.stderr, flush=True)
            hypr.focus_workspace(slot, mon.name)
        except Exception as e:
            print(f"pad action failed: {e}", file=sys.stderr, flush=True)

    def _on_button(self, name: str, down: bool) -> None:
        if not down or not name.startswith("group_"):
            return
        gi = ord(name[-1].lower()) - ord("a")
        mons = self.state.monitors
        if 0 <= gi < len(mons):
            try:
                print(f"group {name[-1].upper()}: focus {mons[gi].name}",
                      file=sys.stderr, flush=True)
                hypr.focus_monitor(mons[gi].name)
            except Exception as e:
                print(f"group action failed: {e}", file=sys.stderr, flush=True)

    def _on_encoder(self, idx: int, delta: int) -> None:
        if idx == 0:
            try:
                hypr.cycle_workspace(1 if delta > 0 else -1)
            except Exception:
                pass

    # -- state poll ------------------------------------------------------------

    def poll(self) -> None:
        self.state = hypr.poll()
        all_pids = {p for pids in self.state.ws_pids.values() for p in pids}
        cpu = self.meter.tick(all_pids, io_comms=self.cfg["agent_comms"])
        now = time.time()
        self.ws_cpu = {}
        self.ws_io = {}
        self.ws_agents = {}
        self.ws_state = {}
        for ws_id, pids in self.state.ws_pids.items():
            self.ws_cpu[ws_id] = sum(cpu.get(p, 0.0) for p in pids)
            self.ws_io[ws_id] = sum(self.meter.io_rate.get(p, 0.0)
                                    for p in pids)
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
                tree_pids = set()
                for p in pids:
                    tree_pids |= self.meter.tree_pids.get(p, set())
                io = self.ws_io[ws_id]
                ema = self._io_ema[ws_id] = \
                    0.7 * self._io_ema.get(ws_id, 0.0) + 0.3 * io
                # sync bursts spike io for a single poll — require the
                # spike to persist before calling it typing
                hi = io > self.cfg["agent_io_typing"]
                self._io_hi[ws_id] = self._io_hi.get(ws_id, 0) + 1 if hi else 0
                if (self.ws_cpu[ws_id] > self.cfg["agent_busy_cpu"]
                        or self._io_hi[ws_id] >= 2
                        or ("devin" in agents
                            and self._devin_running_tool(tree_pids))):
                    self.ws_state[ws_id] = "typing"
                elif ema > self.cfg["agent_io_bps"] or any(
                        self._agent_fresh(a, tree_pids, now) for a in agents):
                    self.ws_state[ws_id] = "thinking"
                st = self.ws_state.get(ws_id, "idle")
                if st != self._last_logged_state.get(ws_id):
                    self._last_logged_state[ws_id] = st
                    print(f"ws {ws_id} {','.join(sorted(agents))}: {st} "
                          f"(cpu={self.ws_cpu[ws_id]:.0f}% "
                          f"io={io:.0f}B/s)", file=sys.stderr, flush=True)
        if now - self._last_io_log > 20 and self.ws_agents:
            self._last_io_log = now
            for ws_id, agents in self.ws_agents.items():
                print(f"sample ws {ws_id}: io={self.ws_io[ws_id]:.0f}B/s "
                      f"ema={self._io_ema.get(ws_id, 0):.0f} "
                      f"cpu={self.ws_cpu[ws_id]:.0f}%",
                      file=sys.stderr, flush=True)
        self.sys_sample = self.sys.sample()

    def _agent_fresh(self, comm: str, pids: set[int], now: float) -> bool:
        """Was this agent's log/state file touched within think_secs?"""
        pat = self.cfg["agent_log_dirs"].get(comm)
        if not pat:
            return False
        pat = os.path.expanduser(pat)
        pats = ([pat.replace("{pid}", str(p)) for p in pids]
                if "{pid}" in pat else [pat])
        for p in pats:
            for f in glob.glob(p):
                try:
                    if now - os.path.getmtime(f) < self.cfg["agent_think_secs"]:
                        return True
                except OSError:
                    continue
        return False

    def _devin_running_tool(self, pids: set[int]) -> bool:
        """Any devin session in this tree has a tool call in flight
        (tool_call_state row with no completion update)."""
        sessions = []
        for f in glob.glob(DEVIN_DIR + "/session_locks/*.lock"):
            try:
                with open(f) as fh:
                    if int(fh.read().strip()) in pids:
                        sessions.append(os.path.basename(f)[:-5])
            except (OSError, ValueError):
                continue
        if not sessions:
            return False
        try:
            db = sqlite3.connect(
                f"file:{DEVIN_DIR}/sessions.db?mode=ro", uri=True)
            try:
                for s in sessions:
                    if db.execute(
                            "SELECT 1 FROM tool_call_state t"
                            " JOIN live_row_times l ON l.session_id=t.session_id"
                            "  AND l.row_key='tool:' || t.tool_call_id"
                            " WHERE t.session_id=?"
                            " AND t.tool_call_update_json IS NULL"
                            " AND julianday(l.started_at)"
                            "     > julianday('now','-900 seconds')"
                            " LIMIT 1", (s,)).fetchone():
                        return True
            finally:
                db.close()
        except sqlite3.Error:
            pass
        return False

    # -- pads & groups ---------------------------------------------------------

    def update_pads(self) -> None:
        mon = self.focused_monitor()
        for idx in range(16):
            if mon is None or idx > 9:
                self.dev.set_pad_rgb(idx, 0, 0, 0)
                continue
            ws_id = mon.block * 10 + idx + 1
            cls = self.ws_class(ws_id)
            rgb = COLORS[cls]
            rgb = boost(rgb) if mon.active_ws == ws_id else dim(rgb, 0.55)
            self.dev.set_pad_rgb(idx, *rgb)

    def update_groups(self) -> None:
        for gi, mon in enumerate(self.state.monitors[:8]):
            best = "empty"
            for slot in range(1, 11):
                ws_id = mon.block * 10 + slot
                cls = self.ws_class(ws_id)
                if PRIORITY.index(cls) < PRIORITY.index(best):
                    best = cls
            rgb = COLORS[best]
            rgb = boost(rgb) if mon.focused else dim(rgb, 0.4)
            self.dev.set_group_rgb(gi, *rgb)
        for gi in range(len(self.state.monitors), 8):
            self.dev.set_group_rgb(gi, 0, 0, 0)

    # -- left screen: system stats ---------------------------------------------

    def draw_stats(self, c: lcd.Canvas) -> None:
        s = self.sys_sample
        rows: list[tuple[str, float, str]] = [
            ("CPU", s.cpu / 100, f"{s.cpu:.0f}%"),
            ("RAM", s.ram_used / s.ram_total if s.ram_total else 0,
             f"{s.ram_used:.0f}/{s.ram_total:.0f}GB"),
        ]
        for g in s.gpus[:2]:
            rows.append((g.name, g.util / 100, f"{g.util:.0f}%"))
        vram_used = sum(g.vram_used for g in s.gpus)
        vram_total = sum(g.vram_total for g in s.gpus)
        if vram_total:
            rows.append(("VRM", vram_used / vram_total,
                         f"{vram_used / 1024:.0f}/{vram_total / 1024:.0f}GB"))
        if not s.gpus:
            rows.append(("GPU", 0.0, "--"))
        rows += [
            ("NET", s.net_rate / s.net_max, fmt_rate(s.net_rate)),
            ("DSK", s.disk_rate / s.disk_max, fmt_rate(s.disk_rate)),
        ]

        n = len(rows)
        rh = max(8, (lcd.HEIGHT - 2) // n)
        bar_h = min(self.font_s.height, rh - 1)
        for i, (label, frac, val) in enumerate(rows):
            y = 1 + i * rh
            c.text(2, y, label, self.font_s)
            c.frame_rect(36, y, 140, bar_h)
            c.hbar(37, y + 1, 138, bar_h - 2, frac)
            w = len(val) * (self.font_s.width + 1)
            c.text(lcd.WIDTH - w - 8, y, val, self.font_s)

    # -- right screen: robot / workspace info -----------------------------------

    def draw_robot(self, c: lcd.Canvas, mode: str, t: float) -> None:
        """1bpp robot head on the left ~90px. mode: idle|thinking|typing."""
        x0, y0 = 6, 4
        cx = x0 + 37
        typing = mode == "typing"
        thinking = mode == "thinking"

        def fill(x, y, w, hh, on=True):
            for yy in range(y, y + hh):
                for xx in range(x, x + w):
                    c.set(xx, yy, on)

        # antenna: stalk + ball (fast blink typing, slow pulse thinking)
        fill(cx - 1, y0 + 2, 2, 8)
        rate = 4 if typing else 2
        ball_on = mode == "idle" or int(t * rate) % 2 == 0
        fill(cx - 2, y0, 4, 4, ball_on)

        # ears
        fill(x0 + 2, y0 + 20, 6, 16)
        fill(x0 + 66, y0 + 20, 6, 16)
        # head: filled rounded rect
        fill(x0 + 8, y0 + 8, 58, 44)
        for dx, dy in ((0, 0), (57, 0), (0, 43), (57, 43)):
            fill(x0 + 8 + dx, y0 + 8 + dy, 2, 2, False)
        # neck + shoulders
        fill(x0 + 30, y0 + 52, 14, 4)
        fill(x0 + 18, y0 + 56, 38, 4)

        # thinking: scrolling brainwave across the forehead
        if thinking:
            for xx in range(x0 + 16, x0 + 58):
                yy = y0 + 15 + int(2.5 * math.sin(xx * 0.55 + t * 7))
                c.set(xx, yy, False)
                c.set(xx, yy + 1, False)

        # eyes: black holes + white pupils. thinking = pupils up at the
        # brainwave; typing = straight ahead; idle = wanders left/right.
        # all modes blink occasionally.
        blink = (t % (3.0 if mode != "typing" else 2.2)) < 0.16
        for ex in (x0 + 20, x0 + 44):
            if blink:
                fill(ex, y0 + 26, 12, 2, False)
                continue
            fill(ex, y0 + 21, 12, 12, False)
            if thinking:
                fill(ex + 3, y0 + 21, 6, 3)          # pupils up
            elif typing:
                fill(ex + 3, y0 + 24, 6, 5)          # straight ahead
            else:
                px = (0, 3, 6, 3)[int(t / 3) % 4]    # L, C, R, C wander
                fill(ex + 1 + px, y0 + 24, 5, 5)

        # mouth: typing = equalizer bars, else flat line
        if typing:
            for i in range(5):
                bh = 3 + int(6 * abs(math.sin(t * 5 + i * 1.3)))
                fill(x0 + 20 + i * 8, y0 + 44 - bh, 5, bh, False)
        else:
            fill(x0 + 22, y0 + 42, 30, 2, False)

    def draw_right(self, c: lcd.Canvas, t: float) -> None:
        mon = self.focused_monitor()
        if mon is None:
            return
        ws = mon.active_ws
        agents = sorted(self.ws_agents.get(ws, set()))
        slot = ws - mon.block * 10
        if agents:
            mode = self.ws_state.get(ws, "idle")
            self.draw_robot(c, mode, t)
            x = 98
            c.text(x, 4, " ".join(agents).upper()[:20], self.font_s)
            c.text(x, 24, {"typing": "TYPING", "thinking": "THINKING"}
                  .get(mode, "IDLE"), self.font)
            if mode != "idle":
                dots = int(t * 3) % 4
                c.text(x, 44, "." * dots, self.font)
        else:
            c.text(4, 4, f"{mon.group}:{mon.name}", self.font)
            c.text(4, 24, f"WS {slot}  {self.state.ws_windows.get(ws, 0)}w",
                   self.font)
            title = next(
                (cl.title for cl in self.state.clients if cl.workspace_id == ws),
                "",
            )
            c.text(4, 46, title[:30], self.font_s)

    # -- screens ----------------------------------------------------------------

    def update_screens(self, force: bool = False) -> None:
        if not self.use_screens:
            return
        t = time.time()
        left = lcd.Canvas()
        right = lcd.Canvas()
        self.draw_stats(left)
        self.draw_right(right, t)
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

    # -- run --------------------------------------------------------------------

    def splash(self) -> None:
        palette = [COLORS[k] for k in PRIORITY]
        for i in range(16):
            self.dev.set_pad_rgb(i, *palette[i % len(palette)])
            self.dev.flush_leds()
            time.sleep(0.03)

    def _sleep_watch(self) -> None:
        """Black out on suspend, repaint on resume (logind PrepareForSleep)."""
        cmd = ["busctl", "wait", "org.freedesktop.login1",
               "/org/freedesktop/login1",
               "org.freedesktop.login1.Manager", "PrepareForSleep"]
        while not self.stop.is_set():
            try:
                p = subprocess.Popen(cmd, stdout=subprocess.PIPE,
                                     stderr=subprocess.DEVNULL, text=True)
            except OSError:
                return
            while p.poll() is None and not self.stop.is_set():
                time.sleep(0.2)
            if self.stop.is_set():
                p.kill()
                return
            sig = p.stdout.read() if p.stdout else ""
            if "true" in sig:
                self.sleeping = True
                self.dev.blackout()
                if self.use_screens:
                    blank = bytes(2048)
                    self.dev.send_display(0, blank)
                    self.dev.send_display(1, blank)
            elif "false" in sig:
                self.dev.mark_leds_dirty()
                self._screen_hash = [None, None]
                self.sleeping = False
            else:
                time.sleep(1.0)

    def run(self) -> None:
        reader = threading.Thread(
            target=maschine.reader_loop, args=(self.dev, self.stop), daemon=True
        )
        reader.start()
        threading.Thread(target=self._sleep_watch, daemon=True).start()
        self.splash()
        last_poll = 0.0

        while not self.stop.is_set():
            if self.dev.dead:
                print("device lost — waiting for reconnect", flush=True)
                while not self.stop.is_set() and not self.dev.reopen():
                    time.sleep(2.0)
                if self.stop.is_set():
                    break
                print(f"reconnected on {self.dev.path}", flush=True)
                self._screen_hash = [None, None]

            now = time.time()
            if now - last_poll >= self.cfg["poll_interval"]:
                last_poll = now
                try:
                    self.poll()
                except Exception as e:
                    print(f"poll failed: {e}", file=sys.stderr, flush=True)

            if self.sleeping:
                time.sleep(self.cfg["tick"])
                continue
            self.update_pads()
            self.update_groups()
            self.update_screens()
            self.dev.flush_leds()
            time.sleep(self.cfg["tick"])

    def shutdown(self) -> None:
        self.stop.set()
        self.dev.blackout()
        if self.use_screens:
            blank = bytes(2048)
            self.dev.send_display(0, blank)
            self.dev.send_display(1, blank)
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
