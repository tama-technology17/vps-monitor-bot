"""Monitor jaringan: kecepatan realtime, total traffic, koneksi aktif, port listening."""

from __future__ import annotations

import asyncio
import socket
import time
from dataclasses import dataclass, field

import psutil

_PID_NAMES: dict[int, str] = {}


@dataclass(frozen=True)
class ListeningPort:
    proto: str
    local: str
    pid: int | None = None
    process: str = ""


@dataclass(frozen=True)
class NetworkInfo:
    bytes_sent: int
    bytes_recv: int
    up_rate: float
    down_rate: float
    active_conns: int = 0
    listening: list[ListeningPort] = field(default_factory=list)
    connections_ok: bool = True


def _pid_name(pid: int | None) -> str:
    if pid is None:
        return ""
    cached = _PID_NAMES.get(pid)
    if cached is not None:
        return cached
    try:
        name = psutil.Process(pid).name()
    except Exception:
        name = "?"
    if len(_PID_NAMES) > 500:
        _PID_NAMES.clear()
    _PID_NAMES[pid] = name
    return name


def _fmt_addr(addr: tuple | list | None) -> str:
    if not addr:
        return ""
    ip, port = str(addr[0]), addr[1]
    if ":" in ip:
        return f"[{ip}]:{port}"
    return f"{ip}:{port}"


def _collect_network_sync(sample_seconds: float) -> NetworkInfo:
    first = psutil.net_io_counters()
    t1 = time.monotonic()
    time.sleep(max(0.1, sample_seconds))
    second = psutil.net_io_counters()
    t2 = time.monotonic()
    dt = max(0.001, t2 - t1)
    up_rate = max(0.0, (second.bytes_sent - first.bytes_sent) / dt)
    down_rate = max(0.0, (second.bytes_recv - first.bytes_recv) / dt)

    active_conns = 0
    listening: list[ListeningPort] = []
    connections_ok = True
    try:
        conns = psutil.net_connections(kind="inet")
    except (PermissionError, psutil.AccessDenied, OSError):
        conns = None
        connections_ok = False
    if conns is not None:
        for conn in conns:
            if conn.status == psutil.CONN_LISTEN:
                proto = "tcp" if conn.type == socket.SOCK_STREAM else "udp"
                listening.append(
                    ListeningPort(
                        proto=proto,
                        local=_fmt_addr(conn.laddr),
                        pid=conn.pid,
                        process=_pid_name(conn.pid),
                    )
                )
            elif conn.status == psutil.CONN_ESTABLISHED:
                active_conns += 1
    listening.sort(key=lambda p: (p.proto, _port_of(p.local), p.local))
    return NetworkInfo(
        bytes_sent=int(second.bytes_sent),
        bytes_recv=int(second.bytes_recv),
        up_rate=up_rate,
        down_rate=down_rate,
        active_conns=active_conns,
        listening=listening[:50],
        connections_ok=connections_ok,
    )


def _port_of(local: str) -> int:
    try:
        return int(local.rsplit(":", 1)[1])
    except (IndexError, ValueError):
        return 0


async def collect_network(sample_seconds: float = 1.0) -> NetworkInfo:
    return await asyncio.to_thread(_collect_network_sync, sample_seconds)


def read_counters() -> tuple[int, int]:
    """Total byte terkirim & diterima saat ini (untuk diff kolektor metrik)."""
    counters = psutil.net_io_counters()
    return int(counters.bytes_sent), int(counters.bytes_recv)
