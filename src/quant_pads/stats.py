# Copyright (C) 2026 Krzysztof Suchcicki
# SPDX-License-Identifier: AGPL-3.0-or-later

"""System stats for the left LCD: CPU, RAM, GPU/VRAM, NET, DSK.

GPU combines DRM sysfs and NVML, with nvidia-smi as the fallback.
Rate metrics (net/disk) auto-scale: the bar's max follows a decaying
peak so the display stays readable at any throughput.
"""

from __future__ import annotations

import ctypes
import glob
import os
import shutil
import subprocess
import time
from dataclasses import dataclass, field

CLK_TCK = os.sysconf("SC_CLK_TCK")


@dataclass
class Gpu:
    name: str
    util: float = 0.0          # %
    vram_used: float = 0.0     # MiB
    vram_total: float = 0.0    # MiB


@dataclass
class Sample:
    cpu: float = 0.0           # %
    ram_used: float = 0.0      # GiB
    ram_total: float = 0.0
    gpus: list[Gpu] = field(default_factory=list)
    net_rate: float = 0.0      # B/s
    net_max: float = 1.0
    disk_rate: float = 0.0     # B/s
    disk_max: float = 1.0


class _Memory(ctypes.Structure):
    """nvmlMemory_v2_t, the layout behind nvidia-smi's memory.used."""
    _fields_ = [("version", ctypes.c_uint), ("total", ctypes.c_ulonglong),
                ("reserved", ctypes.c_ulonglong), ("free", ctypes.c_ulonglong),
                ("used", ctypes.c_ulonglong)]


class _Utilization(ctypes.Structure):
    _fields_ = [("gpu", ctypes.c_uint), ("memory", ctypes.c_uint)]


class Nvml:
    """The driver library behind nvidia-smi. Starting that tool cost 40 ms
    per poll, all of it on the loop that paints the pads."""

    def __init__(self):
        self._lib = ctypes.CDLL("libnvidia-ml.so.1")
        self._call("nvmlInit_v2")
        count = ctypes.c_uint()
        self._call("nvmlDeviceGetCount_v2", ctypes.byref(count))
        self._devices = []
        for i in range(count.value):
            device = ctypes.c_void_p()
            self._call("nvmlDeviceGetHandleByIndex_v2", i, ctypes.byref(device))
            self._devices.append(device)

    def _call(self, name, *args):
        code = getattr(self._lib, name)(*args)
        if code:
            raise OSError(f"{name}: {code}")

    def sample(self) -> list[tuple[float, float, float]]:
        """(utilization %, used MiB, total MiB) per device."""
        rows = []
        for device in self._devices:
            util = _Utilization()
            memory = _Memory(version=ctypes.sizeof(_Memory) | 2 << 24)
            self._call("nvmlDeviceGetUtilizationRates", device, ctypes.byref(util))
            self._call("nvmlDeviceGetMemoryInfo_v2", device, ctypes.byref(memory))
            rows.append((float(util.gpu), memory.used / 1048576, memory.total / 1048576))
        return rows


def _read_int(path: str) -> int | None:
    try:
        with open(path) as fh:
            return int(fh.read().strip())
    except (OSError, ValueError):
        return None


