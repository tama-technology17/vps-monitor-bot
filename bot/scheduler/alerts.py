"""Alert otomatis: threshold, service/container mati, website down, cooldown, dan notifikasi pulih."""

from __future__ import annotations

import asyncio
import logging
import time
from typing import TYPE_CHECKING
from zoneinfo import ZoneInfo

from telegram.error import TelegramError

from bot.ai.client import REASONING_MIN_TOKENS
from bot.ai.prompts import ALERT_ANALYSIS_PROMPT
from bot.monitors import cpu as cpu_mon
from bot.monitors import disk as disk_mon
from bot.monitors import docker as docker_mon
from bot.monitors import memory as memory_mon
from bot.monitors import services as svc_mon
from bot.monitors import uptime as uptime_mon
from bot.utils.formatting import esc, fmt_dt, fmt_duration
from bot.utils.keyboards import main_menu_keyboard
from bot.utils.messaging import send_long

if TYPE_CHECKING:  # pragma: no cover
    from bot.state import AppState
    from telegram.ext import ContextTypes

logger = logging.getLogger(__name__)

CPU_HYSTERESIS = 5.0
RAM_HYSTERESIS = 5.0
DISK_HYSTERESIS = 5.0
TEMP_HYSTERESIS = 3.0


async def _cooldown_seconds(state: "AppState") -> float:
    minutes = await state.db.get_int("alert_cooldown_minutes", 30)
    return float(max(1, min(minutes, 1440)) * 60)


async def _alert_ai_enabled(state: "AppState") -> bool:
    if not state.settings.ai_enabled or not state.settings.ai_alert_analysis or not state.ai.providers:
        return False
    return await state.db.get_bool("alert_ai_analysis", True)


async def _broadcast(state: "AppState", text: str) -> None:
    bot = state.bot
    if bot is None:
        return
    for admin_id in sorted(state.settings.admin_ids):
        try:
            await send_long(bot, admin_id, text, reply_markup=main_menu_keyboard(), file_name="alert.txt")
        except TelegramError:
            logger.warning("Gagal mengirim alert ke admin %s", admin_id, exc_info=True)


async def _ai_alert_block(state: "AppState", bad_title: str, detail: str, tz: ZoneInfo) -> str:
    if not await _alert_ai_enabled(state):
        return ""
    try:
        result = await asyncio.wait_for(
            state.ai.ask(
                user_text=ALERT_ANALYSIS_PROMPT.format(alert_text=f"{bad_title} — {detail}"),
                allow_tools=False,
                max_tokens=REASONING_MIN_TOKENS,
                temperature=0.3,
                tz=tz,
                system_extra="Ini analisis untuk pesan alert otomatis. Jawab sangat singkat, tanpa tool.",
            ),
            timeout=25,
        )
        if result.ok:
            return f"\n\n🤖 <i>Analisis AI:</i> {esc(result.text)[:700]}"
    except Exception as exc:
        logger.info("Analisis AI alert dilewati: %s", exc)
    return ""


