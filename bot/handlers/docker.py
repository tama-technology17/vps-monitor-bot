"""Handler monitoring & kontrol container Docker (lihat, stats, log, image, disk, start/stop/restart)."""

from __future__ import annotations

import asyncio
import logging

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.ext import ContextTypes

from bot.handlers import ai_chat, confirm
from bot.monitors import docker as docker_mon
from bot.utils import renderers
from bot.utils.auth import check_rate, guard, state_of
from bot.utils.formatting import esc, footer
from bot.utils.keyboards import (
    container_detail_keyboard,
    containers_list_keyboard,
    log_keyboard,
    refresh_back_keyboard,
)
from bot.utils.messaging import answer, render_view

logger = logging.getLogger(__name__)


def _parse_idx(settings, raw: str) -> int | None:
    try:
        idx = int(raw)
    except (TypeError, ValueError):
        return None
    if 0 <= idx < len(settings.monitored_containers):
        return idx
    return None


def _images_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton("🔄 Refresh", callback_data="dk:images"),
                InlineKeyboardButton("⬅️ Daftar Container", callback_data="dk:list"),
            ],
            [InlineKeyboardButton("🏠 Menu Utama", callback_data="nav:main")],
        ]
    )


def _df_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton("🔄 Refresh", callback_data="dk:df"),
                InlineKeyboardButton("⬅️ Daftar Container", callback_data="dk:list"),
            ],
            [InlineKeyboardButton("🏠 Menu Utama", callback_data="nav:main")],
        ]
    )


def _unavailable_text(exc: Exception, tz) -> str:
    return (
        "🐳 <b>Docker</b>\n\n"
        f"❌ Docker tidak dapat dihubungi: <i>{esc(str(exc)[:300])}</i>\n\n"
        "Pastikan Docker daemon berjalan dan bot punya akses ke socket Docker "
        "(bot dijalankan sebagai root, atau isi <code>DOCKER_HOST</code>).\n\n"
        f"{footer(tz)}"
    )


