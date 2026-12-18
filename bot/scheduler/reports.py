"""Laporan harian otomatis + render perintah preset untuk /schedule."""

from __future__ import annotations

import asyncio
import logging
import re
import socket
import time
from datetime import datetime
from typing import TYPE_CHECKING, Iterable

from bot.ai.client import REASONING_MIN_TOKENS
from bot.ai.prompts import REPORT_SUMMARY_PROMPT
from bot.monitors import cpu as cpu_mon
from bot.monitors import disk as disk_mon
from bot.monitors import docker as docker_mon
from bot.monitors import memory as memory_mon
from bot.monitors import security as sec_mon
from bot.monitors import sensors as sensors_mon
from bot.monitors import services as svc_mon
from bot.monitors import uptime as uptime_mon
from bot.utils import renderers
from bot.utils.formatting import esc, fmt_bytes, fmt_dt, fmt_duration, fmt_percent, footer
from bot.utils.keyboards import main_menu_keyboard
from bot.utils.messaging import html_to_plain, send_long

if TYPE_CHECKING:  # pragma: no cover
    from bot.state import AppState

logger = logging.getLogger(__name__)

COMMAND_KEYS = (
    "status", "cpu", "ram", "disk", "network", "services", "docker", "security",
    "uptime", "suhu", "proses",
)
COMMAND_LABELS = {
    "status": "📊 /status — dashboard ringkas",
    "cpu": "🖥️ /cpu — detail CPU",
    "ram": "🧠 /ram — RAM & swap",
    "disk": "💾 /disk — partisi & I/O",
    "network": "🌐 /network — kecepatan & port",
    "services": "⚙️ /services — status service",
    "docker": "🐳 /docker — status container",
    "security": "🔐 /security — login & keamanan",
    "uptime": "🛰️ /uptime — uptime & SSL website",
    "suhu": "🌡️ /suhu — suhu CPU & kecepatan fan",
    "proses": "⚙️ /proses — proses teratas (CPU & RAM)",
}
COMMAND_ALIASES = {
    "web": "uptime",
    "website": "uptime",
    "ssl": "uptime",
    "site": "uptime",
    "sites": "uptime",
    "fan": "suhu",
    "fans": "suhu",
    "kipas": "suhu",
    "temp": "suhu",
    "temperature": "suhu",
    "sensor": "suhu",
    "sensors": "suhu",
    "top": "proses",
    "process": "proses",
    "processes": "proses",
    "proc": "proses",
    "memory": "ram",
    "mem": "ram",
    "service": "services",
    "keamanan": "security",
    "diskio": "disk",
    "jaringan": "network",
    "net": "network",
}


def normalize_command(raw: str) -> str | None:
    key = raw.strip().lower().lstrip("/").split("@")[0].strip()
    key = COMMAND_ALIASES.get(key, key)
    return key if key in COMMAND_KEYS else None


def parse_commands(raw: str | Iterable[str] | None) -> list[str] | None:
    """Parse daftar perintah preset (string dipisah koma/spasi atau list); None bila ada yang tidak valid."""
    if raw is None:
        return None
    if isinstance(raw, str):
        pieces = re.split(r"[,\s]+", raw.strip())
    else:
        pieces = []
        for item in raw:
            if not isinstance(item, str):
                return None
            pieces.extend(re.split(r"[,\s]+", item.strip()))
    result: list[str] = []
    for piece in pieces:
        if not piece:
            continue
        key = normalize_command(piece)
        if key is None:
            return None
        if key not in result:
            result.append(key)
    return result or None


def commands_label(raw: str) -> str:
    """Tampilan daftar perintah untuk UI, mis. '/cpu, /ram'."""
    cmds = parse_commands(raw)
    if cmds:
        return ", ".join(f"/{c}" for c in cmds)
    cleaned = " ".join((raw or "").split())
    return f"/{cleaned}" if cleaned else "-"


