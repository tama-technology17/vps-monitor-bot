"""Renderer murni: dataclass monitor -> teks HTML siap kirim Telegram."""

from __future__ import annotations

from typing import Sequence
from zoneinfo import ZoneInfo

from bot.monitors.cpu import CpuInfo
from bot.monitors.disk import DiskInfo
from bot.monitors.docker import ContainerInfo, ContainerStats, DockerDisk, DockerImage
from bot.monitors.memory import MemoryInfo
from bot.monitors.network import NetworkInfo
from bot.monitors.security import SecurityInfo
from bot.monitors.sensors import SensorInfo
from bot.monitors.services import ServiceStatus
from bot.monitors.uptime import UptimeResult
from bot.utils.formatting import (
    esc,
    fmt_bytes,
    fmt_duration,
    fmt_percent,
    fmt_speed,
    footer,
    level_emoji,
    make_table,
    progress_bar,
    temp_emoji,
    truncate,
)


def _bar_line(emoji: str, label: str, percent: float, detail: str) -> str:
    return f"{emoji} <b>{label}</b> <code>{progress_bar(percent)}</code> {percent:.1f}%{detail}"


def _proc_table(procs: list, value_header: str, value_key: str) -> str:
    if not procs:
        return "<pre>(tidak ada data proses)</pre>"
    rows = []
    for p in procs:
        value = p.rss if value_key == "rss" else (p.cpu if value_key == "cpu" else p.mem)
        if value_key == "rss":
            value_text = fmt_bytes(value)
        else:
            value_text = f"{value:.1f}%"
        rows.append([p.pid, p.name, value_text, f"{p.mem:.1f}%"])
    table = make_table(["PID", "NAMA", value_header, "MEM%"], rows)
    return f"<pre>{esc(table)}</pre>"


# ---------- dashboard ----------

def render_dashboard(*, cpu: CpuInfo, mem: MemoryInfo, disk: DiskInfo, hostname: str, tz: ZoneInfo) -> str:
    root = disk.root_partition()
    disk_pct = root.percent if root is not None else 0.0
    disk_mount = root.mountpoint if root is not None else "-"
    disk_detail = (
        f" ({fmt_bytes(root.used)} / {fmt_bytes(root.total)}) di <code>{esc(disk_mount)}</code>"
        if root is not None
        else ""
    )
    temp_line = (
        f"{temp_emoji(cpu.temp_c)} Suhu CPU: {cpu.temp_c:.1f}°C"
        if cpu.temp_c is not None
        else "⚪ Suhu CPU: tidak tersedia"
    )
    lines = [
        "📊 <b>Dashboard VPS</b>",
        f"🖥️ Host: <code>{esc(hostname)}</code> · {cpu.cores} core",
        "",
        _bar_line(level_emoji(cpu.percent), "CPU ", cpu.percent, ""),
        f"   Load average: <code>{cpu.load[0]:.2f} / {cpu.load[1]:.2f} / {cpu.load[2]:.2f}</code> · {temp_line}",
        _bar_line(level_emoji(mem.percent), "RAM ", mem.percent, f" ({fmt_bytes(mem.used)} / {fmt_bytes(mem.total)})"),
        _bar_line(level_emoji(mem.swap_percent), "Swap", mem.swap_percent, f" ({fmt_bytes(mem.swap_used)} / {fmt_bytes(mem.swap_total)})"),
        _bar_line(level_emoji(disk_pct), "Disk", disk_pct, disk_detail),
        "",
        f"⏱️ Uptime: {fmt_duration(cpu.uptime_seconds)}",
        "",
        footer(tz),
    ]
    return "\n".join(lines)


# ---------- CPU ----------

