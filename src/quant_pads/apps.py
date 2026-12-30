# Copyright (C) 2026 Krzysztof Suchcicki
# SPDX-License-Identifier: AGPL-3.0-or-later

"""Workspaces on a button: find out what is open, start it again, and keep it
in buttons.toml without touching the user's own lines.

Everything here reads /proc or waits for windows. Run it in a job lane.
"""

from dataclasses import dataclass, field
import glob
import json
import os
import pwd
import re
import shlex
import shutil
import sys
import tomllib
from urllib.parse import urlsplit

from . import clock, hypr, usage

TERMINAL = "omarchy-launch-terminal"
WEBAPP = "omarchy-launch-webapp"
# Chromium browsers class an --app window as <browser>-<host>_<path>-<profile>.
WEB_PREFIXES = ("chrome-", "chromium-", "brave-", "vivaldi-",
                "microsoft-edge-", "helium-")
SHELLS = {"bash", "zsh", "fish", "sh", "dash", "nu", "ksh"}
WRAPPERS = SHELLS | {"node", "MainThread", "bun"}   # what an agent hides behind
NOT_AGENTS = {"ollama"}      # needs arguments, so its bare name is no way back
LOCAL = ("127.0.0.1", "localhost")
WINDOW_SECS = 10.0           # a cold start of a big app


@dataclass
class Found:
    """One window, and what starts it again."""

    name: str
    detail: str
    spec: dict
    project: str = ""        # folder an agent or shell works in


@dataclass
class Entry:
    """The parts of a .desktop file that matter here."""

    id: str
    name: str = ""
    exec: str = ""
    wmclass: str = ""
    url: str = field(init=False, default="")

    def __post_init__(self):
        self.url = _url(self.exec)


# -- finding out what is open -------------------------------------------------


def _norm(text):
    return "".join(ch for ch in text.lower() if ch.isalnum())


def _url(command):
    m = re.search(r"https?://[^\s\"'?#$]+", command or "")
    return m[0] if m else ""


def _web_key(url):
    """The part of the window class that Chromium makes out of a URL."""
    parts = urlsplit(url)
    return f"{parts.hostname or ''}_{(parts.path or '/').replace('/', '_')}".lower()


def desktop_entries():
    data = os.environ.get("XDG_DATA_HOME") or os.path.expanduser("~/.local/share")
    dirs = os.environ.get("XDG_DATA_DIRS") or "/usr/local/share:/usr/share"
    found = {}
    for base in (data, *dirs.split(":")):
        for path in sorted(glob.glob(os.path.join(base, "applications", "*.desktop"))):
            name = os.path.basename(path)
            if name in found:
                continue            # the user's own entry hides the system's
            keys = {}
            try:
                with open(path, encoding="utf-8", errors="replace") as fh:
                    inside = False
                    for line in fh:
                        if line.startswith("["):
                            if inside:
                                break
                            inside = line.strip() == "[Desktop Entry]"
                        elif inside and "=" in line:
                            key, value = line.split("=", 1)
                            keys.setdefault(key.strip(), value.strip())
            except OSError:
                continue
            found[name] = Entry(name, keys.get("Name", ""), keys.get("Exec", ""),
                                keys.get("StartupWMClass", ""))
    return list(found.values())


def _cwd(pid):
    try:
        path = os.readlink(f"/proc/{pid}/cwd")
    except OSError:
        return ""
    return path if os.path.isdir(path) else ""


def _argv(pid):
    try:
        with open(f"/proc/{pid}/cmdline", "rb") as fh:
            return [a.decode("utf-8", "replace") for a in fh.read().split(b"\0") if a]
    except OSError:
        return []


def _tilde(path):
    home = os.path.expanduser("~")
    return "~" + path[len(home):] if path == home or path.startswith(home + "/") else path


def _servers(specs):
    """port -> how to reach it, from every button that knows one."""
    known = {}
    for spec in specs.values():
        for s in (spec, spec.get("before"), *spec.get("apps", ())):
            if isinstance(s, dict) and type(s.get("port")) is int and (
                    s.get("serve") or s.get("open")):
                known.setdefault(s["port"], {}).update(
                    {k: s[k] for k in ("serve", "open", "port", "wait_s") if k in s})
    return known


