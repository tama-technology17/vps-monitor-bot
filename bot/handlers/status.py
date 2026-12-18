"""Handler monitoring: dashboard, CPU, RAM, disk, network, uptime, dan grafik tren."""

from __future__ import annotations

import asyncio
import logging
import socket
import time
from io import BytesIO

from telegram import InputFile, InputMediaPhoto, Update
from telegram.constants import ParseMode
from telegram.error import BadRequest, TelegramError
from telegram.ext import ContextTypes

from bot.monitors import cpu as cpu_mon
from bot.monitors import disk as disk_mon
from bot.monitors import memory as memory_mon
from bot.monitors import network as net_mon
from bot.monitors import sensors as sensors_mon
from bot.monitors import uptime as uptime_mon
from bot.utils import renderers
from bot.utils.auth import guard, state_of
from bot.utils.charts import render_history_chart
from bot.utils.formatting import footer
from bot.utils.keyboards import (
    chart_keyboard,
    charts_menu_keyboard,
    dashboard_keyboard,
    main_menu_keyboard,
    refresh_back_keyboard,
)
from bot.utils.messaging import answer, render_view

logger = logging.getLogger(__name__)

RANGE_SECONDS: dict[str, int] = {"1h": 3600, "24h": 86400, "7d": 7 * 86400}
RANGE_LABELS: dict[str, str] = {"1h": "1 jam", "24h": "24 jam", "7d": "7 hari"}


# ---------- tampilan (dipanggil setelah guard / answer) ----------