async def show_containers(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    state = state_of(ctx)
    tz = await state.tz()
    settings = state.settings
    if not settings.monitored_containers:
        text = (
            "🐳 <b>Container Docker</b>\n\n"
            "<i>Belum ada container yang dipantau. Isi <code>MONITORED_CONTAINERS</code> "
            "(dan <code>CONTROLLABLE_CONTAINERS</code> untuk yang boleh dikontrol) di <code>.env</code>, "
            "lalu restart bot.</i>\n\n"
            f"{footer(tz)}"
        )
        await render_view(update, ctx, text, refresh_back_keyboard("nav:docker"))
        return
    try:
        containers = await docker_mon.list_containers(settings.monitored_containers, settings.docker_host)
    except docker_mon.DockerUnavailable as exc:
        await render_view(update, ctx, _unavailable_text(exc, tz), refresh_back_keyboard("nav:docker"))
        return
    except Exception:
        logger.exception("Gagal membaca daftar container")
        await render_view(
            update,
            ctx,
            f"⚠️ Gagal membaca daftar container Docker.\n\n{footer(tz)}",
            refresh_back_keyboard("nav:docker"),
        )
        return
    text = renderers.render_containers(containers, tz)
    await render_view(update, ctx, text, containers_list_keyboard(settings))


async def _show_detail(update: Update, ctx: ContextTypes.DEFAULT_TYPE, idx: int) -> None:
    state = state_of(ctx)
    tz = await state.tz()
    settings = state.settings
    name = settings.monitored_containers[idx]
    try:
        containers = await docker_mon.list_containers([name], settings.docker_host)
    except docker_mon.DockerUnavailable as exc:
        await render_view(update, ctx, _unavailable_text(exc, tz), refresh_back_keyboard("dk:list"))
        return
    container = containers[0]
    stats = None
    if container.is_running:
        try:
            stats = await docker_mon.get_container_stats(name, settings.docker_host)
        except docker_mon.DockerUnavailable:
            stats = None
        except Exception:
            logger.debug("Gagal membaca statistik container %s", name, exc_info=True)
            stats = None
    text = renderers.render_container_detail(container, stats, name in settings.controllable_containers, tz)
    await render_view(update, ctx, text, container_detail_keyboard(settings, idx))


async def cmd_docker(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    if not await guard(update, ctx):
        return
    await show_containers(update, ctx)


async def cb_docker(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    if not await guard(update, ctx):
        return
    if query is None:
        return
    state = state_of(ctx)
    tz = await state.tz()
    settings = state.settings
    parts = (query.data or "").split(":")
    action = parts[1] if len(parts) > 1 else "list"

    if action == "list":
        await answer(query)
        await show_containers(update, ctx)
        return

    if action == "images":
        await answer(query)
        try:
            images = await docker_mon.list_images(settings.docker_host)
        except docker_mon.DockerUnavailable as exc:
            await render_view(update, ctx, _unavailable_text(exc, tz), _images_keyboard())
            return
        except Exception:
            logger.exception("Gagal membaca image Docker")
            await render_view(
                update, ctx, f"⚠️ Gagal membaca daftar image.\n\n{footer(tz)}", _images_keyboard()
            )
            return
        await render_view(update, ctx, renderers.render_docker_images(images, tz), _images_keyboard())
        return

    if action == "df":
        await answer(query)
        try:
            disk = await docker_mon.docker_disk_usage(settings.docker_host)
        except docker_mon.DockerUnavailable as exc:
            await render_view(update, ctx, _unavailable_text(exc, tz), _df_keyboard())
            return
        except Exception:
            logger.exception("Gagal membaca pemakaian disk Docker")
            await render_view(
                update, ctx, f"⚠️ Gagal membaca pemakaian disk Docker.\n\n{footer(tz)}", _df_keyboard()
            )
            return
        await render_view(update, ctx, renderers.render_docker_disk(disk, tz), _df_keyboard())
        return

    idx_raw = parts[-1] if parts else ""
    idx = _parse_idx(settings, idx_raw)
    if idx is None:
        await answer(query, "Container tidak ada di daftar pantauan.", show_alert=True)
        return
    name = settings.monitored_containers[idx]

    if action == "d":
        await answer(query)
        await _show_detail(update, ctx, idx)
        return

    if action == "log":
        await answer(query)
        keys = log_keyboard(f"dk:log:{idx}", f"dk:ai:{idx}", f"dk:d:{idx}", "⬅️ Detail Container")
        try:
            log_text = await docker_mon.get_container_logs(name, tail=30, host=settings.docker_host)
        except docker_mon.DockerUnavailable as exc:
            await render_view(
                update,
                ctx,
                f"⚠️ Gagal membaca log <code>{esc(name)}</code>: {esc(str(exc)[:300])}\n\n{footer(tz)}",
                keys,
            )
            return
        await render_view(update, ctx, renderers.render_container_logs(name, log_text, tz), keys)
        return

    if action == "ai":
        if not await check_rate(update, ctx, "ai"):
            return
        await answer(query)
        await ai_chat.run_log_analysis(
            update,
            ctx,
            kind="container",
            name=name,
            reload_cb=f"dk:ai:{idx}",
            back_cb=f"dk:d:{idx}",
            back_label="⬅️ Detail Container",
        )
        return

    if action == "ask":
        op = parts[2] if len(parts) > 2 else ""
        if op not in docker_mon.ALLOWED_OPS:
            await answer(query, "Operasi tidak diizinkan.", show_alert=True)
            return
        if name not in settings.controllable_containers:
            await answer(
                query,
                f"Container {name} hanya dipantau. Tambahkan ke CONTROLLABLE_CONTAINERS di .env untuk mengontrolnya.",
                show_alert=True,
            )
            return
        await answer(query)
        human = {"start": "menjalankan", "stop": "menghentikan", "restart": "me-restart"}[op]
        await confirm.ask_confirmation(
            update,
            ctx,
            kind="container",
            op=op,
            target=name,
            description=f"Menjalankan docker {op} pada container {name} ({human} container).",
            back_cb=f"dk:d:{idx}",
        )
        return

    await answer(query)
