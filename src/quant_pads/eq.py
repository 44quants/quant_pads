# Copyright (C) 2025 Krzysztof Suchcicki
# SPDX-License-Identifier: GPL-3.0-or-later

"""8-band parametric EQ backed by PipeWire's filter-chain.

A dedicated `pipewire -c <conf>` process hosts the EQ (no restart of
the user's PipeWire needed): it registers effect_input.qp_eq as an
Audio/Sink whose output auto-links to the real sink. The conf file is
generated on first use; band gains are written live through
`pw-cli set-param <id> Props '{ params = [ ... ] }'`.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import time

# knob i -> (filter node, center Hz, shelf shape, peek caption)
BANDS = (
    ("eq_band_1", 60.0, "bq_lowshelf", "60"),
    ("eq_band_2", 170.0, "bq_peaking", "170"),
    ("eq_band_3", 400.0, "bq_peaking", "400"),
    ("eq_band_4", 1000.0, "bq_peaking", "1K"),
    ("eq_band_5", 2500.0, "bq_peaking", "2.5K"),
    ("eq_band_6", 6000.0, "bq_peaking", "6K"),
    ("eq_band_7", 12000.0, "bq_peaking", "12K"),
    ("eq_band_8", 16000.0, "bq_highshelf", "16K"),
)
IN_NODE = "effect_input.qp_eq"
CONF_PATH = os.path.expanduser("~/.config/quant_pads/eq-filter-chain.conf")
DEFAULT_SINK_FALLBACK = "alsa_output"   # name prefix for a real sink


def _default_sink() -> str:
    out = _run(["pactl", "get-default-sink"]).strip()
    if out and out != IN_NODE:
        return out
    # pactl down or EQ already default — never point the EQ at itself,
    # that feeds output into input
    return _hw_sink()


def _conf(target: str) -> str:
    nodes, links, params = [], [], []
    for i, (name, freq, shape, _cap) in enumerate(BANDS):
        nodes.append(
            f'{{ type = builtin name = {name} label = {shape}\n'
            f'  control = {{ "Freq" = {freq} "Q" = 1.0 "Gain" = 0.0 }} }}')
        if i:
            links.append(f'{{ output = "{BANDS[i-1][0]}:Out" '
                         f'input = "{name}:In" }}')
        params.append(f'{name} = {{ "Freq" = {freq} "Q" = 1.0 '
                      f'"Gain" = 0.0 }}')
    return f"""context.properties = {{ log.level = 2 }}