class SystemStats:
    def __init__(self) -> None:
        self._prev: dict[str, int] = {}
        self._prev_t = 0.0
        self._net_max = 1.0
        self._disk_max = 1.0
        self._nvidia_smi = shutil.which("nvidia-smi")
        try:
            self._nvml = Nvml() if self._nvidia_smi else None
        except (OSError, AttributeError):
            self._nvml = None
        # Anchor the pattern to card nodes. HDMI/DP connectors also expose
        # a device symlink. Order by card number so card10 follows card9.
        cards = [path for path in glob.glob("/sys/class/drm/card[0-9]*")
                 if os.path.basename(path)[4:].isdigit()]
        self._amdgpu = []
        for card in sorted(cards, key=lambda p: int(os.path.basename(p)[4:])):
            device = os.path.join(card, "device")
            if _read_int(os.path.join(device, "gpu_busy_percent")) is not None:
                self._amdgpu.append(device)

    # -- sources -------------------------------------------------------------

    def _cpu(self) -> float:
        try:
            with open("/proc/stat") as fh:
                f = fh.readline().split()[1:]
            idle = int(f[3]) + int(f[4])
            total = sum(int(x) for x in f)
        except OSError:
            return 0.0
        d_idle = idle - self._prev.get("cpu_idle", idle)
        d_tot = total - self._prev.get("cpu_tot", total)
        self._prev["cpu_idle"], self._prev["cpu_tot"] = idle, total
        return max(0.0, min(100.0, (1 - d_idle / d_tot) * 100)) if d_tot > 0 else 0.0

    @staticmethod
    def _ram() -> tuple[float, float]:
        total = avail = 0
        try:
            with open("/proc/meminfo") as fh:
                for line in fh:
                    if line.startswith("MemTotal:"):
                        total = int(line.split()[1])
                    elif line.startswith("MemAvailable:"):
                        avail = int(line.split()[1])
        except OSError:
            pass
        return (total - avail) / 1048576.0, total / 1048576.0

    def _gpus(self) -> list[Gpu]:
        rows = []
        for i, d in enumerate(self._amdgpu):
            used = _read_int(os.path.join(d, "mem_info_vram_used")) or 0
            total = _read_int(os.path.join(d, "mem_info_vram_total")) or 0
            rows.append(Gpu(
                name=f"G{i}",
                util=float(_read_int(os.path.join(d, "gpu_busy_percent")) or 0),
                vram_used=used / 1048576.0,
                vram_total=total / 1048576.0,
            ))
        if self._nvml:
            try:
                for util, used, total in self._nvml.sample():
                    rows.append(Gpu(f"G{len(rows)}", util, used, total))
                return rows
            except (OSError, AttributeError) as e:
                print(f"nvml: {e}, using nvidia-smi", flush=True)
                self._nvml = None
                del rows[len(self._amdgpu):]
        if self._nvidia_smi:
            try:
                out = subprocess.run(
                    [self._nvidia_smi,
                     "--query-gpu=utilization.gpu,memory.used,memory.total",
                     "--format=csv,noheader,nounits"],
                    capture_output=True, text=True, timeout=3,
                )
            except (OSError, subprocess.TimeoutExpired):
                return rows
            for line in out.stdout.strip().splitlines():
                c = line.split(",")
                if len(c) < 3:
                    continue
                try:
                    rows.append(Gpu(
                        name=f"G{len(rows)}",
                        util=float(c[0]),
                        vram_used=float(c[1]),
                        vram_total=float(c[2])))
                except ValueError:
                    continue        # "[N/A]" etc on headless/hung GPUs
        return rows

    def _net(self, dt: float) -> float:
        total = 0
        try:
            with open("/proc/net/dev") as fh:
                for line in fh.readlines()[2:]:
                    if ":" not in line:
                        continue
                    iface, rest = line.split(":", 1)
                    if iface.strip() == "lo":
                        continue
                    f = rest.split()
                    total += int(f[0]) + int(f[8])  # rx + tx bytes
        except OSError:
            return 0.0
        rate = (total - self._prev.get("net", total)) / dt if dt > 0 else 0.0
        self._prev["net"] = total
        return max(0.0, rate)

    def _disk(self, dt: float) -> float:
        sectors = 0
        try:
            with open("/proc/diskstats") as fh:
                lines = [l.split() for l in fh if len(l.split()) >= 14]
        except OSError:
            return 0.0
        for f in lines:
            name = f[2]
            if name.startswith(("loop", "dm-", "md", "sr", "zram", "ram")):
                continue
            # partitions own a "partition" file in sysfs — a name-prefix
            # test misfires on nvme0n10 (startswith nvme0n1)
            if os.path.exists(f"/sys/class/block/{name}/partition"):
                continue
            sectors += int(f[5]) + int(f[9])  # read + write sectors
        rate = (sectors - self._prev.get("disk", sectors)) * 512 / dt if dt > 0 else 0.0
        self._prev["disk"] = sectors
        return max(0.0, rate)

    # -- main -----------------------------------------------------------------

    def sample(self) -> Sample:
        now = time.monotonic()
        dt = now - self._prev_t if self._prev_t else 0.0
        self._prev_t = now
        s = Sample(cpu=self._cpu(), gpus=self._gpus())
        s.ram_used, s.ram_total = self._ram()
        if dt > 0:
            s.net_rate = self._net(dt)
            s.disk_rate = self._disk(dt)
            # decaying peaks keep rate bars scaled
            self._net_max = max(s.net_rate, self._net_max * 0.95, 1024)
            self._disk_max = max(s.disk_rate, self._disk_max * 0.95, 65536)
            s.net_max, s.disk_max = self._net_max, self._disk_max
        return s
