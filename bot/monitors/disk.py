"""Monitor disk: partisi, inode, dan I/O read/write."""

from __future__ import annotations

import asyncio
import os
import threading
import time
from dataclasses import dataclass, field

import psutil

_IO_LOCK = threading.Lock()
_IO_PREV: tuple[float, int, int] | None = None
# Mount pseudo/read-only yang tidak relevan untuk monitoring kapasitas & alert.
# (squashfs snap selalu terbaca 100% penuh sehingga bisa memicu false alert.)
_SKIP_FSTYPES = {"squashfs", "iso9660", "udf", "devtmpfs", "tmpfs", "proc", "sysfs", "cgroup", "cgroup2"}
_SKIP_MOUNT_PREFIXES = ("/snap/", "/var/snap/")


@dataclass(frozen=True)
class PartitionInfo:
    device: str
    mountpoint: str
    fstype: str
    total: int
    used: int
    free: int
    percent: float
    inode_total: int = 0
    inode_used: int = 0
    inode_percent: float | None = None


@dataclass(frozen=True)
class DiskInfo:
    partitions: list[PartitionInfo] = field(default_factory=list)
    read_bytes: int = 0
    write_bytes: int = 0
    read_rate: float | None = None
    write_rate: float | None = None
    io_supported: bool = True

    def max_percent(self) -> float:
        return max((p.percent for p in self.partitions), default=0.0)

    def root_partition(self) -> PartitionInfo | None:
        for part in self.partitions:
            if part.mountpoint == "/":
                return part
        return self.partitions[0] if self.partitions else None


def _inode_info(mountpoint: str) -> tuple[int, int, float | None]:
    try:
        st = os.statvfs(mountpoint)
    except OSError:
        return 0, 0, None
    total = int(st.f_files)
    free = int(st.f_ffree)
    if total <= 0:
        return 0, 0, None
    used = max(0, total - free)
    return total, used, round(used / total * 100.0, 1)


def _io_with_rates() -> tuple[int, int, float | None, float | None, bool]:
    global _IO_PREV
    try:
        counters = psutil.disk_io_counters(perdisk=False)
    except Exception:
        counters = None
    if counters is None:
        return 0, 0, None, None, False
    now = time.monotonic()
    read_bytes = int(counters.read_bytes)
    write_bytes = int(counters.write_bytes)
    read_rate: float | None = None
    write_rate: float | None = None
    with _IO_LOCK:
        prev = _IO_PREV
        _IO_PREV = (now, read_bytes, write_bytes)
    if prev is not None:
        dt = now - prev[0]
        if dt > 0.05:
            read_rate = max(0.0, (read_bytes - prev[1]) / dt)
            write_rate = max(0.0, (write_bytes - prev[2]) / dt)
    return read_bytes, write_bytes, read_rate, write_rate, True


def _collect_disk_sync() -> DiskInfo:
    partitions: list[PartitionInfo] = []
    try:
        parts = psutil.disk_partitions(all=False)
    except Exception:
        parts = []
    for part in parts:
        fstype = (part.fstype or "").lower()
        mountpoint = part.mountpoint or ""
        if not fstype or "cdrom" in part.opts:
            continue
        if fstype in _SKIP_FSTYPES or mountpoint.startswith(_SKIP_MOUNT_PREFIXES):
            continue
        if part.device.startswith("/dev/loop"):
            continue
        try:
            usage = psutil.disk_usage(part.mountpoint)
        except (PermissionError, OSError):
            continue
        if usage.total <= 0:
            continue
        inode_total, inode_used, inode_percent = _inode_info(part.mountpoint)
        partitions.append(
            PartitionInfo(
                device=part.device,
                mountpoint=part.mountpoint,
                fstype=part.fstype,
                total=int(usage.total),
                used=int(usage.used),
                free=int(usage.free),
                percent=float(usage.percent),
                inode_total=inode_total,
                inode_used=inode_used,
                inode_percent=inode_percent,
            )
        )
    read_bytes, write_bytes, read_rate, write_rate, io_supported = _io_with_rates()
    return DiskInfo(
        partitions=partitions,
        read_bytes=read_bytes,
        write_bytes=write_bytes,
        read_rate=read_rate,
        write_rate=write_rate,
        io_supported=io_supported,
    )


async def collect_disk() -> DiskInfo:
    return await asyncio.to_thread(_collect_disk_sync)