def render_cpu(info: CpuInfo, tz: ZoneInfo) -> str:
    lines = [
        "🖥️ <b>Detail CPU</b>",
        _bar_line(level_emoji(info.percent), "Total", info.percent, ""),
        f"📈 Load average: <code>{info.load[0]:.2f} / {info.load[1]:.2f} / {info.load[2]:.2f}</code> (1 / 5 / 15 menit)",
        f"⚙️ Core: {info.cores} · Frekuensi: {f'{info.freq_mhz:.0f} MHz' if info.freq_mhz else 'tidak tersedia'}",
    ]
    if info.temp_c is not None:
        lines.append(f"{temp_emoji(info.temp_c)} Suhu: {info.temp_c:.1f}°C <i>({esc(info.temp_label or '-')})</i>")
    else:
        lines.append("⚪ Suhu: tidak tersedia")
    lines.append("")
    if info.per_core:
        per_core_lines = []
        for idx, value in enumerate(info.per_core[:16]):
            per_core_lines.append(f"C{idx:<2} {progress_bar(value)} {value:5.1f}%")
        if len(info.per_core) > 16:
            per_core_lines.append(f"… dan {len(info.per_core) - 16} core lainnya")
        lines.append("🧩 <b>Per core</b>")
        lines.append(f"<pre>{esc(chr(10).join(per_core_lines))}</pre>")
    lines.append("")
    lines.append("🔥 <b>Top 5 proses (CPU)</b>")
    lines.append(_proc_table(info.procs, "CPU%", "cpu"))
    lines.append("")
    lines.append(footer(tz))
    return "\n".join(lines)


# ---------- RAM & Swap ----------

def render_memory(info: MemoryInfo, tz: ZoneInfo) -> str:
    lines = [
        "🧠 <b>RAM &amp; Swap</b>",
        _bar_line(level_emoji(info.percent), "RAM ", info.percent, f" · {fmt_bytes(info.used)} / {fmt_bytes(info.total)}"),
        f"• Tersedia: {fmt_bytes(info.available)} · Free: {fmt_bytes(info.free)}",
        f"• Cache: {fmt_bytes(info.cached)} · Buffer: {fmt_bytes(info.buffers)}",
        "",
        _bar_line(level_emoji(info.swap_percent), "Swap", info.swap_percent, f" · {fmt_bytes(info.swap_used)} / {fmt_bytes(info.swap_total)}"),
        f"• Free swap: {fmt_bytes(info.swap_free)}",
        "",
        "🐘 <b>Top 5 proses (RAM)</b>",
        _proc_table(info.top_procs, "RSS", "rss"),
        "",
        footer(tz),
    ]
    return "\n".join(lines)


# ---------- Disk ----------

def render_disk(info: DiskInfo, tz: ZoneInfo) -> str:
    lines = ["💾 <b>Detail Disk</b>", ""]
    if not info.partitions:
        lines.append("<i>Tidak ada partisi disk yang terbaca.</i>")
    for part in info.partitions[:10]:
        lines.append(f"📁 <b>{esc(part.mountpoint)}</b> <i>({esc(part.device)}, {esc(part.fstype)})</i>")
        lines.append(_bar_line(level_emoji(part.percent), "Pakai", part.percent, ""))
        lines.append(
            f"• {fmt_bytes(part.used)} / {fmt_bytes(part.total)} · sisa {fmt_bytes(part.free)}"
        )
        if part.inode_percent is not None:
            ino_emoji = level_emoji(part.inode_percent, 80, 95)
            lines.append(
                f"• {ino_emoji} Inode: {part.inode_percent:.1f}% ({part.inode_used:,} / {part.inode_total:,})".replace(",", ".")
            )
        lines.append("")
    if len(info.partitions) > 10:
        lines.append(f"<i>… dan {len(info.partitions) - 10} partisi lainnya.</i>")
        lines.append("")
    if info.io_supported:
        lines.append("🔁 <b>I/O Disk</b>")
        lines.append(f"• Total: baca {fmt_bytes(info.read_bytes)} · tulis {fmt_bytes(info.write_bytes)}")
        lines.append(f"• Kecepatan: baca {fmt_speed(info.read_rate)} · tulis {fmt_speed(info.write_rate)}")
    else:
        lines.append("🔁 <b>I/O Disk</b>: tidak tersedia")
    lines.append("")
    lines.append(footer(tz))
    return "\n".join(lines)


# ---------- Network ----------

