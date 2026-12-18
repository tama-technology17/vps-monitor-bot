"""Setup JobQueue (kolektor, alert, laporan, retensi, uptime) dan jadwal custom berbasis cron."""

from __future__ import annotations

import logging
import time
from datetime import datetime, timedelta
from typing import TYPE_CHECKING
from zoneinfo import ZoneInfo

from apscheduler.jobstores.base import JobLookupError
from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.cron import CronTrigger
from apscheduler.triggers.date import DateTrigger

from bot.database import Schedule
from bot.monitors import cpu as cpu_mon
from bot.monitors import disk as disk_mon
from bot.monitors import memory as memory_mon
from bot.monitors import network as net_mon
from bot.scheduler import alerts, reports
from bot.utils.keyboards import main_menu_keyboard
from bot.utils.messaging import send_long

if TYPE_CHECKING:  # pragma: no cover
    from telegram.ext import Application, ContextTypes

    from bot.state import AppState

logger = logging.getLogger(__name__)

MIN_CRON_GAP_SECONDS = 300
JOB_PREFIX = "custom:"


def _job_id(schedule_id: int) -> str:
    return f"{JOB_PREFIX}{schedule_id}"


# ---------- validasi cron ----------

def next_run_time(cron_expr: str, tz: ZoneInfo, after: datetime | None = None) -> datetime | None:
    """Waktu terpicu berikutnya menurut ekspresi cron, atau None bila tidak valid."""
    try:
        trigger = CronTrigger.from_crontab(cron_expr.strip(), timezone=tz)
    except (ValueError, TypeError, KeyError):
        return None
    now = after or datetime.now(tz)
    try:
        return trigger.get_next_fire_time(None, now)
    except Exception:
        return None


def validate_cron(cron_expr: str, tz: ZoneInfo) -> tuple[bool, str]:
    """Validasi ekspresi cron 5 field; tolak yang tidak valid atau lebih sering dari 5 menit."""
    expr = " ".join(cron_expr.strip().split())
    if not expr:
        return False, "Ekspresi cron kosong. Contoh: <code>0 8 * * *</code>"
    if len(expr) > 100:
        return False, "Ekspresi cron terlalu panjang."
    if len(expr.split()) != 5:
        return False, "Ekspresi cron harus terdiri dari 5 field: menit jam tanggal bulan hari."
    try:
        trigger = CronTrigger.from_crontab(expr, timezone=tz)
    except (ValueError, TypeError, KeyError) as exc:
        return False, f"Ekspresi cron tidak valid: {str(exc)[:120]}"
    now = datetime.now(tz)
    first = trigger.get_next_fire_time(None, now)
    if first is None:
        return False, "Ekspresi cron tidak akan pernah terpicu."
    second = trigger.get_next_fire_time(first, first + timedelta(seconds=1))
    if second is not None and (second - first).total_seconds() < MIN_CRON_GAP_SECONDS:
        return False, "Jadwal terlalu sering. Minimal 5 menit sekali."
    return True, f"Jadwal berikutnya: {first.strftime('%d-%m-%Y %H:%M')} ({getattr(tz, 'key', 'UTC')})"


# ---------- scheduler cron (APScheduler) ----------

async def start_cron_scheduler(state: "AppState") -> None:
    tz = await state.tz()
    scheduler = AsyncIOScheduler(
        timezone=tz,
        job_defaults={"coalesce": True, "max_instances": 1, "misfire_grace_time": 120},
    )
    scheduler.start()
    state.cron_scheduler = scheduler
    await load_custom_schedules(state)
    logger.info("APScheduler (jadwal custom) berjalan dengan timezone %s", getattr(tz, "key", tz))


def stop_cron_scheduler(state: "AppState") -> None:
    scheduler = state.cron_scheduler
    state.cron_scheduler = None
    if scheduler is not None:
        try:
            scheduler.shutdown(wait=False)
        except Exception:  # pragma: no cover
            logger.debug("Gagal mematikan scheduler cron", exc_info=True)


async def load_custom_schedules(state: "AppState") -> None:
    """Daftarkan ulang semua jadwal dari SQLite (dipanggil saat start & setelah timezone berubah)."""
    scheduler = state.cron_scheduler
    if scheduler is None:
        return
    schedules = await state.db.list_schedules()
    loaded = 0
    now = time.time()
    for sched in schedules:
        if not sched.enabled:
            continue
        if sched.once_at is not None and sched.once_at <= now:
            try:
                await state.db.delete_schedule(sched.id)
            except Exception:
                logger.debug("Gagal menghapus jadwal sekali jalan #%s yang sudah lewat", sched.id, exc_info=True)
            continue
        try:
            await add_cron_job(state, sched)
            loaded += 1
        except Exception as exc:
            label = sched.cron_expr or f"sekali@{sched.once_at}"
            logger.warning("Jadwal #%s (%s) dilewati: %s", sched.id, label, exc)
    logger.info("%s jadwal custom dimuat dari database", loaded)


async def add_cron_job(state: "AppState", sched: Schedule) -> None:
    scheduler = state.cron_scheduler
    if scheduler is None:
        raise RuntimeError("Scheduler cron belum berjalan")
    tz = await state.tz()
    if sched.once_at is not None:
        run_date = datetime.fromtimestamp(sched.once_at, tz=tz)
        trigger = DateTrigger(run_date=run_date, timezone=tz)
    else:
        trigger = CronTrigger.from_crontab(sched.cron_expr.strip(), timezone=tz)
    scheduler.add_job(
        run_scheduled_command,
        trigger=trigger,
        args=[state, sched.id],
        id=_job_id(sched.id),
        replace_existing=True,
        coalesce=True,
        max_instances=1,
        misfire_grace_time=120,
    )