context.spa-libs = {{
    audio.convert.* = audioconvert/libspa-audioconvert
    support.*       = support/libspa-support
}}
context.modules = [
    {{ name = libpipewire-module-rt
        args = {{ rt.prio = 83 rt.time.soft = -1 rt.time.hard = -1 }}
        flags = [ ifexists nofail ]
    }}
    {{ name = libpipewire-module-protocol-native }}
    {{ name = libpipewire-module-client-node }}
    {{ name = libpipewire-module-adapter }}
    {{ name = libpipewire-module-filter-chain
        args = {{
            node.description = "QP EQ"
            media.name       = "QP EQ"
            filter.graph = {{
                nodes = [ {', '.join(nodes)} ]
                links = [ {', '.join(links)} ]
            }}
            audio.channels = 2
            audio.position = [ FL FR ]
            capture.props = {{
                node.name   = "{IN_NODE}"
                media.class = Audio/Sink
            }}
            playback.props = {{
                node.name    = "effect_output.qp_eq"
                node.passive = true
                {f'target.object = "{target}"' if target else ""}
            }}
        }}
    }}
]
"""


def _run(cmd: list[str], timeout: float = 4.0) -> str:
    try:
        return subprocess.run(cmd, capture_output=True, text=True,
                              timeout=timeout).stdout
    except (OSError, subprocess.TimeoutExpired):
        return ""


def _sink_volumes(name: str) -> list[int]:
    """Per-channel raw volumes of a sink (65536 = 100%), [] on failure."""
    out = _run(["pactl", "get-sink-volume", name])
    first = out.splitlines()[0] if out else ""
    return [int(v) for v in re.findall(r"[\w-]+:\s*(\d+)\s*/", first)]


def _nodes() -> list[dict]:
    """[(id, node.name, media.class, priority.session)] from pw-dump."""
    try:
        dump = json.loads(_run(["pw-dump"]) or "[]")
    except json.JSONDecodeError:
        return []
    out = []
    for o in dump:
        props = o.get("info", {}).get("props", {})
        out.append((o.get("id"), props.get("node.name", ""),
                    props.get("media.class", ""),
                    props.get("priority.session") or 0))
    return out


def _hw_sink() -> str:
    """Best real output: highest priority.session among hw sinks —
    mirrors what WirePlumber itself would pick as default."""
    best, best_p = "", -1
    for _nid, name, kls, prio in _nodes():
        if kls == "Audio/Sink" and name != IN_NODE \
                and name.startswith(DEFAULT_SINK_FALLBACK) \
                and prio > best_p:
            best, best_p = name, prio
    return best


class FilterEQ:
    """Lazy lifecycle for the qp_eq filter-chain sink."""

    def __init__(self):
        self._id: int | None = None
        self._checked_at = 0.0
        self._prev_sink: str | None = None

    def _find(self) -> int | None:
        for nid, name, kls, _p in _nodes():
            if name == IN_NODE:
                return nid
        return None

    def _spawn_daemon(self) -> None:
        os.makedirs(os.path.dirname(CONF_PATH), exist_ok=True)
        with open(CONF_PATH, "w") as fh:
            fh.write(_conf(_default_sink()))
        try:
            # its own transient user service — quant-pads.service is
            # KillMode=control-group, so a plain child dies on every
            # restart; if qp_eq is the session default, losing it
            # kills whatever is playing
            subprocess.Popen(
                ["systemd-run", "--user", "--quiet",
                 "--unit=quant-pads-eq", "--collect",
                 "pipewire", "-c", CONF_PATH],
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except OSError as e:
            print(f"eq: cannot start pipewire -c: {e}",
                  flush=True)

    def ensure(self) -> int | None:
        """Return the EQ input node id, spawning the daemon if needed.

        Never touches the session default by itself — routing is
        route()'s job, called by the audio mode, not by a restart.
        """
        nid = self._find()
        if nid is None and time.time() > self._checked_at + 10:
            self._checked_at = time.time()
            print("eq: qp_eq missing — starting filter-chain daemon",
                  flush=True)
            self._spawn_daemon()
            deadline = time.time() + 4.0
            while time.time() < deadline and nid is None:
                time.sleep(0.3)
                nid = self._find()
        self._id = nid
        return nid

    def route(self) -> None:
        """Point the session default at the EQ input so desktop audio
        flows through the chain — and remember where to hand it back.

        Scoped to audio mode (called on enter, unroute() on exit): a
        daemon restart never steals the default, and outside the mode
        no audio depends on the EQ chain surviving.
        """
        if self.ensure() is None:
            return
        cur = _run(["pactl", "get-default-sink"]).strip()
        if not cur:
            return
        if cur != IN_NODE:
            self._prev_sink = cur
            _run(["pactl", "set-default-sink", IN_NODE])
            print(f"eq: session audio -> {IN_NODE} (was {cur})",
                  flush=True)
        # loudness lives on the physical sink: omarchy-audio-output-sink
        # resolves effect_input.* -> effect_output.* -> the sink below,
        # so the keys/OSD write hardware volume. The EQ input must stay
        # transparent or the level applies twice — with both sinks at
        # 63% the chain measured ~-8dB quieter than the direct path.
        # Pinned even when already routed: the pactl default survives a
        # daemon restart, and WirePlumber may have left a stored volume
        _run(["pactl", "set-sink-volume", IN_NODE, "100%"])
        _run(["pactl", "set-sink-mute", IN_NODE, "0"])

    def unroute(self) -> None:
        """Hand the session default back to hardware."""
        if _run(["pactl", "get-default-sink"]).strip() != IN_NODE:
            return
        name = self._prev_sink or _hw_sink()
        if name:
            _run(["pactl", "set-default-sink", name])
            print(f"eq: session audio -> {name}", flush=True)

    def enforce_volume(self) -> None:
        """While routed, qp_eq IS the default: a writer that skips the
        DSP-sink resolution (pavucontrol, wpctl on @DEFAULT_SINK@) lands
        on it instead of the hardware. Forward the write downstream and
        reset the input to transparent, so there is exactly one volume.
        """
        if _run(["pactl", "get-default-sink"]).strip() != IN_NODE:
            return
        name = _hw_sink()
        if not name:
            return
        vols = _sink_volumes(IN_NODE)
        if vols and any(v != 65536 for v in vols):
            _run(["pactl", "set-sink-volume", name]
                 + [str(v) for v in vols])
            _run(["pactl", "set-sink-volume", IN_NODE, "100%"])
            print(f"eq: stray volume -> {name}", flush=True)
        if "yes" in _run(["pactl", "get-sink-mute", IN_NODE]):
            _run(["pactl", "set-sink-mute", name, "1"])
            _run(["pactl", "set-sink-mute", IN_NODE, "0"])
            print(f"eq: stray mute -> {name}", flush=True)

    def set_band(self, band: int, gain_db: float) -> bool:
        """band: 0-7 -> eq_band_1..8; gain in dB (clamped +-12)."""
        if not 0 <= band < len(BANDS):
            return False
        if self._id is None and self.ensure() is None:
            return False
        gain = max(-12.0, min(12.0, gain_db))
        name = BANDS[band][0]
        out = _run(["pw-cli", "set-param", str(self._id), "Props",
                    f'{{ params = [ "{name}:Gain" {gain:.2f} ] }}'])
        if "error" in out.lower():
            self._id = None            # node died; re-resolve next time
            return False
        return True

    def recover_default(self) -> None:
        """If qp_eq is still the default after its node died, hand the
        default back to hardware — WirePlumber usually beats us to it,
        but a stale default name leaves apps silent."""
        if self._find() is not None:
            return
        if _run(["pactl", "get-default-sink"]).strip() != IN_NODE:
            return
        name = _hw_sink()
        if name:
            _run(["pactl", "set-default-sink", name])
            print(f"eq: {IN_NODE} gone — default -> {name}",
                  flush=True)