def render_network(info: NetworkInfo, tz: ZoneInfo) -> str:
    lines = [
        "🌐 <b>Network</b>",
        f"⬆️ Upload: <b>{fmt_speed(info.up_rate)}</b>",
        f"⬇️ Download: <b>{fmt_speed(info.down_rate)}</b>",
        f"📦 Total terkirim: {fmt_bytes(info.bytes_sent)} · Total diterima: {fmt_bytes(info.bytes_recv)}",
    ]
    if not info.connections_ok:
        lines.append("")
        lines.append("<i>Daftar koneksi dan port listening tidak dapat dibaca (perlu akses root).</i>")
    else:
        lines.append(f"🔗 Koneksi aktif (ESTABLISHED): <b>{info.active_conns}</b>")
        lines.append(f"👂 Port listening: <b>{len(info.listening)}</b>")
        if info.listening:
            rows = []
            for p in info.listening[:25]:
                rows.append([p.proto.upper(), p.local, p.process or "-"])
            table = make_table(["PROTO", "ALAMAT LOKAL", "PROSES"], rows, max_width=64)
            lines.append(f"<pre>{esc(table)}</pre>")
            if len(info.listening) > 25:
                lines.append(f"<i>… dan {len(info.listening) - 25} port lainnya.</i>")
    lines.append("")
    lines.append(footer(tz))
    return "\n".join(lines)


# ---------- Service ----------

def _service_emoji(status: ServiceStatus) -> str:
    if status.active == "active":
        return "🟢"
    if status.active == "failed":
        return "🔴"
    if status.active in ("activating", "deactivating", "reloading"):
        return "🟡"
    return "⚪"


def render_services(statuses: Sequence[ServiceStatus], controllable: Sequence[str], tz: ZoneInfo) -> str:
    lines = ["⚙️ <b>Service Systemd</b>", ""]
    if not statuses:
        lines.append("<i>Belum ada service yang dipantau. Isi MONITORED_SERVICES di .env lalu restart bot.</i>")
        lines.append("")
        lines.append(footer(tz))
        return "\n".join(lines)
    for s in statuses:
        state = f"{s.active}/{s.sub}" if s.sub else s.active
        mark = "🔧" if s.name in controllable else ""
        lines.append(f"{_service_emoji(s)} <b>{esc(s.name)}</b> — <code>{esc(state)}</code> {mark}".rstrip())
    lines.append("")
    lines.append("<i>🔧 = boleh dikontrol (wajib konfirmasi). Tekan nama service untuk detail.</i>")
    lines.append(footer(tz))
    return "\n".join(lines)


def render_service_detail(status: ServiceStatus, controllable: bool, tz: ZoneInfo) -> str:
    lines = [
        f"⚙️ <b>Service: {esc(status.name)}</b>",
        f"{_service_emoji(status)} Status: <code>{esc(status.active)}/{esc(status.sub or '-')}</code>",
    ]
    if status.description:
        lines.append(f"📝 Deskripsi: {esc(status.description)}")
    lines.append(f"📦 Load state: {esc(status.load_state or '-')} · Enabled: {esc(status.unit_file_state or '-')}")
    lines.append(f"🆔 Main PID: {status.main_pid if status.main_pid else '-'}")
    lines.append(f"🧠 Memori: {fmt_bytes(status.memory) if status.memory else 'n/a'}")
    if status.since:
        lines.append(f"🕒 Aktif sejak: {esc(status.since)}")
    lines.append("")
    if not status.found:
        lines.append("<i>⚠️ Unit tidak ditemukan di systemd.</i>")
    elif controllable:
        lines.append("<i>🔧 Service ini boleh dikontrol lewat tombol di bawah (wajib konfirmasi).</i>")
    else:
        lines.append("<i>ℹ️ Service ini hanya dipantau (tidak ada di CONTROLLABLE_SERVICES).</i>")
    lines.append(footer(tz))
    return "\n".join(lines)


