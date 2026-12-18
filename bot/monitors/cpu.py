"""Monitor CPU: persentase total/per core, load average, frekuensi, suhu, top proses."""

from __future__ import annotations

import asyncio
import os
import time
from dataclasses import dataclass, field

import psutil

_TEMP_PRIORITY = ("coretemp", "k10temp", "zenpower", "cpu_thermal", "soc_thermal", "acpitz")


@dataclass(frozen=True)
class ProcInfo:
    pid: int
    name: str
    user: str
    cpu: float
    mem: float
    rss: int = 0


@dataclass(frozen=True)
class CpuInfo:
    percent: float
    per_core: list[float] = field(default_factory=list)
    load: tuple[float, float, float] = (0.0, 0.0, 0.0)
    freq_mhz: float | None = None
    temp_c: float | None = None
    temp_label: str | None = None
    cores: int = 0
    procs: list[ProcInfo] = field(default_factory=list)
    uptime_seconds: float = 0.0


def _read_temp() -> tuple[float | None, str | None]:
    try:
        temps = psutil.sensors_temperatures() or {}
    except Exception:
        return None, None
    if not temps:
        return None, None
    ordered: list[str] = [chip for chip in _TEMP_PRIORITY if chip in temps]
    ordered += [chip for chip in temps if chip not in ordered]
    for chip in ordered:
        for entry in temps.get(chip, []):
            current = getattr(entry, "current", None)
            if current is not None:
                label = getattr(entry, "label", "") or chip
                return float(current), f"{chip}:{label}" if label != chip else chip
    return None, None


def _read_freq() -> float | None:
    try:
        freq = psutil.cpu_freq()
    except Exception:
        return None
    if freq is None:
        return None
    if freq.current and freq.current > 0:
        return float(freq.current)
    if freq.max and freq.max > 0:
        return float(freq.max)
    return None


def _read_load() -> tuple[float, float, float]:
    try:
        one, five, fifteen = os.getloadavg()
        return float(one), float(five), float(fifteen)
    except OSError:
        return 0.0, 0.0, 0.0


def _scan_procs(top_n: int, prime_cpu: bool, sample_seconds: float = 0.25) -> list[ProcInfo]:
    if top_n <= 0:
        return []
    if prime_cpu:
        for proc in psutil.process_iter(["pid"]):
            try:
                proc.cpu_percent(None)
            except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
                continue
        time.sleep(sample_seconds)
    procs: list[ProcInfo] = []
    for proc in psutil.process_iter(
        ["pid", "name", "username", "cpu_percent", "memory_percent", "memory_info"]
    ):
        try:
            info = proc.info
            mem_info = info.get("memory_info")
            procs.append(
                ProcInfo(
                    pid=int(info["pid"]),
                    name=str(info.get("name") or "?"),
                    user=str(info.get("username") or "?"),
                    cpu=float(info.get("cpu_percent") or 0.0),
                    mem=float(info.get("memory_percent") or 0.0),
                    rss=int(mem_info.rss) if mem_info is not None else 0,
                )
            )
        except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
            continue
    return procs


def _collect_cpu_sync(top_n: int) -> CpuInfo:
    psutil.cpu_percent(interval=None)
    per_core = [float(x) for x in psutil.cpu_percent(interval=0.35, percpu=True)]
    if per_core:
        total = sum(per_core) / len(per_core)
    else:
        total = float(psutil.cpu_percent(interval=None))
    procs: list[ProcInfo] = []
    if top_n > 0:
        procs = _scan_procs(top_n=0, prime_cpu=True, sample_seconds=0.25)
        procs.sort(key=lambda p: (p.cpu, p.mem), reverse=True)
        procs = procs[:top_n]
    temp, temp_label = _read_temp()
    try:
        cores = int(psutil.cpu_count(logical=True) or len(per_core) or 1)
    except Exception:
        cores = len(per_core) or 1
    try:
        uptime = max(0.0, time.time() - psutil.boot_time())
    except Exception:
        uptime = 0.0
    return CpuInfo(
        percent=max(0.0, min(100.0, total)),
        per_core=[max(0.0, min(100.0, c)) for c in per_core],
        load=_read_load(),
        freq_mhz=_read_freq(),
        temp_c=temp,
        temp_label=temp_label,
        cores=cores,
        procs=procs,
        uptime_seconds=uptime,
    )


async def collect_cpu(top_n: int = 5) -> CpuInfo:
    """Kumpulkan info CPU. Panggilan blocking dijalankan di thread."""
    return await asyncio.to_thread(_collect_cpu_sync, top_n)


def _quick_sample_sync() -> tuple[float, float | None]:
    percent = float(psutil.cpu_percent(interval=0.25))
    temp, _ = _read_temp()
    return max(0.0, min(100.0, percent)), temp


async def quick_sample() -> tuple[float, float | None]:
    """Sampel cepat (CPU% dan suhu) untuk kolektor metrik dan alert."""
    return await asyncio.to_thread(_quick_sample_sync)


async def read_temperature() -> tuple[float | None, str | None]:
    return await asyncio.to_thread(_read_temp)


async def read_load() -> tuple[float, float, float]:
    return await asyncio.to_thread(_read_load)
