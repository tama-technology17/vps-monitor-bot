"""Tool read-only untuk AI + snapshot data VPS nyata yang disuntikkan ke prompt."""

from __future__ import annotations

import asyncio
import logging
import socket
import time
from typing import TYPE_CHECKING, Any

from bot.config import Settings
from bot.monitors import cpu as cpu_mon
from bot.monitors import disk as disk_mon
from bot.monitors import docker as docker_mon
from bot.monitors import memory as memory_mon
from bot.monitors import network as net_mon
from bot.monitors import security as sec_mon
from bot.monitors import services as svc_mon
from bot.monitors import uptime as uptime_mon
from bot.monitors.cpu import ProcInfo
from bot.monitors.services import ServiceError
from bot.utils.formatting import fmt_bytes, fmt_dt, fmt_duration, fmt_percent, redact, truncate

if TYPE_CHECKING:  # pragma: no cover
    from bot.state import AppState

logger = logging.getLogger(__name__)


def _fn(name: str, description: str, properties: dict[str, Any] | None = None, required: list[str] | None = None) -> dict[str, Any]:
    parameters: dict[str, Any] = {"type": "object", "properties": properties or {}}
    if required:
        parameters["required"] = required
    return {"type": "function", "function": {"name": name, "description": description, "parameters": parameters}}


def build_tool_schemas(settings: Settings) -> list[dict[str, Any]]:
    """Definisi tool OpenAI-style. Hanya tool read-only yang sesuai whitelist."""
    tools: list[dict[str, Any]] = [
        _fn("get_vps_status", "Ringkasan kondisi VPS: CPU, RAM, swap, disk, load average, suhu, uptime."),
        _fn("get_cpu_info", "Detail CPU: persentase total & per core, load average, frekuensi, suhu, top 5 proses."),
        _fn("get_memory_info", "Detail RAM & swap (terpakai, tersedia, cache, buffer) dan top 5 proses pemakai RAM."),
        _fn("get_disk_info", "Detail partisi disk (kapasitas, terpakai, inode) dan I/O read/write."),
        _fn("get_network_info", "Kecepatan upload/download (sampel 1 detik), total traffic, koneksi aktif, port listening."),
        _fn("get_services", "Status semua service systemd yang dipantau."),
        _fn("get_security_info", "Login SSH terakhir, percobaan login gagal, dan user yang sedang login."),
        _fn("get_uptime_status", "Cek langsung semua website/URL target: status code, response time, sisa hari SSL."),
        _fn(
            "get_metric_history",
            "Riwayat metrik dari SQLite: rata-rata, puncak, terendah, jumlah sampel.",
            {
                "hours": {"type": "integer", "minimum": 1, "maximum": 168, "description": "Berapa jam ke belakang (1-168). Default 24."},
                "metric": {"type": "string", "enum": ["cpu", "ram", "disk"], "description": "Metrik yang ditanyakan. Default cpu."},
            },
        ),
    ]
    if settings.monitored_services:
        tools.append(
            _fn(
                "get_service_logs",
                "Ambil log journalctl terakhir dari service yang dipantau (read-only).",
                {
                    "name": {"type": "string", "enum": list(settings.monitored_services), "description": "Nama service."},
                    "lines": {"type": "integer", "minimum": 1, "maximum": settings.ai_log_max_lines, "description": "Jumlah baris log."},
                },
                ["name"],
            )
        )
    if settings.monitored_containers:
        tools.append(_fn("get_docker_containers", "Status, uptime, dan statistik CPU/RAM semua container Docker yang dipantau."))
        tools.append(
            _fn(
                "get_container_logs",
                "Ambil log terakhir dari container Docker yang dipantau (read-only).",
                {
                    "name": {"type": "string", "enum": list(settings.monitored_containers), "description": "Nama container."},
                    "lines": {"type": "integer", "minimum": 1, "maximum": settings.ai_log_max_lines, "description": "Jumlah baris log."},
                },
                ["name"],
            )
        )
    return tools


def _proc_lines(procs: list[ProcInfo]) -> str:
    if not procs:
        return "  (tidak ada data proses)"
    lines = []
    for p in procs:
        lines.append(f"  PID {p.pid} {p.name} — CPU {p.cpu:.1f}% · RAM {p.mem:.1f}%")
    return "\n".join(lines)