async def render_command(state: "AppState", command: str) -> str:
    """Render HTML untuk satu perintah preset (dipakai jadwal custom)."""
    key = normalize_command(command) or "status"
    tz = await state.tz()
    settings = state.settings

    if key == "status":
        cpu_info, mem, disk = await asyncio.gather(
            cpu_mon.collect_cpu(top_n=0), memory_mon.collect_memory(top_n=0), disk_mon.collect_disk()
        )
        return renderers.render_dashboard(cpu=cpu_info, mem=mem, disk=disk, hostname=socket.gethostname(), tz=tz)
    if key == "cpu":
        return renderers.render_cpu(await cpu_mon.collect_cpu(top_n=5), tz)
    if key == "ram":
        return renderers.render_memory(await memory_mon.collect_memory(top_n=5), tz)
    if key == "disk":
        return renderers.render_disk(await disk_mon.collect_disk(), tz)
    if key == "network":
        return renderers.render_network(await net_collect(), tz)
    if key == "services":
        statuses = await svc_mon.list_services(settings.monitored_services)
        return renderers.render_services(statuses, settings.controllable_services, tz)
    if key == "docker":
        try:
            containers = await docker_mon.list_containers(settings.monitored_containers, settings.docker_host)
        except docker_mon.DockerUnavailable as exc:
            return f"🐳 <b>Docker</b>\n\n❌ Docker tidak dapat dihubungi: {esc(str(exc))}\n\n{footer(tz)}"
        return renderers.render_containers(containers, tz)
    if key == "security":
        return renderers.render_security(await sec_mon.collect_security(), tz)
    if key == "uptime":
        targets = settings.uptime_targets
        if not targets:
            return (
                "🛰️ <b>Uptime &amp; SSL Website</b>\n\n"
                "<i>Belum ada target uptime. Isi <code>UPTIME_TARGETS</code> di <code>.env</code> lalu restart bot.</i>\n\n"
                f"{footer(tz)}"
            )
        results = await uptime_mon.check_targets(targets)
        return renderers.render_uptime(results, tz)
    if key == "suhu":
        return renderers.render_sensors(await sensors_mon.collect_sensors(), tz)
    if key == "proses":
        cpu_info, mem = await asyncio.gather(
            cpu_mon.collect_cpu(top_n=5), memory_mon.collect_memory(top_n=5)
        )
        return renderers.render_processes(cpu_info, mem, tz)
    return await render_command(state, "status")


_FOOTER_RE = re.compile(r"(?:\n+)?<i>🕒 [^<]*</i>\s*$")
_COMBINED_SEP = "──────────────"


def _strip_footer(text: str) -> str:
    return _FOOTER_RE.sub("", text).rstrip()


async def render_commands(state: "AppState", command: str) -> str:
    """Render satu atau beberapa perintah preset; multi-perintah digabung jadi satu pesan + satu footer."""
    cmds = parse_commands(command) or ["status"]
    if len(cmds) == 1:
        return await render_command(state, cmds[0])
    parts = [_strip_footer(await render_command(state, c)) for c in cmds]
    tz = await state.tz()
    header = "🗓️ <b>Laporan Gabungan</b> · " + " + ".join(f"<code>/{c}</code>" for c in cmds)
    body = "\n\n".join(
        [header] + [f"{_COMBINED_SEP}\n{part}" for part in parts]
    )
    return f"{body}\n\n{footer(tz)}"


async def net_collect():
    from bot.monitors import network as net_mon

    return await net_mon.collect_network()