def render_service_logs(name: str, log_text: str, tz: ZoneInfo) -> str:
    body = log_text.strip()
    if not body:
        body_part = "<i>(log kosong)</i>"
    else:
        if len(body) > 3100:
            body_part = "<i>… (hanya bagian akhir)</i>\n<pre>" + esc(body[-3100:]) + "</pre>"
        else:
            body_part = "<pre>" + esc(body) + "</pre>"
    return "\n".join(
        [f"📜 <b>Log Service: {esc(name)}</b>", "30 baris terakhir (journalctl):", "", body_part, "", footer(tz)]
    )


# ---------- Docker ----------

def render_containers(containers: Sequence[ContainerInfo], tz: ZoneInfo) -> str:
    lines = ["🐳 <b>Container Docker</b>", ""]
    if not containers:
        lines.append("<i>Belum ada container yang dipantau. Isi MONITORED_CONTAINERS di .env lalu restart bot.</i>")
        lines.append("")
        lines.append(footer(tz))
        return "\n".join(lines)
    for c in containers[:12]:
        if not c.found:
            lines.append(f"❓ <b>{esc(c.name)}</b> — tidak ditemukan")
            continue
        if c.is_running:
            emoji = "🟢"
        elif c.state in ("restarting", "created", "paused"):
            emoji = "🟡"
        elif c.state in ("dead", "removing"):
            emoji = "🔴"
        else:
            emoji = "⚪"
        uptime = f" · ⏱️ {fmt_duration(c.uptime_seconds)}" if c.uptime_seconds is not None else ""
        lines.append(f"{emoji} <b>{esc(c.name)}</b> — <code>{esc(c.state)}</code>{uptime}")
        detail = f"   🖼️ {esc(c.image or '-')}"
        if c.ports:
            detail += f" · 🔌 {esc(c.ports)}"
        lines.append(detail)
    if len(containers) > 12:
        lines.append(f"<i>… dan {len(containers) - 12} container lainnya.</i>")
    lines.append("")
    lines.append("<i>Tekan nama container untuk detail, statistik, log, dan kontrol.</i>")
    lines.append(footer(tz))
    return "\n".join(lines)


def render_container_detail(
    container: ContainerInfo, stats: ContainerStats | None, controllable: bool, tz: ZoneInfo
) -> str:
    lines = [f"🐳 <b>Container: {esc(container.name)}</b>"]
    if not container.found:
        lines.append("❓ Container tidak ditemukan di Docker.")
        lines.append("")
        lines.append(footer(tz))
        return "\n".join(lines)
    state_emoji = "🟢" if container.is_running else ("🟡" if container.state in ("restarting", "created", "paused") else "🔴")
    lines.append(f"{state_emoji} Status: <code>{esc(container.state)}</code> ({esc(container.status)})")
    lines.append(f"🆔 ID: <code>{esc(container.id or '-')}</code>")
    lines.append(f"🖼️ Image: <code>{esc(container.image or '-')}</code>")
    if container.ports:
        lines.append(f"🔌 Port: <code>{esc(container.ports)}</code>")
    if container.uptime_seconds is not None:
        lines.append(f"⏱️ Uptime: {fmt_duration(container.uptime_seconds)}")
    lines.append("")
    if stats is not None and stats.running:
        lines.append("📊 <b>Statistik saat ini</b>")
        lines.append(
            f"• CPU: <b>{stats.cpu_percent:.2f}%</b> · {progress_bar(min(stats.cpu_percent, 100.0))}"
        )
        lines.append(
            f"• RAM: <b>{fmt_bytes(stats.mem_usage)}</b> / {fmt_bytes(stats.mem_limit)} ({stats.mem_percent:.1f}%) · {progress_bar(stats.mem_percent)}"
        )
    elif container.is_running:
        lines.append("<i>Statistik tidak tersedia saat ini.</i>")
    else:
        lines.append("<i>Statistik hanya tersedia saat container berjalan.</i>")
    lines.append("")
    if controllable:
        lines.append("<i>🔧 Container ini boleh dikontrol lewat tombol di bawah (wajib konfirmasi).</i>")
    else:
        lines.append("<i>ℹ️ Container ini hanya dipantau (tidak ada di CONTROLLABLE_CONTAINERS).</i>")
    lines.append(footer(tz))
    return "\n".join(lines)