class ToolExecutor:
    """Menjalankan tool read-only berdasarkan nama yang diminta model AI."""

    def __init__(self, state: "AppState") -> None:
        self.state = state

    async def execute(self, name: str, args: dict[str, Any] | None = None) -> str:
        handler = getattr(self, f"_tool_{name}", None)
        if handler is None or name.startswith("_"):
            return f"Tool tidak dikenal: {name}"
        try:
            output = await handler(args or {})
        except ServiceError as exc:
            output = f"Data tidak tersedia: {redact(str(exc))[:200]}"
        except docker_mon.DockerUnavailable as exc:
            output = f"Docker tidak dapat dihubungi: {redact(str(exc))[:200]}"
        except Exception as exc:  # pragma: no cover - jaring pengaman
            logger.warning("Tool %s gagal: %s", name, exc, exc_info=True)
            output = f"Tool {name} gagal: {type(exc).__name__}: {redact(str(exc))[:160]}"
        return truncate(str(output), 3500)

    # ---------- implementasi tool ----------

    async def _tool_get_vps_status(self, args: dict[str, Any]) -> str:
        hostname = socket.gethostname()
        cpu_info, mem, disk = await asyncio.gather(
            cpu_mon.collect_cpu(top_n=0), memory_mon.collect_memory(top_n=0), disk_mon.collect_disk()
        )
        root = disk.root_partition()
        lines = [
            f"Host: {hostname}",
            f"Uptime: {fmt_duration(cpu_info.uptime_seconds)}",
            f"CPU: {fmt_percent(cpu_info.percent)} | Load: {cpu_info.load[0]:.2f} / {cpu_info.load[1]:.2f} / {cpu_info.load[2]:.2f} | Core: {cpu_info.cores}",
            f"Suhu CPU: {f'{cpu_info.temp_c:.1f}°C' if cpu_info.temp_c is not None else 'tidak tersedia'}",
            f"RAM: {fmt_percent(mem.percent)} ({fmt_bytes(mem.used)} / {fmt_bytes(mem.total)}) | Swap: {fmt_percent(mem.swap_percent)} ({fmt_bytes(mem.swap_used)} / {fmt_bytes(mem.swap_total)})",
        ]
        if root is not None:
            lines.append(
                f"Disk {root.mountpoint}: {fmt_percent(root.percent)} ({fmt_bytes(root.used)} / {fmt_bytes(root.total)})"
            )
        if len(disk.partitions) > 1:
            for part in disk.partitions:
                if part.mountpoint != (root.mountpoint if root else "/"):
                    lines.append(f"Disk {part.mountpoint}: {fmt_percent(part.percent)} ({fmt_bytes(part.used)} / {fmt_bytes(part.total)})")
        return "\n".join(lines)

    async def _tool_get_cpu_info(self, args: dict[str, Any]) -> str:
        info = await cpu_mon.collect_cpu(top_n=5)
        per_core = ", ".join(f"C{i}={v:.0f}%" for i, v in enumerate(info.per_core[:32]))
        if len(info.per_core) > 32:
            per_core += ", ..."
        lines = [
            f"CPU total: {fmt_percent(info.percent)}",
            f"Load average (1/5/15 mnt): {info.load[0]:.2f} / {info.load[1]:.2f} / {info.load[2]:.2f}",
            f"Core: {info.cores} | Frekuensi: {f'{info.freq_mhz:.0f} MHz' if info.freq_mhz else 'tidak tersedia'}",
            f"Suhu: {f'{info.temp_c:.1f}°C ({info.temp_label})' if info.temp_c is not None else 'tidak tersedia'}",
            f"Per core: {per_core or 'tidak tersedia'}",
            "Top 5 proses (CPU):",
            _proc_lines(info.procs),
        ]
        return "\n".join(lines)

    async def _tool_get_memory_info(self, args: dict[str, Any]) -> str:
        m = await memory_mon.collect_memory(top_n=5)
        lines = [
            f"RAM: {fmt_percent(m.percent)} — terpakai {fmt_bytes(m.used)} / total {fmt_bytes(m.total)}",
            f"Tersedia: {fmt_bytes(m.available)} | Free: {fmt_bytes(m.free)} | Cache: {fmt_bytes(m.cached)} | Buffer: {fmt_bytes(m.buffers)}",
            f"Swap: {fmt_percent(m.swap_percent)} — terpakai {fmt_bytes(m.swap_used)} / total {fmt_bytes(m.swap_total)}",
            "Top 5 proses (RAM):",
        ]
        if not m.top_procs:
            lines.append("  (tidak ada data proses)")
        for p in m.top_procs:
            lines.append(f"  PID {p.pid} {p.name} — RSS {fmt_bytes(p.rss)} · RAM {p.mem:.1f}% · CPU {p.cpu:.1f}%")
        return "\n".join(lines)

    async def _tool_get_disk_info(self, args: dict[str, Any]) -> str:
        d = await disk_mon.collect_disk()
        lines: list[str] = []
        for part in d.partitions:  # type: ignore[attr-defined]
            inode = f"{part.inode_percent:.1f}%" if part.inode_percent is not None else "n/a"
            lines.append(
                f"{part.mountpoint} ({part.device}, {part.fstype}): {fmt_percent(part.percent)} — "
                f"{fmt_bytes(part.used)} / {fmt_bytes(part.total)}, sisa {fmt_bytes(part.free)}, inode {inode}"
            )
        if not lines:
            lines.append("Tidak ada partisi yang terbaca.")
        if d.io_supported:
            lines.append(
                f"I/O total: baca {fmt_bytes(d.read_bytes)} · tulis {fmt_bytes(d.write_bytes)} | "
                f"kecepatan: baca {fmt_bytes(d.read_rate) + '/s' if d.read_rate is not None else 'n/a'} · "
                f"tulis {fmt_bytes(d.write_rate) + '/s' if d.write_rate is not None else 'n/a'}"
            )
        else:
            lines.append("Statistik I/O disk tidak tersedia.")
        return "\n".join(lines)

    async def _tool_get_network_info(self, args: dict[str, Any]) -> str:
        n = await net_mon.collect_network(sample_seconds=0.8)
        lines = [
            f"Upload: {fmt_bytes(n.up_rate)}/s | Download: {fmt_bytes(n.down_rate)}/s",
            f"Total terkirim: {fmt_bytes(n.bytes_sent)} | Total diterima: {fmt_bytes(n.bytes_recv)}",
        ]
        if n.connections_ok:
            lines.append(f"Koneksi aktif (ESTABLISHED): {n.active_conns} | Port listening: {len(n.listening)}")
            listen = ", ".join(f"{p.proto}/{p.local}" + (f" ({p.process})" if p.process else "") for p in n.listening[:25])
            lines.append(f"Port listening: {listen or 'tidak ada'}")
        else:
            lines.append("Daftar koneksi dan port listening tidak dapat dibaca (perlu akses root).")
        return "\n".join(lines)

    async def _tool_get_services(self, args: dict[str, Any]) -> str:
        settings = self.state.settings
        if not settings.monitored_services:
            return "Tidak ada service yang dipantau (MONITORED_SERVICES kosong)."
        statuses = await svc_mon.list_services(settings.monitored_services)
        lines = []
        for s in statuses:
            ctl = "bisa dikontrol" if s.name in settings.controllable_services else "hanya dipantau"
            lines.append(
                f"{s.name}: {s.active}/{s.sub or '-'} (load={s.load_state or '-'}, enabled={s.unit_file_state or '-'}) "
                f"mem={fmt_bytes(s.memory) if s.memory else 'n/a'} pid={s.main_pid or '-'} [{ctl}]"
            )
        return "\n".join(lines)

    async def _tool_get_service_logs(self, args: dict[str, Any]) -> str:
        settings = self.state.settings
        name = str(args.get("name") or "")
        if name not in settings.monitored_services:
            return f"Service {name!r} tidak ada di daftar pantauan."
        try:
            lines = int(args.get("lines") or 40)
        except (TypeError, ValueError):
            lines = 40
        lines = max(1, min(lines, settings.ai_log_max_lines))
        log_text = await svc_mon.get_service_logs(name, lines=lines)
        return f"Log service {name} ({lines} baris terakhir):\n{log_text or '(kosong)'}"

    async def _tool_get_docker_containers(self, args: dict[str, Any]) -> str:
        settings = self.state.settings
        if not settings.monitored_containers:
            return "Tidak ada container yang dipantau (MONITORED_CONTAINERS kosong)."
        containers = await docker_mon.list_containers(settings.monitored_containers, settings.docker_host)
        stats_results = await asyncio.gather(
            *(
                docker_mon.get_container_stats(c.name, settings.docker_host)
                for c in containers
                if c.is_running
            ),
            return_exceptions=True,
        )
        stats_by_name: dict[str, docker_mon.ContainerStats] = {}
        running_names = [c.name for c in containers if c.is_running]
        for name, result in zip(running_names, stats_results):
            if isinstance(result, docker_mon.ContainerStats):
                stats_by_name[name] = result
        lines = []
        for c in containers:
            ctl = "bisa dikontrol" if c.name in settings.controllable_containers else "hanya dipantau"
            if not c.found:
                lines.append(f"{c.name}: TIDAK DITEMUKAN [{ctl}]")
                continue
            extra = ""
            st = stats_by_name.get(c.name)
            if st is not None:
                extra = f" | CPU {st.cpu_percent:.1f}% · RAM {fmt_bytes(st.mem_usage)} ({st.mem_percent:.1f}%)"
            uptime = f" · uptime {fmt_duration(c.uptime_seconds)}" if c.uptime_seconds is not None else ""
            lines.append(f"{c.name}: {c.state} (image {c.image}{uptime}){extra} [{ctl}]")
        return "\n".join(lines)

    async def _tool_get_container_logs(self, args: dict[str, Any]) -> str:
        settings = self.state.settings
        name = str(args.get("name") or "")
        if name not in settings.monitored_containers:
            return f"Container {name!r} tidak ada di daftar pantauan."
        try:
            lines = int(args.get("lines") or 40)
        except (TypeError, ValueError):
            lines = 40
        lines = max(1, min(lines, settings.ai_log_max_lines))
        log_text = await docker_mon.get_container_logs(name, tail=lines, host=settings.docker_host)
        return f"Log container {name} ({lines} baris terakhir):\n{log_text or '(kosong)'}"

    async def _tool_get_security_info(self, args: dict[str, Any]) -> str:
        info = await sec_mon.collect_security()
        parts = [
            "Login terakhir:\n" + ("\n".join(f"  {line}" for line in info.last_logins) or "  (tidak ada data)"),
            f"Percobaan login gagal ({info.failed_source or 'tidak diketahui'}):\n"
            + ("\n".join(f"  {line}" for line in info.failed_logins) or "  (tidak ada data)"),
            "User sedang login:\n" + ("\n".join(f"  {line}" for line in info.current_users) or "  (tidak ada)"),
        ]
        if info.notes:
            parts.append("Catatan: " + " ".join(info.notes))
        return "\n".join(parts)

    async def _tool_get_uptime_status(self, args: dict[str, Any]) -> str:
        targets = self.state.settings.uptime_targets
        if not targets:
            return "Tidak ada target uptime (UPTIME_TARGETS kosong)."
        results = await uptime_mon.check_targets(targets)
        lines = []
        for r in results:
            if r.ok:
                ssl_part = f", SSL {r.ssl_days} hari" if r.ssl_days is not None else ""
                lines.append(f"{r.url}: OK — HTTP {r.status_code}, {r.response_ms:.0f} ms{ssl_part}")
            else:
                lines.append(f"{r.url}: DOWN — {r.error or 'gagal'}")
        return "\n".join(lines)

    async def _tool_get_metric_history(self, args: dict[str, Any]) -> str:
        try:
            hours = int(args.get("hours") or 24)
        except (TypeError, ValueError):
            hours = 24
        hours = max(1, min(hours, 168))
        metric = str(args.get("metric") or "cpu")
        if metric not in ("cpu", "ram", "disk"):
            metric = "cpu"
        since = time.time() - hours * 3600
        summary = await self.state.db.get_metric_summary(since)
        rows = await self.state.db.get_metrics_since(since)
        if not rows:
            return f"Belum ada riwayat metrik untuk {hours} jam terakhir (kolektor berjalan tiap menit)."
        values = [float(r[metric]) for r in rows if r.get(metric) is not None]
        if not values:
            return f"Tidak ada nilai {metric} pada {hours} jam terakhir."
        temp_part = f"{summary['max_temp']:.1f}°C" if summary["max_temp"] is not None else "n/a"
        return (
            f"Riwayat {hours} jam terakhir — {len(rows)} sampel:\n"
            f"CPU: rata-rata {summary['avg_cpu']:.1f}%, puncak {summary['max_cpu']:.1f}%\n"
            f"RAM: rata-rata {summary['avg_ram']:.1f}%, puncak {summary['max_ram']:.1f}%\n"
            f"Disk maksimum: {summary['max_disk']:.1f}% | Suhu maksimum: {temp_part}\n"
            f"{metric.upper()} pada jendela ini: min {min(values):.1f}%, rata-rata {sum(values) / len(values):.1f}%, maks {max(values):.1f}%"
        )