class Finder:
    """What is on one workspace right now."""

    def __init__(self, specs, cfg, entries=None, stats=None):
        self.agents = set(cfg["agent_comms"]) - NOT_AGENTS
        self.terminals = cfg["terminal_classes"]
        self.servers = _servers(specs)
        self.entries = desktop_entries() if entries is None else entries
        self.comms, self.children = {}, {}
        for pid, (ppid, _, comm) in (usage._read_stats() if stats is None else stats).items():
            self.comms[pid] = comm
            self.children.setdefault(ppid, []).append(pid)

    def look(self, state):
        """(found, names of what can't be started again) on the shown workspace."""
        mon = next((m for m in state.monitors if m.focused), None)
        if mon is None:
            return [], []
        wins = sorted((c for c in state.clients if c.workspace_id == mon.active_ws),
                      key=lambda c: (c.floating, c.x, c.y))
        pids = [c.pid for c in wins]
        found, skipped = [], []
        for c in wins:
            hit = self._window(c, pids.count(c.pid) > 1)
            if hit is None:
                skipped.append(c.title or c.klass)
                continue
            if c.floating:
                hit.spec["float"] = True
            if c.w and mon.w:
                hit.spec["place"] = [round(100*v, 1) for v in (
                    (c.x-mon.x)/mon.w, (c.y-mon.y)/mon.h, c.w/mon.w, c.h/mon.h)]
            found.append(hit)
        # The window of a server and its web app: only one of them may start it.
        served = {f.spec["port"] for f in found if "serve" in f.spec and "open" not in f.spec}
        for f in found:
            if "open" in f.spec and f.spec.get("port") in served:
                f.spec.pop("serve", None)
        return found, skipped

    def _window(self, c, shared):
        if c.klass in self.terminals:
            return self._terminal(c, shared)
        for prefix in WEB_PREFIXES:
            if c.klass.startswith(prefix):
                return self._web(c, c.klass[len(prefix):].rsplit("-", 1)[0])
        return self._plain(c)

    def _tree(self, pid):
        for child in self.children.get(pid, ()):
            yield child
            yield from self._tree(child)

    def _terminal(self, c, shared):
        if shared:
            # One process draws several windows. Which shell is whose is a
            # guess, and a wrong folder is worse than none.
            return Found("Terminal", "folder unknown", {"run": TERMINAL})
        for pid in self._tree(c.pid):
            argv = _argv(pid)
            for port, s in self.servers.items():
                want = shlex.split(s.get("serve", ""))
                want = want[1:] if want[:1] == [TERMINAL] else want
                tail = argv[-len(want):] if want else []
                if tail and [os.path.basename(tail[0]), *tail[1:]] == \
                        [os.path.basename(want[0]), *want[1:]]:
                    spec = {k: v for k, v in s.items() if k != "open"}
                    return Found("Server", " ".join(want[-2:]).rpartition("/")[2], spec)
        # Follow the newest shell down to an agent. Anything else that runs
        # there is not repeated, a button must not rerun a random command.
        node, agent = c.pid, None
        folder = ""
        while agent is None:
            below = sorted(self.children.get(node, ()), reverse=True)
            agent = next((p for p in below if self.comms[p] in self.agents), None)
            node = agent or next((p for p in below if self.comms[p] in WRAPPERS), None)
            if node is None:
                break
            folder = _cwd(node) or folder
        folder = folder or os.path.expanduser("~")
        spec = {"run": TERMINAL, "dir": folder}
        if agent:
            spec["agent"] = self.comms[agent]
        return Found(self.comms[agent].capitalize() if agent else "Terminal",
                     _tilde(folder), spec, folder)

    def _web(self, c, key):
        host, _, path = key.partition("_")
        hits = [e for e in self.entries
                if (_web_key(e.url) == key if e.url else
                    e.wmclass.lower() == c.klass)]
        if len(hits) > 1 or host in LOCAL and path == "_":
            # The class leaves the port out. Local tools differ by title only.
            title = _norm(c.title)
            hits = [e for e in hits if _norm(e.name) and title.startswith(_norm(e.name))] \
                or ([] if host in LOCAL else hits)
            hits.sort(key=lambda e: -len(e.name))
        if hits:
            e = hits[0]
            port = urlsplit(e.url).port if e.url else None
            if port in self.servers and "open" in self.servers[port]:
                return Found(e.name, "server and login", dict(self.servers[port]))
            if e.url:
                return Found(e.name, host, {"run": f"{WEBAPP} {shlex.quote(e.url)}"})
            return Found(e.name, "", {"run": f"uwsm-app -- {shlex.quote(e.id)}"})
        if host in LOCAL or "." not in host:
            return None
        url = f"https://{host}{path.replace('_', '/')}"
        return Found(host.removeprefix("www.").split(".")[0].capitalize(), host,
                     {"run": f"{WEBAPP} {shlex.quote(url)}"})

    def _plain(self, c):
        def rank(e):
            stem = e.id.removesuffix(".desktop").lower()
            program = os.path.basename((e.exec.split() or [""])[0]).lower()
            tests = (stem == c.klass, e.wmclass.lower() == c.klass,
                     stem.rpartition(".")[2] == c.klass, program == c.klass)
            return tests.index(True) if True in tests else None
        ranked = [(r, e.id, e) for e in self.entries
                  if not e.url and (r := rank(e)) is not None]
        if ranked:
            e = min(ranked, key=lambda x: x[:2])[2]
            return Found(e.name or c.klass, "", {"run": f"uwsm-app -- {shlex.quote(e.id)}"})
        argv = _argv(c.pid)
        if not argv or not shutil.which(argv[0]):
            return None
        spec = {"run": f"uwsm-app -- {shlex.join(argv)}"}
        inner = max(self.children.get(c.pid, ()), default=None)
        if os.path.basename(argv[0]) in self.terminals and inner and _cwd(inner):
            spec["dir"] = _cwd(inner)           # a terminal app like btop
        return Found(c.klass.rpartition(".")[2].capitalize(), "", spec)


