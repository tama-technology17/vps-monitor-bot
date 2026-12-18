"""Handler monitoring & kontrol service systemd (daftar, detail, log, AI, start/stop/restart)."""

from __future__ import annotations

import logging

from telegram import Update
from telegram.ext import ContextTypes

from bot.handlers import ai_chat, confirm
from bot.monitors import services as svc_mon
from bot.utils import renderers
from bot.utils.auth import check_rate, guard, state_of
from bot.utils.formatting import esc, footer
from bot.utils.keyboards import (
    log_keyboard,
    refresh_back_keyboard,
    service_detail_keyboard,
    services_list_keyboard,
)
from bot.utils.messaging import answer, render_view

logger = logging.getLogger(__name__)


def _parse_idx(settings, raw: str) -> int | None:
    try:
        idx = int(raw)
    except (TypeError, ValueError):
        return None
    if 0 <= idx < len(settings.monitored_services):
        return idx
    return None


async def show_services(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    state = state_of(ctx)
    tz = await state.tz()
    settings = state.settings
    if not settings.monitored_services:
        text = (
            "⚙️ <b>Service Systemd</b>\n\n"
            "<i>Belum ada service yang dipantau. Isi <code>MONITORED_SERVICES</code> "
            "(dan <code>CONTROLLABLE_SERVICES</code> untuk yang boleh dikontrol) di <code>.env</code>, "
            "lalu restart bot.</i>\n\n"
            f"{footer(tz)}"
        )
        await render_view(update, ctx, text, refresh_back_keyboard("nav:svc"))
        return
    try:
        statuses = await svc_mon.list_services(settings.monitored_services)
    except Exception:
        logger.exception("Gagal membaca daftar service")
        await render_view(
            update,
            ctx,
            f"⚠️ Gagal membaca status service systemd.\n\n{footer(tz)}",
            refresh_back_keyboard("nav:svc"),
        )
        return
    text = renderers.render_services(statuses, settings.controllable_services, tz)
    await render_view(update, ctx, text, services_list_keyboard(settings))


async def _show_detail(update: Update, ctx: ContextTypes.DEFAULT_TYPE, idx: int) -> None:
    state = state_of(ctx)
    tz = await state.tz()
    settings = state.settings
    name = settings.monitored_services[idx]
    try:
        status = await svc_mon.get_service_status(name)
    except svc_mon.ServiceError as exc:
        await render_view(
            update,
            ctx,
            f"⚠️ Gagal membaca status <code>{esc(name)}</code>: {esc(str(exc)[:300])}\n\n{footer(tz)}",
            refresh_back_keyboard("svc:list"),
        )
        return
    text = renderers.render_service_detail(status, name in settings.controllable_services, tz)
    await render_view(update, ctx, text, service_detail_keyboard(settings, idx))


async def cmd_services(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    if not await guard(update, ctx):
        return
    await show_services(update, ctx)


async def cb_service(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    if not await guard(update, ctx):
        return
    if query is None:
        return
    state = state_of(ctx)
    tz = await state.tz()
    settings = state.settings
    data = query.data or ""
    parts = data.split(":")
    action = parts[1] if len(parts) > 1 else "list"

    if action == "list":
        await answer(query)
        await show_services(update, ctx)
        return

    idx_raw = parts[-1] if parts else ""
    idx = _parse_idx(settings, idx_raw)
    if idx is None:
        await answer(query, "Service tidak ada di daftar pantauan.", show_alert=True)
        return
    name = settings.monitored_services[idx]

    if action == "d":
        await answer(query)
        await _show_detail(update, ctx, idx)
        return

    if action == "log":
        await answer(query)
        try:
            log_text = await svc_mon.get_service_logs(name, lines=30)
        except svc_mon.ServiceError as exc:
            await render_view(
                update,
                ctx,
                f"⚠️ Gagal membaca log <code>{esc(name)}</code>: {esc(str(exc)[:300])}\n\n{footer(tz)}",
                log_keyboard(f"svc:log:{idx}", f"svc:ai:{idx}", f"svc:d:{idx}", "⬅️ Detail Service"),
            )
            return
        text = renderers.render_service_logs(name, log_text, tz)
        await render_view(
            update,
            ctx,
            text,
            log_keyboard(f"svc:log:{idx}", f"svc:ai:{idx}", f"svc:d:{idx}", "⬅️ Detail Service"),
        )
        return

    if action == "ai":
        if not await check_rate(update, ctx, "ai"):
            return
        await answer(query)
        await ai_chat.run_log_analysis(
            update,
            ctx,
            kind="service",
            name=name,
            reload_cb=f"svc:ai:{idx}",
            back_cb=f"svc:d:{idx}",
            back_label="⬅️ Detail Service",
        )
        return

    if action == "ask":
        op = parts[2] if len(parts) > 2 else ""
        if op not in svc_mon.ALLOWED_OPS:
            await answer(query, "Operasi tidak diizinkan.", show_alert=True)
            return
        if name not in settings.controllable_services:
            await answer(
                query,
                f"Service {name} hanya dipantau. Tambahkan ke CONTROLLABLE_SERVICES di .env untuk mengontrolnya.",
                show_alert=True,
            )
            return
        await answer(query)
        human = {"start": "menjalankan", "stop": "menghentikan", "restart": "me-restart"}[op]
        await confirm.ask_confirmation(
            update,
            ctx,
            kind="service",
            op=op,
            target=name,
            description=f"Menjalankan systemctl {op} {name} ({human} service).",
            back_cb=f"svc:d:{idx}",
        )
        return

    await answer(query)