def remove_cron_job(state: "AppState", schedule_id: int) -> None:
    scheduler = state.cron_scheduler
    if scheduler is None:
        return
    try:
        scheduler.remove_job(_job_id(schedule_id))
    except JobLookupError:
        pass
    except Exception:  # pragma: no cover
        logger.debug("Gagal menghapus job cron #%s", schedule_id, exc_info=True)


async def reschedule_all_cron(state: "AppState") -> None:
    """Bangun ulang semua job cron (dipakai setelah timezone diubah)."""
    scheduler = state.cron_scheduler
    if scheduler is None:
        return
    for job in scheduler.get_jobs():
        if job.id.startswith(JOB_PREFIX):
            try:
                scheduler.remove_job(job.id)
            except JobLookupError:
                pass
    await load_custom_schedules(state)


async def run_scheduled_command(state: "AppState", schedule_id: int) -> None:
    """Dijalankan APScheduler saat jadwal custom terpicu."""
    sched = await state.db.get_schedule(schedule_id)
    bot = state.bot
    if sched is None or not sched.enabled or bot is None:
        return
    try:
        text = await reports.render_commands(state, sched.command)
        cmds = reports.parse_commands(sched.command) or ["laporan"]
        await send_long(
            bot,
            sched.chat_id,
            text,
            reply_markup=main_menu_keyboard(),
            file_name=f"jadwal-{'-'.join(cmds)}.txt",
        )
        await state.db.update_schedule_last_run(schedule_id, time.time())
        if sched.once_at is not None:
            await state.db.delete_schedule(schedule_id)
            logger.info("Jadwal sekali jalan #%s (%s) terkirim lalu dihapus", sched.id, sched.name)
        else:
            logger.info("Jadwal #%s (%s) terkirim ke chat %s", sched.id, sched.name, sched.chat_id)
    except Exception:
        logger.exception("Jadwal custom #%s gagal dijalankan", schedule_id)


# ---------- JobQueue bawaan (PTB) ----------

async def collect_metrics(state: "AppState") -> None:
    """Kumpulkan satu sampel metrik dan simpan ke SQLite."""
    now = time.time()
    cpu_pct, temp = await cpu_mon.quick_sample()
    ram_pct, swap_pct, _used = await memory_mon.quick_sample()
    disk = await disk_mon.collect_disk()
    load = await cpu_mon.read_load()
    sent, recv = net_mon.read_counters()
    up_rate = 0.0
    down_rate = 0.0
    prev = state.net_prev
    if prev is not None:
        dt = now - prev[0]
        if dt > 0:
            up_rate = max(0.0, (sent - prev[1]) / dt)
            down_rate = max(0.0, (recv - prev[2]) / dt)
    state.net_prev = (now, sent, recv)
    await state.db.insert_metric(
        ts=now,
        cpu=cpu_pct,
        ram=ram_pct,
        swap=swap_pct,
        disk=disk.max_percent(),
        load1=load[0],
        temp=temp,
        net_up=up_rate,
        net_down=down_rate,
    )


async def collect_metrics_job(ctx: "ContextTypes.DEFAULT_TYPE") -> None:
    state: "AppState | None" = ctx.application.bot_data.get("state")
    if state is None:
        return
    try:
        await collect_metrics(state)
    except Exception:
        logger.exception("Kolektor metrik gagal")


async def cleanup_job(ctx: "ContextTypes.DEFAULT_TYPE") -> None:
    state: "AppState | None" = ctx.application.bot_data.get("state")
    if state is None:
        return
    try:
        days = await state.db.get_int("metric_retention_days", state.settings.metric_retention_days)
        days = max(1, min(days, 3650))
        deleted = await state.db.delete_metrics_before(time.time() - days * 86400)
        logger.info("Retensi metrik: %s baris lama dihapus (retensi %s hari)", deleted, days)
    except Exception:
        logger.exception("Pembersihan data lama gagal")


async def report_tick_job(ctx: "ContextTypes.DEFAULT_TYPE") -> None:
    state: "AppState | None" = ctx.application.bot_data.get("state")
    if state is None:
        return
    try:
        await reports.report_tick(state)
    except Exception:
        logger.exception("Tick laporan harian gagal")


def setup_jobs(app: "Application") -> None:
    """Daftarkan semua job berkala di JobQueue python-telegram-bot."""
    state: "AppState" = app.bot_data["state"]
    jq = app.job_queue
    if jq is None:
        raise RuntimeError(
            "JobQueue tidak tersedia. Install dengan: pip install 'python-telegram-bot[job-queue]'"
        )
    jq.run_repeating(collect_metrics_job, interval=state.settings.metric_interval, first=5, name="collect_metrics")
    jq.run_repeating(alerts.evaluate_alerts_job, interval=60, first=25, name="evaluate_alerts")
    jq.run_repeating(report_tick_job, interval=60, first=40, name="report_tick")
    jq.run_repeating(cleanup_job, interval=6 * 3600, first=90, name="cleanup_metrics")
    if state.settings.uptime_targets:
        jq.run_repeating(
            alerts.uptime_check_job,
            interval=state.settings.uptime_check_interval,
            first=15,
            name="uptime_checks",
        )
    logger.info(
        "JobQueue terdaftar: kolektor %ss, alert 60s, laporan tick 60s, retensi 6j, uptime %ss",
        state.settings.metric_interval,
        state.settings.uptime_check_interval if state.settings.uptime_targets else "-",
    )