def suggest(found):
    """A name of up to six characters: the project, or else the first app."""
    home = os.path.expanduser("~")
    projects = {f.project for f in found if f.project and f.project != home}
    if len(projects) == 1:
        name = os.path.basename(projects.pop())
    else:
        plain = [f for f in found if not f.project]
        name = (plain or found)[0].name if found else ""
    return "".join(ch for ch in name.upper() if ch.isascii() and ch.isalnum())[:6]


# -- buttons.toml -------------------------------------------------------------


def problem(spec):
    """What is wrong with an entry of buttons.toml, None if nothing is."""
    if not isinstance(spec, dict):
        return "not a table"
    if "port" in spec and not (type(spec["port"]) is int and 0 < spec["port"] < 65536):
        return "port must be 1-65535"
    if type(spec.get("wait_s", 20)) not in (int, float):
        return "wait_s must be a number"
    if any(not isinstance(spec.get(k, ""), str)
           for k in ("run", "open", "serve", "dir", "agent")):
        return "commands must be text"
    place = spec.get("place", [0, 0, 1, 1])
    if not (isinstance(place, list) and len(place) == 4
            and all(type(v) in (int, float) for v in place)
            and min(place[2:]) > 0):
        return "place must be [x, y, width, height] in percent"
    if "apps" in spec:
        if not isinstance(spec["apps"], list) or not spec["apps"]:
            return "apps must be a list"
        for app in spec["apps"]:
            bad = problem(app) or ("an app needs run, open or serve" if not any(
                app.get(k) for k in ("run", "open", "serve")) else None)
            if bad or "apps" in app:
                return bad or "apps can't be nested"
    return None


def _toml(value):
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, str):
        return json.dumps(value, ensure_ascii=False)
    if isinstance(value, list):
        return "[" + ", ".join(map(_toml, value)) + "]"
    return f"{value:.10g}"


def _find(text, name):
    """(start, end) of the header `[name]`, brackets included."""
    hits = list(re.finditer(rf"^[ \t]*(\[[ \t]*{re.escape(name)}[ \t]*\])[ \t]*(?:#.*)?$",
                            text, re.M))
    if len(hits) != 1:
        raise ValueError(f"no single [{name}] section")
    return hits[0].span(1)


def _section(text, name):
    """(start, end) of a whole section. Comments above the next header stay."""
    start = _find(text, name)[0]
    line_end = text.find("\n", start)
    if line_end < 0:
        return start, len(text)
    after = re.compile(r"^[ \t]*\[", re.M).search(text, line_end + 1)
    lines = text[start:after.start() if after else len(text)].splitlines(True)
    while after and (not lines[-1].strip() or lines[-1].lstrip().startswith("#")):
        lines.pop()
    return start, start + len("".join(lines))


