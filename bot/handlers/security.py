"""Handler halaman keamanan: login SSH terakhir, percobaan login gagal, user aktif."""

from __future__ import annotations

import logging

from telegram import Update
from telegram.ext import ContextTypes

from bot.monitors import security as sec_mon
from bot.utils import renderers
from bot.utils.auth import guard, state_of
from bot.utils.formatting import footer
from bot.utils.keyboards import refresh_back_keyboard
from bot.utils.messaging import answer, render_view

logger = logging.getLogger(__name__)


async def show_security(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    state = state_of(ctx)
    tz = await state.tz()
    try:
        info = await sec_mon.collect_security()
    except Exception:
        logger.exception("Gagal mengumpulkan info keamanan")
        await render_view(
            update,
            ctx,
            f"⚠️ Gagal membaca informasi keamanan.\n\n{footer(tz)}",
            refresh_back_keyboard("nav:sec"),
        )
        return
    await render_view(update, ctx, renderers.render_security(info, tz), refresh_back_keyboard("nav:sec"))


async def cmd_security(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    if not await guard(update, ctx):
        return
    await show_security(update, ctx)


async def cb_security(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    if not await guard(update, ctx):
        return
    await answer(query)
    await show_security(update, ctx)