def render_container_logs(name: str, log_text: str, tz: ZoneInfo) -> str:
    body = log_text.strip()
    if not body:
        body_part = "<i>(log kosong)</i>"
    elif len(body) > 3100:
        body_part = "<i>… (hanya bagian akhir)</i>\n<pre>" + esc(body[-3100:]) + "</pre>"
    else:
        body_part = "<pre>" + esc(body) + "</pre>"
    return "\n".join(
        [f"📜 <b>Log Container: {esc(name)}</b>", "30 baris terakhir:", "", body_part, "", footer(tz)]
    )


def render_docker_images(images: Sequence[DockerImage], tz: ZoneInfo) -> str:
    lines = ["🖼️ <b>Image Docker</b>", ""]
    if not images:
        lines.append("<i>Belum ada image.</i>")
    else:
        rows = []
        for img in images[:20]:
            tags = ", ".join(t.replace("docker.io/library/", "") for t in img.tags) or "<none>"
            rows.append([img.id, truncate(tags, 30), fmt_bytes(img.size), img.created[:10]])
        table = make_table(["ID", "TAG", "UKURAN", "DIBUAT"], rows, max_width=66)
        lines.append(f"<pre>{esc(table)}</pre>")
        if len(images) > 20:
            lines.append(f"<i>… dan {len(images) - 20} image lainnya.</i>")
    lines.append("")
    lines.append(footer(tz))
    return "\n".join(lines)


def render_docker_disk(disk: DockerDisk, tz: ZoneInfo) -> str:
    lines = [
        "💽 <b>Pemakaian Disk Docker</b>",
        "",
        f"📦 Total: <b>{fmt_bytes(disk.total)}</b>",
        f"• Images ({disk.image_count}): {fmt_bytes(disk.images_size)}",
        f"• Container writable layer ({disk.container_count}): {fmt_bytes(disk.containers_size)}",
        f"• Volume ({disk.volume_count}): {fmt_bytes(disk.volumes_size)}",
        f"• Build cache: {fmt_bytes(disk.build_cache_size)}",
        "",
        footer(tz),
    ]
    return "\n".join(lines)


# ---------- Keamanan ----------

def render_security(info: SecurityInfo, tz: ZoneInfo) -> str:
    def section(title: str, items: list[str], empty_text: str = "<i>tidak ada data</i>") -> list[str]:
        out = [title]
        if items:
            out.append(f"<pre>{esc(chr(10).join(items))}</pre>")
        else:
            out.append(empty_text)
        out.append("")
        return out

    lines = ["🔐 <b>Keamanan</b>", ""]
    lines += section("👤 <b>Login SSH terakhir</b>", info.last_logins)
    source = f" · sumber: {esc(info.failed_source)}" if info.failed_source else ""
    lines += section(f"🚨 <b>Percobaan login gagal</b>{source}", info.failed_logins)
    lines += section("🟢 <b>User sedang login</b>", info.current_users, "<i>tidak ada yang login</i>")
    if info.notes:
        lines.append("<i>" + esc(" ".join(info.notes)) + "</i>")
        lines.append("")
    lines.append(footer(tz))
    return "\n".join(lines)


# ---------- Uptime ----------

def _ssl_line(result: UptimeResult) -> str:
    if not result.url.lower().startswith("https://"):
        return "🔓 SSL: — (bukan HTTPS)"
    if result.ssl_days is None:
        return "🔓 SSL: tidak dapat dibaca"
    if result.ssl_days < 0:
        return f"❌ SSL: kedaluwarsa {abs(result.ssl_days)} hari lalu"
    if result.ssl_days < 14:
        return f"⚠️ SSL: tersisa {result.ssl_days} hari — segera perbarui"
    return f"🔒 SSL: berlaku {result.ssl_days} hari lagi"