def _rename(text, old, new):
    start, end = _find(text, old)
    return f"{text[:start]}[{new}]{text[end:]}"


def _checked(text, want):
    """Never write a file that says anything else than it should."""
    if tomllib.loads(text) != want:
        raise ValueError("the file is written in a way that can't be edited safely")
    return text


def assign(text, name, label, specs):
    """buttons.toml with these apps on a button. A command that was there is
    kept as [name.before], word for word."""
    old = tomllib.loads(text)
    rows = ["  { " + ", ".join(f"{k} = {_toml(v)}" for k, v in s.items()) + " },\n"
            for s in specs]
    block = f"[{name}]\nlabel = {_toml(label)}\napps = [\n{''.join(rows)}]\n"
    mine = {"label": label, "apps": specs}
    was = old.get(name)
    if was is None:
        text = f"{text.rstrip()}\n\n{block}" if text.strip() else block
    elif "apps" in was:
        start, end = _section(text, name)
        text = text[:start] + block + text[end:]
        if "before" in was:
            mine["before"] = was["before"]
    else:
        start = _find(text, name)[0]
        text = _rename(text, name, f"{name}.before")
        text = f"{text[:start]}{block}\n{text[start:]}"
        mine["before"] = was
    return _checked(text, {**old, name: mine})


def remove(text, name):
    """The opposite: the apps go and the old command is back."""
    old = tomllib.loads(text)
    was = old.pop(name)
    if "apps" not in was:
        raise ValueError(f"[{name}] has no apps")
    start, end = _section(text, name)
    text = text[:start] + text[end:].lstrip("\n")
    if "before" in was:
        text = _rename(text, f"{name}.before", name)
        old[name] = was["before"]
    return _checked(text, old)


def save(path, edit):
    """Apply edit(text) to a file in one step. The last version stays in .bak."""
    path = os.path.realpath(path)       # dotfiles are often links
    try:
        with open(path, encoding="utf-8") as fh:
            text = fh.read()
    except FileNotFoundError:
        text = ""
    new = edit(text)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    if text:
        shutil.copy2(path, path + ".bak")
    with open(path + ".new", "w", encoding="utf-8") as fh:
        fh.write(new)
    if text:
        shutil.copymode(path, path + ".new")
    os.replace(path + ".new", path)


# -- starting it again --------------------------------------------------------


def command(spec, key="run"):
    """The shell command for one app, in its folder and with its agent."""
    cmd = spec[key]
    folder = os.path.expanduser(spec.get("dir", ""))
    if folder and not os.path.isdir(folder):
        print(f"apps: {folder} is gone, starting at home", file=sys.stderr, flush=True)
        folder = os.path.expanduser("~")
    if folder:
        first, _, rest = cmd.partition(" ")
        cmd = (f"{first} --dir={shlex.quote(folder)} {rest}".rstrip() if first == TERMINAL
               else f"cd {shlex.quote(folder)} && {cmd}")
    if spec.get("agent"):
        # Interactive, because that is where PATH and aliases are set up. The
        # shell stays when the agent quits, like in the terminal it came from.
        shell = pwd.getpwuid(os.getuid()).pw_shell or "bash"
        cmd += f" {shell} -ic {shlex.quote(spec['agent'] + '; exec ' + shell)}"
    return cmd


def _leaves(node):
    return [node] if isinstance(node, dict) else _leaves(node[1]) + _leaves(node[2])


def _lead(node):
    """The app that opens first and holds the place for the others. A server
    comes before the web app that waits for it."""
    leaves = _leaves(node)
    return next((a for a in leaves if a.get("serve")), leaves[0])


def _box(node):
    places = [a["place"] for a in _leaves(node)]
    x, y = min(p[0] for p in places), min(p[1] for p in places)
    return (x, y, max(p[0]+p[2] for p in places) - x, max(p[1]+p[3] for p in places) - y)


def tree(specs):
    """The splits that lead to these places: an app or (axis, first, second).
    None when no straight cut separates them, like in stacked windows."""
    if len(specs) == 1:
        return specs[0]
    for axis in (0, 1):
        for cut in sorted(a["place"][axis] for a in specs)[1:]:
            first = [a for a in specs if a["place"][axis] + a["place"][axis+2] <= cut + 0.3]
            second = [a for a in specs if a["place"][axis] >= cut - 0.3]
            if first and second and len(first) + len(second) == len(specs):
                halves = tree(first), tree(second)
                return None if None in halves else (axis, *halves)
    return None