async def _process_condition(
    state: "AppState",
    *,
    key: str,
    bad: bool,
    recovered: bool,
    bad_title: str,
    recovered_title: str,
    detail: str,
    now: float,
    tz: ZoneInfo,
    cooldown_sec: float,
    alert_ai: bool,
) -> None:
    db = state.db
    current = await db.get_alert_state(key)
    active = bool(current and current.active)

    if bad and not active:
        await db.set_alert_state(key, active=True, since=now, last_sent=now, detail=detail[:300])
        ai_block = await _ai_alert_block(state, bad_title, detail, tz) if alert_ai else ""
        text = (
            f"🚨 <b>Peringatan: {esc(bad_title)}</b>\n"
            f"📊 {esc(detail)}\n"
            f"🕒 {fmt_dt(now, tz)}{ai_block}"
        )
        await _broadcast(state, text)
        logger.info("Alert baru: %s (%s)", key, detail)
        return

    if bad and active:
        last_sent = (current.last_sent if current and current.last_sent else 0.0)
        since = (current.since if current and current.since else now)
        if now - last_sent >= cooldown_sec:
            await db.set_alert_state(key, active=True, since=since, last_sent=now, detail=detail[:300])
            text = (
                f"⚠️ <b>Masih berlangsung: {esc(bad_title)}</b>\n"
                f"📊 {esc(detail)}\n"
                f"⏳ Aktif sejak {fmt_dt(since, tz)} ({fmt_duration(now - since)})"
            )
            await _broadcast(state, text)
            logger.info("Alert pengingat: %s", key)
        return

    if not bad and active and recovered:
        since = (current.since if current and current.since else now)
        await db.delete_alert_state(key)
        text = (
            f"✅ <b>Pulih: {esc(recovered_title)}</b>\n"
            f"📊 {esc(detail)}\n"
            f"⏳ Durasi gangguan: {fmt_duration(max(0.0, now - since))}"
        )
        await _broadcast(state, text)
        logger.info("Alert pulih: %s", key)


async def evaluate_alerts(state: "AppState") -> None:
    """Evaluasi semua kondisi alert. Dipanggil tiap menit oleh JobQueue."""
    if not await state.db.get_bool("alerts_enabled", True):
        return
    tz = await state.tz()
    now = time.time()
    cooldown_sec = await _cooldown_seconds(state)
    alert_ai = await _alert_ai_enabled(state)
    db = state.db

    cpu_pct, temp = await cpu_mon.quick_sample()
    ram_pct, _swap, _used = await memory_mon.quick_sample()
    disk = await disk_mon.collect_disk()

    th_cpu = await db.get_float("threshold_cpu", 85.0)
    th_ram = await db.get_float("threshold_ram", 85.0)
    th_disk = await db.get_float("threshold_disk", 90.0)
    th_temp = await db.get_float("threshold_temp", 80.0)

    disk_pct = disk.max_percent()
    conditions = [
        dict(
            key="cpu",
            bad=cpu_pct >= th_cpu,
            recovered=cpu_pct <= th_cpu - CPU_HYSTERESIS,
            bad_title="Penggunaan CPU tinggi",
            recovered_title="Penggunaan CPU kembali normal",
            detail=f"CPU saat ini {cpu_pct:.1f}% (ambang {th_cpu:.0f}%)",
        ),
        dict(
            key="ram",
            bad=ram_pct >= th_ram,
            recovered=ram_pct <= th_ram - RAM_HYSTERESIS,
            bad_title="Penggunaan RAM tinggi",
            recovered_title="Penggunaan RAM kembali normal",
            detail=f"RAM saat ini {ram_pct:.1f}% (ambang {th_ram:.0f}%)",
        ),
        dict(
            key="disk",
            bad=disk_pct >= th_disk,
            recovered=disk_pct <= th_disk - DISK_HYSTERESIS,
            bad_title="Pemakaian disk tinggi",
            recovered_title="Pemakaian disk kembali normal",
            detail=f"Disk tertinggi {disk_pct:.1f}% (ambang {th_disk:.0f}%)",
        ),
    ]
    if temp is not None:
        conditions.append(
            dict(
                key="temp",
                bad=temp >= th_temp,
                recovered=temp <= th_temp - TEMP_HYSTERESIS,
                bad_title="Suhu CPU tinggi",
                recovered_title="Suhu CPU kembali normal",
                detail=f"Suhu CPU saat ini {temp:.1f}°C (ambang {th_temp:.0f}°C)",
            )
        )
    for cond in conditions:
        await _process_condition(state, **cond, now=now, tz=tz, cooldown_sec=cooldown_sec, alert_ai=alert_ai)

    # Service yang dipantau
    if state.settings.monitored_services:
        try:
            statuses = await svc_mon.list_services(state.settings.monitored_services)
        except Exception as exc:
            logger.warning("Evaluasi alert service dilewati: %s", exc)
            statuses = []
        for s in statuses:
            if s.load_state == "error":
                continue  # systemd tidak tersedia; jangan memicu false alarm
            bad = not s.is_active
            await _process_condition(
                state,
                key=f"service:{s.name}",
                bad=bad,
                recovered=not bad,
                bad_title=f"Service {s.name} tidak aktif",
                recovered_title=f"Service {s.name} kembali aktif",
                detail=f"Status {s.name}: {s.active}/{s.sub or '-'} (enabled={s.unit_file_state or '-'})",
                now=now,
                tz=tz,
                cooldown_sec=cooldown_sec,
                alert_ai=alert_ai,
            )

    # Container yang dipantau
    if state.settings.monitored_containers:
        try:
            containers = await docker_mon.list_containers(
                state.settings.monitored_containers, state.settings.docker_host
            )
        except docker_mon.DockerUnavailable as exc:
            logger.warning("Evaluasi alert container dilewati: %s", exc)
            containers = []
        for c in containers:
            bad = not c.is_running
            detail = (
                f"Container {c.name} tidak ditemukan di Docker"
                if not c.found
                else f"Container {c.name}: {c.state} ({c.status})"
            )
            await _process_condition(
                state,
                key=f"container:{c.name}",
                bad=bad,
                recovered=not bad,
                bad_title=f"Container {c.name} tidak berjalan",
                recovered_title=f"Container {c.name} kembali berjalan",
                detail=detail,
                now=now,
                tz=tz,
                cooldown_sec=cooldown_sec,
                alert_ai=alert_ai,
            )