def render_uptime(results: Sequence[UptimeResult], tz: ZoneInfo) -> str:
    lines = ["🛰️ <b>Uptime &amp; SSL Website</b>", ""]
    if not results:
        lines.append("<i>Belum ada target uptime. Isi UPTIME_TARGETS di .env lalu restart bot.</i>")
        lines.append("")
        lines.append(footer(tz))
        return "\n".join(lines)
    for r in results:
        if r.ok:
            lines.append(f"✅ <b>{esc(r.url)}</b>")
            lines.append(f"• HTTP {r.status_code} · ⚡ {r.response_ms:.0f} ms" if r.response_ms is not None else f"• HTTP {r.status_code}")
        else:
            lines.append(f"❌ <b>{esc(r.url)}</b>")
            ms = f" · ⚡ {r.response_ms:.0f} ms" if r.response_ms is not None else ""
            lines.append(f"• Gagal: {esc(r.error or 'tidak diketahui')}{ms}")
        lines.append(f"• {_ssl_line(r)}")
        lines.append("")
    lines.append(footer(tz))
    return "\n".join(lines)


# ---------- Suhu & Fan ----------

def render_sensors(info: SensorInfo, tz: ZoneInfo) -> str:
    lines = ["🌡️ <b>Suhu &amp; Fan CPU</b>", ""]
    if info.temps:
        lines.append("🌡️ <b>Suhu</b>")
        for reading in info.temps[:12]:
            lines.append(
                f"• {temp_emoji(reading.current_c)} {esc(reading.label)}: "
                f"<b>{reading.current_c:.1f}°C</b>"
            )
    else:
        lines.append("⚪ Suhu: <i>tidak tersedia (sensor suhu tidak terbaca di VPS ini)</i>")
    lines.append("")
    if info.fans:
        lines.append("🌀 <b>Kecepatan Fan</b>")
        for fan in info.fans[:8]:
            lines.append(f"• {esc(fan.label)}: <b>{fan.rpm} RPM</b>")
    else:
        lines.append("⚪ Fan: <i>tidak tersedia (sensor fan tidak terbaca di VPS ini)</i>")
    lines.append("")
    lines.append(footer(tz))
    return "\n".join(lines)


# ---------- Top Proses ----------

def render_processes(cpu: CpuInfo, mem: MemoryInfo, tz: ZoneInfo) -> str:
    lines = [
        "⚙️ <b>Top Proses</b>",
        f"🖥️ CPU total: <b>{cpu.percent:.1f}%</b> · "
        f"Load: <code>{cpu.load[0]:.2f} / {cpu.load[1]:.2f} / {cpu.load[2]:.2f}</code>",
        f"🧠 RAM: <b>{mem.percent:.1f}%</b> · Swap: <b>{mem.swap_percent:.1f}%</b>",
        "",
        "🔥 <b>Top CPU</b>",
        _proc_table(cpu.procs, "CPU%", "cpu"),
        "",
        "🧠 <b>Top RAM</b>",
        _proc_table(mem.top_procs, "RAM", "rss"),
        "",
        footer(tz),
    ]
    return "\n".join(lines)


# ---------- Grafik ----------

def render_chart_caption(kind: str, range_label: str, rows: list[dict], tz: ZoneInfo) -> str:
    name = "CPU" if kind == "cpu" else "RAM"
    key = "cpu" if kind == "cpu" else "ram"
    values = [float(r[key]) for r in rows if r.get(key) is not None]
    caption = [f"📈 <b>Tren {name} — {range_label}</b>"]
    if values:
        first_ts = float(rows[0]["ts"])
        last_ts = float(rows[-1]["ts"])
        avg = sum(values) / len(values)
        caption.append(
            f"Sampel: {len(values)} · Rata-rata: {avg:.1f}% · Puncak: {max(values):.1f}% · Terendah: {min(values):.1f}%"
        )
        caption.append(
            f"Periode: {_fmt_short(first_ts, tz)} s/d {_fmt_short(last_ts, tz)}"
        )
    else:
        caption.append("<i>Belum ada data pada periode ini.</i>")
    caption.append("")
    caption.append(footer(tz))
    return "\n".join(caption)


def _fmt_short(ts: float, tz: ZoneInfo) -> str:
    from datetime import datetime

    return datetime.fromtimestamp(ts, tz).strftime("%d/%m %H:%M")
