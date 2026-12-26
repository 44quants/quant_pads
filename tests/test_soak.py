# SPDX-License-Identifier: GPL-3.0-or-later
"""The whole application on a fake USB device, under random input.

A socket pair stands in for hidraw, so the reader, the main loop, the mode
worker, the lanes, the mixer and the LCD protocol all run for real. Every
program the app would start is faked. Longer runs and other sequences:

    QP_SOAK=60 QP_SEED=7 python -m unittest test_soak
"""

import contextlib
import io
import json
import os
import random
import socket
import subprocess
import tempfile
import threading
import time
import unittest
from unittest import mock

from quant_pads import app, audio, eq, hypr, jam, maschine, mpris

SECS = float(os.environ.get("QP_SOAK", 8))
SEED = int(os.environ.get("QP_SEED", 1))
POPEN = subprocess.Popen
LENGTHS = {0x80: 49, 0x81: 57, 0x82: 32, 0xE0: 265, 0xE1: 265}


class Desktop:
    """Hyprland and every command line tool, sometimes failing."""

    def __init__(self, rng):
        self.rng = rng
        self.shutdowns = 0
        self.ran = set()
        self.windows = 3
        self.flaky = True

    def request(self, message):
        if self.flaky and self.rng.random() < 0.03:
            return self.rng.choice(("", None, "{broken", "[]", "null"))
        if message.startswith("/repl"):
            return "sent"
        pid = os.getpid()
        clients = [{"address": f"0x{i}", "pid": pid, "title": t, "class": k,
                    "workspace": {"id": w}, "at": [i, 0]}
                   for i, (t, k, w) in enumerate((
                       ("vim żółć 🎵", "foot", 1), ("x - YouTube", "google-chrome", 2),
                       ("Claude", "chrome-claude.ai__-Default", 3)))][:self.windows]
        replies = {
            "monitors": [{"name": n, "x": x, "y": 0, "focused": not x,
                          "activeWorkspace": {"id": 1 + x//100}}
                         for n, x in (("DP-1", 0), ("DP-2", 1000))],
            "workspaces": [{"id": 1, "windows": 1, "monitor": "DP-1"}],
            "clients": clients,
            "activewindow": clients[1] if len(clients) > 1 else {},
        }
        names = message.removeprefix("[[BATCH]]").split(";")
        return "\n\n\n".join(json.dumps(replies[n.removeprefix("j/")]) for n in names)

    def run(self, cmd, **kw):
        self.ran.add(os.path.basename(cmd[0]))
        if cmd[:3] == ["omarchy", "system", "shutdown"]:
            self.shutdowns += 1
        if self.flaky and self.rng.random() < 0.05:
            raise self.rng.choice((FileNotFoundError(cmd[0]),
                                   subprocess.TimeoutExpired(cmd, 1)))
        out = {"voxtype": "recording\n", "ollama": "NAME ID\nllama3 1\n"}.get(cmd[0], "")
        return subprocess.CompletedProcess(cmd, 0, out, "")

    def popen(self, cmd, **kw):
        self.ran.add(cmd[0])
        if cmd[0] == "pw-cat":             # a sink that really drains the pipe
            return POPEN(["cat"], **kw)
        if cmd[0] == "parec":              # a source with real samples
            return POPEN(["cat", "/dev/zero"], **kw)
        raise FileNotFoundError(cmd[0])


class Unit:
    """The other end of the cable: streams reports, checks what comes back."""

    def __init__(self):
        self.host, self.wire = socket.socketpair(socket.AF_UNIX, socket.SOCK_SEQPACKET)
        self.host.setblocking(False)
        self.buttons = 0
        self.knobs = [0]*9
        self.pads = [0]*16
        self.lcd = [bytearray(2048), bytearray(2048)]
        self.uploads = 0
        self.painted = set()               # every (screen, part) since plugging in
        self.bad = []
        self.open = True
        self.lock = threading.Lock()
        threading.Thread(target=self._stream, daemon=True).start()
        threading.Thread(target=self._drain, daemon=True).start()

    def _send(self, data):
        with contextlib.suppress(OSError), self.lock:
            self.wire.send(data)

    def _stream(self):
        while self.open:
            self._send(b"\x20" + b"".join(
                bytes((v & 255, i % 16 << 4 | v >> 8)) for i, v in enumerate(self.pads*2)))
            time.sleep(0.002)

    def controls(self):
        self._send(b"\x01" + self.buttons.to_bytes(7, "little") + bytes((self.knobs[0] % 16,))
                   + b"".join((k % 1024).to_bytes(2, "little") for k in self.knobs[1:]))

    def press(self, *names):
        for down in (True, False):
            for name in names:
                bit = 1 << maschine.BUTTON_BITS[name]
                self.buttons = self.buttons | bit if down else self.buttons & ~bit
            self.controls()
            time.sleep(0.004)

    def _drain(self):
        while self.open:
            try:
                data = self.wire.recv(4096)
            except OSError:
                return
            if not data:
                return
            if len(data) != LENGTHS.get(data[0]):
                self.bad.append((data[0], len(data)))
            elif data[0] < 0xE0 and max(data[1:]) > maschine.LED_MAX:
                self.bad.append((data[0], "too bright"))
            elif data[0] >= 0xE0:
                at = data[3]*32
                self.lcd[data[0] & 1][at:at+256] = data[9:]
                self.painted.add((data[0], data[3]))
                self.uploads += 1

    def unplug(self):
        self.open = False
        # close() alone waits for the blocked recv() in _drain, so an app that
        # happens to be silent would never notice.
        with contextlib.suppress(OSError):
            self.wire.shutdown(socket.SHUT_RDWR)
        self.wire.close()


class SoakTest(unittest.TestCase):
    def setUp(self):
        self.rng = random.Random(SEED)
        self.desktop = Desktop(self.rng)
        tmp = self.enterContext(tempfile.TemporaryDirectory())
        patch = lambda *a, **k: self.enterContext(mock.patch.object(*a, **k))
        for module, names in ((app, ("CONFIG_PATH", "MODES_PATH", "STATE_PATH")),
                              (audio, ("BUTTONS_PATH",)), (eq, ("CONF_PATH",)),
                              (jam, ("JAM_CONFIG",))):
            for name in names:
                patch(module, name, f"{tmp}/{module.__name__}.{name}")
        with open(tmp + "/buttons.toml", "w") as fh:
            fh.write('[display1]\nrun = "x"\n[display2]\nopen = "y"\nserve = "z"\n'
                     'port = 9\nwait_s = 0.1\n')
        patch(app, "BUTTONS_PATH", tmp + "/buttons.toml")
        patch(app, "OPENCODE_DB", tmp + "/none")
        patch(hypr, "_request", self.desktop.request)
        patch(hypr, "watch", lambda stop, changed: None)
        patch(app.App, "_port_up", staticmethod(lambda port: False))
        patch(mpris, "_mpv_sock", lambda pid: None)
        self.maxDiff = 0
        patch(subprocess, "run", self.desktop.run)
        patch(subprocess, "Popen", self.desktop.popen)
        self.unit = Unit()
        patch(maschine, "find_hidraw", lambda *a: "fake")
        real = os.open
        patch(os, "open", lambda path, *a, **k: os.dup(self.unit.host.fileno())
              if path == "fake" else real(path, *a, **k))
        self.log = io.StringIO()
        self.enterContext(contextlib.redirect_stdout(self.log))
        self.enterContext(contextlib.redirect_stderr(self.log))
        self.dev = maschine.MaschineMK2.open()
        self.app = app.App(self.dev, app.load_config())
        self.slowest = 0.0
        dispatch = self.dev.dispatch

        def timed(buf):
            start = time.thread_time()
            dispatch(buf)
            self.slowest = max(self.slowest, time.thread_time() - start)
        self.dev.dispatch = timed
        self.loop = threading.Thread(target=self.app.run, daemon=True)
        self.loop.start()
        self.addCleanup(self.finish)

    def finish(self):
        if not self.app.stop.is_set():
            self.app.shutdown()
        self.unit.unplug()

    def until(self, check, secs=8):
        end = time.monotonic() + secs
        while time.monotonic() < end:
            if check():
                return True
            time.sleep(0.02)
        return False

    def play(self, secs):
        """Random hands. The mode keys often, the brightness lock only for a while."""
        rng, unit = self.rng, self.unit
        names = [n for n in maschine.BUTTON_NAMES if n]
        end = time.monotonic() + secs
        while time.monotonic() < end and not self.dev.dead:
            roll = rng.random()
            if roll < 0.35:
                for pad in rng.sample(range(16), rng.randint(1, 3)):
                    unit.pads[pad] = rng.choice((0, 40, 300, 1500, 4095))
            elif roll < 0.6:
                unit.press(rng.choice(names))
            elif roll < 0.68:
                unit.press("shift", rng.choice(names))
            elif roll < 0.73:
                unit.press(rng.choice(("control", "step", "step")))
            elif roll < 0.95:
                knob = rng.randrange(8)      # never the ninth, it locks the unit
                for _ in range(rng.randint(1, 12)):
                    unit.knobs[knob] += rng.choice((-4, 1, 4))
                    unit.controls()
                    time.sleep(0.001)
            else:
                self.desktop.windows = rng.randint(0, 3)
            time.sleep(rng.random()*0.01)
        unit.pads = [0]*16

    def go(self, mode):
        def there():
            if self.app._mode == mode:
                return True
            self.unit.press("control" if mode == "control" else "step")
            time.sleep(0.05)
            return False
        self.assertTrue(self.until(there), mode)

    def test_random_hands_unplug_and_farewell(self):
        self.play(SECS)
        self.assertTrue(self.loop.is_alive())

        # Unplugged in the middle of everything, then plugged in again.
        old, self.unit = self.unit, Unit()
        old.unplug()
        # Both screens in full. A count would depend on the animation.
        self.assertTrue(self.until(lambda: not self.dev.dead and len(self.unit.painted) == 16),
                        f"{len(self.unit.painted)}/16 of the picture after a reconnect, "
                        f"dead {self.dev.dead}, mode {self.app._mode}")
        self.play(1)

        # It still does its job: every mode paints both screens.
        self.desktop.flaky, self.desktop.windows = False, 0
        for mode in app.MODE_ORDER:
            self.go(mode)
            self.app._splash_until = 0
            self.app._screen_hash = [None, None]
            seen = self.unit.uploads
            self.assertTrue(self.until(lambda: self.unit.uploads >= seen + 16), mode)
            self.assertTrue(all(any(ram) for ram in self.unit.lcd), mode)

        self.app.shutdown()
        self.loop.join(3)
        self.assertFalse(self.loop.is_alive())
        self.assertTrue(self.until(lambda: not any(map(any, self.unit.lcd))), "LCDs stay lit")
        log = self.log.getvalue()
        self.assertNotIn("Traceback", log, log[log.find("Traceback"):][:3000])
        for line in log.splitlines():
            self.assertNotRegex(line, r"^(frame failed|dispatch error|jam voice render failed"
                                      r"|mode (enter|exit)|audio button .* failed)", log[-3000:])
        self.assertEqual(old.bad + self.unit.bad, [])
        # Reports arrive every 1.3 ms. CPU time, so a busy machine can't fail it.
        self.assertLess(self.slowest, 0.05)


if __name__ == "__main__":
    unittest.main()