async def show_status(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    state = state_of(ctx)
    tz = await state.tz()
    try:
        cpu_info, mem, disk = await asyncio.gather(
            cpu_mon.collect_cpu(top_n=0), memory_mon.collect_memory(top_n=0), disk_mon.collect_disk()
        )
        text = renderers.render_dashboard(
            cpu=cpu_info, mem=mem, disk=disk, hostname=socket.gethostname(), tz=tz
        )
        await render_view(update, ctx, text, dashboard_keyboard())
    except Exception:
        logger.exception("Gagal menampilkan dashboard")
        await render_view(
            update, ctx, f"⚠️ Gagal membaca kondisi VPS.\n\n{footer(tz)}", refresh_back_keyboard("nav:status")
        )


async def show_cpu(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    state = state_of(ctx)
    tz = await state.tz()
    try:
        text = renderers.render_cpu(await cpu_mon.collect_cpu(top_n=5), tz)
        await render_view(update, ctx, text, refresh_back_keyboard("nav:cpu"))
    except Exception:
        logger.exception("Gagal menampilkan CPU")
        await render_view(
            update, ctx, f"⚠️ Gagal membaca info CPU.\n\n{footer(tz)}", refresh_back_keyboard("nav:cpu")
        )


async def show_memory(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    state = state_of(ctx)
    tz = await state.tz()
    try:
        text = renderers.render_memory(await memory_mon.collect_memory(top_n=5), tz)
        await render_view(update, ctx, text, refresh_back_keyboard("nav:mem"))
    except Exception:
        logger.exception("Gagal menampilkan RAM")
        await render_view(
            update, ctx, f"⚠️ Gagal membaca info RAM.\n\n{footer(tz)}", refresh_back_keyboard("nav:mem")
        )


async def show_disk(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    state = state_of(ctx)
    tz = await state.tz()
    try:
        text = renderers.render_disk(await disk_mon.collect_disk(), tz)
        await render_view(update, ctx, text, refresh_back_keyboard("nav:disk"))
    except Exception:
        logger.exception("Gagal menampilkan disk")
        await render_view(
            update, ctx, f"⚠️ Gagal membaca info disk.\n\n{footer(tz)}", refresh_back_keyboard("nav:disk")
        )


async def show_network(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    state = state_of(ctx)
    tz = await state.tz()
    try:
        text = renderers.render_network(await net_mon.collect_network(sample_seconds=1.0), tz)
        await render_view(update, ctx, text, refresh_back_keyboard("nav:net"))
    except Exception:
        logger.exception("Gagal menampilkan network")
        await render_view(
            update, ctx, f"⚠️ Gagal membaca info jaringan.\n\n{footer(tz)}", refresh_back_keyboard("nav:net")
        )


async def show_sensors(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    state = state_of(ctx)
    tz = await state.tz()
    try:
        text = renderers.render_sensors(await sensors_mon.collect_sensors(), tz)
        await render_view(update, ctx, text, refresh_back_keyboard("nav:main"))
    except Exception:
        logger.exception("Gagal menampilkan suhu & fan")
        await render_view(
            update, ctx, f"⚠️ Gagal membaca sensor suhu & fan.\n\n{footer(tz)}", refresh_back_keyboard("nav:main")
        )


async def show_processes(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    state = state_of(ctx)
    tz = await state.tz()
    try:
        cpu_info, mem = await asyncio.gather(
            cpu_mon.collect_cpu(top_n=5), memory_mon.collect_memory(top_n=5)
        )
        text = renderers.render_processes(cpu_info, mem, tz)
        await render_view(update, ctx, text, refresh_back_keyboard("nav:main"))
    except Exception:
        logger.exception("Gagal menampilkan top proses")
        await render_view(
            update, ctx, f"⚠️ Gagal membaca daftar proses.\n\n{footer(tz)}", refresh_back_keyboard("nav:main")
        )


async def show_uptime(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    state = state_of(ctx)
    tz = await state.tz()
    targets = state.settings.uptime_targets
    if not targets:
        await render_view(
            update,
            ctx,
            "🛰️ <b>Uptime &amp; SSL Website</b>\n\n"
            "<i>Belum ada target uptime. Isi <code>UPTIME_TARGETS</code> di <code>.env</code> lalu restart bot.</i>\n\n"
            f"{footer(tz)}",
            refresh_back_keyboard("nav:uptime"),
        )
        return
    try:
        results = await uptime_mon.check_targets(targets)
        text = renderers.render_uptime(results, tz)
        await render_view(update, ctx, text, refresh_back_keyboard("nav:uptime"))
    except Exception:
        logger.exception("Gagal mengecek uptime")
        await render_view(
            update,
            ctx,
            f"⚠️ Gagal mengecek target uptime.\n\n{footer(tz)}",
            refresh_back_keyboard("nav:uptime"),
        )


async def show_charts_menu(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    state = state_of(ctx)
    tz = await state.tz()
    since = time.time() - 86400
    summary = await state.db.get_metric_summary(since)
    lines = [
        "📈 <b>Grafik Tren CPU &amp; RAM</b>",
        "",
        "Pilih metrik dan rentang waktu di bawah. Grafik dibuat dari riwayat metrik",
        "yang dikumpulkan otomatis tiap menit dan disimpan di SQLite.",
        "",
    ]
    if summary["count"] > 0:
        temp = f"{summary['max_temp']:.1f}°C" if summary["max_temp"] is not None else "n/a"
        lines += [
            f"📊 <b>Data 24 jam terakhir</b> ({summary['count']} sampel)",
            f"• CPU: rata-rata {summary['avg_cpu']:.1f}% · puncak {summary['max_cpu']:.1f}%",
            f"• RAM: rata-rata {summary['avg_ram']:.1f}% · puncak {summary['max_ram']:.1f}%",
            f"• Suhu maksimum: {temp}",
        ]
    else:
        lines.append("<i>Belum ada data metrik. Grafik akan tersedia beberapa saat setelah bot berjalan.</i>")
    lines += ["", footer(tz)]
    await render_view(update, ctx, "\n".join(lines), charts_menu_keyboard())


# ---------- commands ----------

async def cmd_status(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    if not await guard(update, ctx):
        return
    await show_status(update, ctx)


async def cmd_cpu(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    if not await guard(update, ctx):
        return
    await show_cpu(update, ctx)


async def cmd_ram(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    if not await guard(update, ctx):
        return
    await show_memory(update, ctx)


async def cmd_disk(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    if not await guard(update, ctx):
        return
    await show_disk(update, ctx)


async def cmd_network(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    if not await guard(update, ctx):
        return
    await show_network(update, ctx)


async def cmd_uptime(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    if not await guard(update, ctx):
        return
    await show_uptime(update, ctx)


async def cmd_suhu(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    if not await guard(update, ctx):
        return
    await show_sensors(update, ctx)


async def cmd_proses(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    if not await guard(update, ctx):
        return
    await show_processes(update, ctx)


async def cmd_charts(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    if not await guard(update, ctx):
        return
    await show_charts_menu(update, ctx)


# ---------- callback grafik ----------

async def cb_chart(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    if not await guard(update, ctx):
        return
    await answer(query)
    if query is None or query.message is None:
        return
    state = state_of(ctx)
    parts = (query.data or "").split(":")
    # format: chart:<kind>:<range> atau chart:close
    action = parts[1] if len(parts) > 1 else ""

    if action == "close":
        message = query.message
        if message.photo:
            try:
                await message.delete()
            except TelegramError:
                logger.debug("Gagal menghapus foto grafik", exc_info=True)
        else:
            await show_charts_menu(update, ctx)
        return

    kind = "mem" if action == "mem" else "cpu"
    rng = parts[2] if len(parts) > 2 else "24h"
    if rng not in RANGE_SECONDS:
        rng = "24h"
    seconds = RANGE_SECONDS[rng]
    label = RANGE_LABELS[rng]
    tz = await state.tz()
    message = query.message

    try:
        rows = await state.db.get_metrics_since(time.time() - seconds)
        title = f"Tren {'RAM' if kind == 'mem' else 'CPU'} — {label}"
        png = await asyncio.to_thread(render_history_chart, rows, kind, title, tz, seconds / 3600.0)
        caption = renderers.render_chart_caption(kind, label, rows, tz)
        keyboard = chart_keyboard(kind, rng)
        filename = f"{kind}-{rng}.png"
    except Exception:
        logger.exception("Gagal membuat grafik %s %s", kind, rng)
        await render_view(
            update,
            ctx,
            f"⚠️ Gagal membuat grafik. Coba lagi sebentar.\n\n{footer(tz)}",
            charts_menu_keyboard(),
        )
        return

    if message.photo:
        media = InputMediaPhoto(
            media=InputFile(BytesIO(png), filename=filename),
            caption=caption,
            parse_mode=ParseMode.HTML,
        )
        try:
            await query.edit_message_media(media=media, reply_markup=keyboard)
            return
        except BadRequest as exc:
            logger.debug("Edit media grafik gagal (%s); mengirim foto baru", exc)
        except TelegramError:
            logger.exception("Gagal mengedit foto grafik")
            return

    try:
        await ctx.bot.send_photo(
            chat_id=message.chat_id,
            photo=InputFile(BytesIO(png), filename=filename),
            caption=caption,
            parse_mode=ParseMode.HTML,
            reply_markup=keyboard,
        )
    except (BadRequest, TelegramError):
        logger.exception("Gagal mengirim foto grafik ke chat %s", message.chat_id)
        await render_view(
            update, ctx, f"⚠️ Gagal mengirim grafik.\n\n{footer(tz)}", main_menu_keyboard()
        )
        return
    # Pesan menu teks lama (jika ada) dihapus agar chat tetap rapi.
    if not message.photo:
        try:
            await message.delete()
        except TelegramError:
            pass
