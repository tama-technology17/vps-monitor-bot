"""Monitor RAM dan Swap beserta top proses pemakai memori."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field

import psutil

from bot.monitors.cpu import ProcInfo


@dataclass(frozen=True)
class MemoryInfo:
    total: int
    available: int
    used: int
    free: int
    cached: int
    buffers: int
    percent: float
    swap_total: int = 0
    swap_used: int = 0
    swap_free: int = 0
    swap_percent: float = 0.0
    top_procs: list[ProcInfo] = field(default_factory=list)


def _top_memory_procs(top_n: int) -> list[ProcInfo]:
    if top_n <= 0:
        return []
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
    procs.sort(key=lambda p: (p.rss, p.mem), reverse=True)
    return procs[:top_n]


def _collect_memory_sync(top_n: int) -> MemoryInfo:
    vm = psutil.virtual_memory()
    sw = psutil.swap_memory()
    cached = int(getattr(vm, "cached", 0) or 0)
    buffers = int(getattr(vm, "buffers", 0) or 0)
    return MemoryInfo(
        total=int(vm.total),
        available=int(vm.available),
        used=int(vm.used),
        free=int(vm.free),
        cached=cached,
        buffers=buffers,
        percent=float(vm.percent),
        swap_total=int(sw.total),
        swap_used=int(sw.used),
        swap_free=int(sw.free),
        swap_percent=float(sw.percent),
        top_procs=_top_memory_procs(top_n),
    )


async def collect_memory(top_n: int = 5) -> MemoryInfo:
    return await asyncio.to_thread(_collect_memory_sync, top_n)


def _quick_sample_sync() -> tuple[float, float, float]:
    vm = psutil.virtual_memory()
    sw = psutil.swap_memory()
    return float(vm.percent), float(sw.percent), float(vm.used)


async def quick_sample() -> tuple[float, float, float]:
    """(ram%, swap%, ram_used_bytes) untuk kolektor metrik."""
    return await asyncio.to_thread(_quick_sample_sync)