async def check_uptime_and_alert(state: "AppState") -> None:
    """Cek semua target uptime, simpan riwayat, dan kirim alert down / pulih."""
    targets = state.settings.uptime_targets
    if not targets:
        return
    tz = await state.tz()
    now = time.time()
    cooldown_sec = await _cooldown_seconds(state)
    alert_ai = await _alert_ai_enabled(state)
    results = await uptime_mon.check_targets(targets)
    for r in results:
        await state.db.insert_uptime(
            ts=now,
            target=r.url,
            ok=r.ok,
            status_code=r.status_code,
            response_ms=r.response_ms,
            ssl_days=r.ssl_days,
        )
        if r.ok:
            parts = [f"HTTP {r.status_code}"]
            if r.response_ms is not None:
                parts.append(f"{r.response_ms:.0f} ms")
            if r.ssl_days is not None:
                parts.append(f"SSL {r.ssl_days} hari")
            detail = " · ".join(parts)
        else:
            detail = f"Gagal: {r.error or 'tidak diketahui'}"
            if r.response_ms is not None:
                detail += f" ({r.response_ms:.0f} ms)"
        await _process_condition(
            state,
            key=f"uptime:{r.url}",
            bad=not r.ok,
            recovered=r.ok,
            bad_title=f"Website tidak dapat diakses: {r.url}",
            recovered_title=f"Website kembali normal: {r.url}",
            detail=detail,
            now=now,
            tz=tz,
            cooldown_sec=cooldown_sec,
            alert_ai=alert_ai,
        )


# ---------- JobQueue callbacks ----------

async def evaluate_alerts_job(ctx: "ContextTypes.DEFAULT_TYPE") -> None:
    state: "AppState | None" = ctx.application.bot_data.get("state")
    if state is None:
        return
    try:
        await evaluate_alerts(state)
    except Exception:
        logger.exception("Evaluasi alert gagal")


async def uptime_check_job(ctx: "ContextTypes.DEFAULT_TYPE") -> None:
    state: "AppState | None" = ctx.application.bot_data.get("state")
    if state is None:
        return
    try:
        await check_uptime_and_alert(state)
    except Exception:
        logger.exception("Pengecekan uptime gagal")