async def _maybe_await(value: Any) -> Any:
    return value


async def build_snapshot_context(state: "AppState") -> str:
    """Ringkasan real-time (teks polos) yang selalu disertakan ke prompt AI.

    Dengan begitu AI tetap menjawab berdasarkan data nyata meskipun model/provider
    tidak mendukung native tool calling.
    """
    settings = state.settings
    tz = await state.tz()
    hostname = socket.gethostname()
    docker_coro = (
        docker_mon.list_containers(settings.monitored_containers, settings.docker_host)
        if settings.monitored_containers
        else _maybe_await([])
    )
    uptime_coro = state.db.get_latest_uptime() if settings.uptime_targets else _maybe_await([])
    results = await asyncio.gather(
        cpu_mon.quick_sample(),
        memory_mon.quick_sample(),
        disk_mon.collect_disk(),
        svc_mon.list_services(settings.monitored_services),
        docker_coro,
        uptime_coro,
        cpu_mon.read_load(),
        return_exceptions=True,
    )
    cpu_res, mem_res, disk_res, svc_res, docker_res, uptime_res, load_res = results

    lines = [
        f"Waktu: {fmt_dt(time.time(), tz, '%d-%m-%Y %H:%M')} ({tz.key if hasattr(tz, 'key') else settings.timezone})",
        f"Host: {hostname}",
    ]
    if isinstance(cpu_res, tuple):
        temp = f"{cpu_res[1]:.1f}°C" if cpu_res[1] is not None else "n/a"
        load = (
            f"{load_res[0]:.2f}/{load_res[1]:.2f}/{load_res[2]:.2f}"
            if isinstance(load_res, tuple)
            else "n/a"
        )
        lines.append(f"CPU: {cpu_res[0]:.1f}% | Load: {load} | Suhu: {temp}")
    else:
        lines.append("CPU: tidak tersedia")
    if isinstance(mem_res, tuple):
        lines.append(f"RAM: {mem_res[0]:.1f}% (terpakai {fmt_bytes(mem_res[2])}) | Swap: {mem_res[1]:.1f}%")
    else:
        lines.append("RAM: tidak tersedia")
    if isinstance(disk_res, disk_mon.DiskInfo) and disk_res.partitions:
        parts = ", ".join(f"{p.mountpoint}={p.percent:.1f}%" for p in disk_res.partitions[:4])
        lines.append(f"Disk: {parts}")
    else:
        lines.append("Disk: tidak tersedia")

    if settings.monitored_services:
        if isinstance(svc_res, list):
            lines.append(
                "Service: " + ", ".join(f"{s.name}={s.active}/{s.sub or '-'}" for s in svc_res)
            )
        else:
            lines.append("Service: tidak tersedia")
    if settings.monitored_containers:
        if isinstance(docker_res, list):
            parts = []
            for c in docker_res:
                if not c.found:
                    parts.append(f"{c.name}=tidak ditemukan")
                else:
                    up = f" ({fmt_duration(c.uptime_seconds)})" if c.uptime_seconds is not None else ""
                    parts.append(f"{c.name}={c.state}{up}")
            lines.append("Container: " + ", ".join(parts))
        else:
            lines.append("Container: Docker tidak dapat dihubungi")
    if settings.uptime_targets:
        if isinstance(uptime_res, list) and uptime_res:
            parts = []
            for row in uptime_res:
                status = "OK" if row.get("ok") else "DOWN"
                code = row.get("status_code") or "-"
                ms = f"{row['response_ms']:.0f}ms" if row.get("response_ms") is not None else "-"
                ssl = f", SSL {row['ssl_days']} hari" if row.get("ssl_days") is not None else ""
                parts.append(f"{row['target']}={status} ({code}, {ms}{ssl})")
            lines.append("Uptime terakhir: " + "; ".join(parts))
        else:
            lines.append("Uptime: belum ada hasil pengecekan")
    return "\n".join(lines)