class _Adrift(Exception):
    """The desktop went its own way. Open the rest without a layout."""


class Launcher:
    def __init__(self, specs, port_up, stop):
        self.port_up, self.stop = port_up, stop
        # A server that already runs somewhere needs no second window.
        self.todo = [s for s in specs if s.get("run") or s.get("open")
                     or not self._up(s)]
        self.mon = self.ws = None

    def _up(self, spec):
        return "port" in spec and self.port_up(spec["port"])

    @staticmethod
    def _poll():
        """None when Hyprland's answer got lost. That must not stop the rest."""
        try:
            return hypr.poll()
        except ValueError:
            return None

    def run(self):
        state = self._poll()
        self.mon = next((m for m in state.monitors if m.focused), None) if state else None
        todo = self.todo
        if self.mon is not None and todo and all("place" in s for s in todo):
            self.ws = self.mon.active_ws
            tiled = [s for s in todo if not s.get("float")]
            empty = not any(c.workspace_id == self.ws for c in state.clients)
            plan = tree(tiled) if tiled else None
            if empty and (plan is not None or not tiled) and (len(todo) > 1 or not tiled):
                try:
                    self._arrange(plan, [s for s in todo if s.get("float")])
                except _Adrift as e:
                    print(f"apps: layout given up, {e}", file=sys.stderr, flush=True)
        # Whatever is left. The ones that wait for a server come last.
        for spec in sorted(self.todo, key=lambda s: "open" in s and "port" in s):
            self._start(spec)
        self.todo = []

    def _arrange(self, plan, floating):
        first = None
        if plan is not None:
            first = self._open(_lead(plan))
            self._fill(plan, first)
        for spec in floating:
            address = self._open(spec)
            first = first or address
            hypr.float_window(address, *self._pixels(spec["place"], True))
        hypr.focus_window(first)

    def _fill(self, node, address):
        """Split the window that holds this place until everything is in."""
        if isinstance(node, dict):
            return
        axis, a, b = node
        mine = _lead(node)
        here, there = (a, b) if any(s is mine for s in _leaves(a)) else (b, a)
        hypr.split_next(address, ("lr", "ud")[axis][there is b])
        new = self._open(_lead(there))
        hypr.resize_window(address, *self._pixels(_box(here))[2:])
        self._fill(here, address)
        self._fill(there, new)

    def _pixels(self, place, absolute=False):
        x, y, w, h = (v/100 for v in place)
        m = self.mon
        return (round(x*m.w) + m.x*absolute, round(y*m.h) + m.y*absolute,
                round(w*m.w), round(h*m.h))

    def _open(self, spec):
        """Start one app and wait for its window."""
        self.todo = [s for s in self.todo if s is not spec]
        known = self._start(spec, True)
        if known is None:
            raise _Adrift("no answer from Hyprland")
        end = clock.now() + WINDOW_SECS
        while clock.now() < end and not self.stop.wait(0.05):
            state = self._poll()
            if state is None:
                continue
            if not any(m.name == self.mon.name and m.focused and m.active_ws == self.ws
                       for m in state.monitors):
                raise _Adrift("the user went to another workspace")
            for c in state.clients:
                # A splash screen floats and goes away again. A window that was
                # floated by hand opens tiled.
                if (c.address not in known and c.workspace_id == self.ws
                        and (spec.get("float") or not c.floating)):
                    return c.address
        raise _Adrift(f"no window from {spec.get('run') or spec.get('open')}")

    def _start(self, spec, look=False):
        """Returns the windows that were there right before, if asked to."""
        key = next(k for k in ("run", "open", "serve") if spec.get(k))
        if key == "open" and "port" in spec and not self._up(spec):
            if spec.get("serve"):
                hypr.exec_cmd(command(spec, "serve"))
            end = clock.now() + float(spec.get("wait_s", 20))
            while clock.now() < end and not self._up(spec):
                if self.stop.wait(0.4):
                    break
        state = self._poll() if look else None
        known = {c.address for c in state.clients} if state else None
        print(f"apps: {spec[key]}", file=sys.stderr, flush=True)
        hypr.exec_cmd(command(spec, key))
        return known