async def build_daily_report(state: "AppState") -> str:
    """Susun laporan 24 jam: metrik, service, container, uptime, dan ringkasan AI."""
    tz = await state.tz()
    settings = state.settings
    now = time.time()
    since = now - 86400
    summary = await state.db.get_metric_summary(since)

    lines: list[str] = [
        "📰 <b>Laporan Harian VPS</b>",
        f"📅 Periode: {fmt_dt(since, tz, '%d-%m-%Y %H:%M')} – {fmt_dt(now, tz, '%d-%m-%Y %H:%M')} ({esc(_tz_name(tz))})",
        "",
        "📊 <b>Ringkasan 24 jam</b>",
    ]
    if summary["count"] > 0:
        temp_text = f"{summary['max_temp']:.1f}°C" if summary["max_temp"] is not None else "n/a"
        lines += [
            f"• Sampel metrik: {summary['count']}",
            f"• CPU: rata-rata {summary['avg_cpu']:.1f}% · puncak {summary['max_cpu']:.1f}%",
            f"• RAM: rata-rata {summary['avg_ram']:.1f}% · puncak {summary['max_ram']:.1f}%",
            f"• Disk maksimum: {summary['max_disk']:.1f}% · Suhu maksimum: {temp_text}",
            f"• Load average: rata-rata {summary['avg_load1']:.2f} · puncak {summary['max_load1']:.2f}",
        ]
    else:
        lines.append("• Belum ada data metrik pada 24 jam terakhir (kolektor berjalan tiap menit).")

    # Service
    lines += ["", "⚙️ <b>Service</b>"]
    if settings.monitored_services:
        statuses = await svc_mon.list_services(settings.monitored_services)
        for s in statuses:
            emoji = "🟢" if s.is_active else ("🔴" if s.active == "failed" else "⚪")
            lines.append(f"{emoji} <code>{esc(s.name)}</code> — {esc(s.active)}/{esc(s.sub or '-')}")
    else:
        lines.append("<i>Tidak ada service yang dipantau.</i>")

    # Container
    lines += ["", "🐳 <b>Container</b>"]
    if settings.monitored_containers:
        try:
            containers = await docker_mon.list_containers(settings.monitored_containers, settings.docker_host)
            for c in containers:
                if not c.found:
                    lines.append(f"❓ <code>{esc(c.name)}</code> — tidak ditemukan")
                    continue
                emoji = "🟢" if c.is_running else ("🟡" if c.state in ("restarting", "paused", "created") else "🔴")
                uptime = f" · ⏱️ {fmt_duration(c.uptime_seconds)}" if c.uptime_seconds is not None else ""
                lines.append(f"{emoji} <code>{esc(c.name)}</code> — {esc(c.state)}{uptime}")
        except docker_mon.DockerUnavailable as exc:
            lines.append(f"<i>Docker tidak dapat dihubungi: {esc(str(exc)[:160])}</i>")
    else:
        lines.append("<i>Tidak ada container yang dipantau.</i>")

    # Uptime
    lines += ["", "🛰️ <b>Uptime Website (24 jam)</b>"]
    if settings.uptime_targets:
        uptime_rows = await state.db.get_uptime_summary(since)
        if uptime_rows:
            for row in uptime_rows:
                total = row["total"]
                ok_count = row["ok_count"]
                pct = (ok_count / total * 100.0) if total else 0.0
                avg_ms = f" · rata-rata {row['avg_ms']:.0f} ms" if row["avg_ms"] is not None else ""
                icon = "✅" if pct >= 99 else ("⚠️" if pct >= 90 else "❌")
                lines.append(f"{icon} {esc(row['target'])} — {fmt_percent(pct)} ({ok_count}/{total}){avg_ms}")
        else:
            lines.append("<i>Belum ada hasil pengecekan uptime.</i>")
    else:
        lines.append("<i>Tidak ada target uptime.</i>")

    body_for_ai = "\n".join([html_to_plain(line) for line in lines])

    # Ringkasan AI
    ai_block = ""
    if settings.ai_enabled and state.ai.providers:
        try:
            result = await asyncio.wait_for(
                state.ai.ask(
                    user_text=REPORT_SUMMARY_PROMPT.format(report=body_for_ai[:4500]),
                    allow_tools=False,
                    max_tokens=REASONING_MIN_TOKENS,
                    temperature=0.3,
                    tz=tz,
                    system_extra="Ini laporan otomatis. Jawab singkat dalam bahasa Indonesia, jangan pakai tool.",
                ),
                timeout=45,
            )
            if result.ok:
                ai_block = f"\n\n🤖 <b>Ringkasan AI</b> (<i>{esc(result.provider)}</i>)\n{esc(result.text)}"
            else:
                logger.info("Ringkasan AI laporan gagal: %s", result.error)
        except Exception as exc:
            logger.warning("Ringkasan AI laporan error: %s", exc)

    return "\n".join(lines) + ai_block + "\n\n" + footer(tz)


def _tz_name(tz) -> str:
    return getattr(tz, "key", None) or datetime.now(tz).tzname() or "UTC"


async def report_tick(state: "AppState") -> None:
    """Dipanggil tiap menit oleh JobQueue; kirim laporan saat jam yang diatur tercapai."""
    if state.bot is None:
        return
    if not await state.db.get_bool("report_enabled", True):
        return
    tz = await state.tz()
    now = datetime.now(tz)
    hour = await state.db.get_int("report_hour", 7)
    hour = max(0, min(23, hour))
    if now.hour != hour or now.minute > 5:
        return
    today = now.strftime("%Y-%m-%d")
    last = await state.db.get_setting("report_last_date") or ""
    if last == today:
        return
    await state.db.set_setting("report_last_date", today)
    try:
        text = await build_daily_report(state)
    except Exception:
        logger.exception("Gagal menyusun laporan harian")
        return
    for admin_id in sorted(state.settings.admin_ids):
        await send_long(state.bot, admin_id, text, reply_markup=main_menu_keyboard(), file_name="laporan-harian.txt")
    logger.info("Laporan harian terkirim ke %s admin", len(state.settings.admin_ids))
