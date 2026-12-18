"""Pendaftaran semua handler Telegram (command, tombol inline, teks, media)."""

from __future__ import annotations

import logging

from telegram.ext import (
    Application,
    CallbackQueryHandler,
    CommandHandler,
    MessageHandler,
    filters,
)

from bot.handlers import ai_chat, confirm, docker, menu, schedule, schedule_ai, security, services, settings, status

logger = logging.getLogger(__name__)


def register_handlers(app: Application) -> None:
    """Daftarkan seluruh handler ke Application."""
    # ---- commands ----
    app.add_handler(CommandHandler("start", menu.cmd_start))
    app.add_handler(CommandHandler("menu", menu.cmd_start))
    app.add_handler(CommandHandler("help", menu.cmd_help))
    app.add_handler(CommandHandler("id", menu.cmd_id))
    app.add_handler(CommandHandler("status", status.cmd_status))
    app.add_handler(CommandHandler("cpu", status.cmd_cpu))
    app.add_handler(CommandHandler("ram", status.cmd_ram))
    app.add_handler(CommandHandler("disk", status.cmd_disk))
    app.add_handler(CommandHandler("network", status.cmd_network))
    app.add_handler(CommandHandler("uptime", status.cmd_uptime))
    app.add_handler(CommandHandler("suhu", status.cmd_suhu))
    app.add_handler(CommandHandler("proses", status.cmd_proses))
    app.add_handler(CommandHandler("grafik", status.cmd_charts))
    app.add_handler(CommandHandler("services", services.cmd_services))
    app.add_handler(CommandHandler("docker", docker.cmd_docker))
    app.add_handler(CommandHandler("security", security.cmd_security))
    app.add_handler(CommandHandler("ask", ai_chat.cmd_ask))
    app.add_handler(CommandHandler("chat", ai_chat.cmd_chat))
    app.add_handler(CommandHandler("schedule", schedule.cmd_schedule))
    app.add_handler(CommandHandler("settings", settings.cmd_settings))
    for cmd in ("stop", "cancel", "batal"):
        app.add_handler(CommandHandler(cmd, menu.cmd_stop))

    # ---- inline keyboard callbacks ----
    app.add_handler(CallbackQueryHandler(menu.cb_nav, pattern=r"^nav:"))
    app.add_handler(CallbackQueryHandler(status.cb_chart, pattern=r"^chart:"))
    app.add_handler(CallbackQueryHandler(services.cb_service, pattern=r"^svc:"))
    app.add_handler(CallbackQueryHandler(docker.cb_docker, pattern=r"^dk:"))
    app.add_handler(CallbackQueryHandler(security.cb_security, pattern=r"^sec:"))
    app.add_handler(CallbackQueryHandler(settings.cb_settings, pattern=r"^set:"))
    app.add_handler(CallbackQueryHandler(schedule_ai.cb_schedule_ai, pattern=r"^sch:ai:"))
    app.add_handler(CallbackQueryHandler(schedule.cb_schedule, pattern=r"^sch:"))
    app.add_handler(CallbackQueryHandler(confirm.cb_action, pattern=r"^act:"))
    app.add_handler(CallbackQueryHandler(ai_chat.cb_ai, pattern=r"^ai:"))

    # ---- pesan bebas & media ----
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, menu.handle_text))
    app.add_handler(MessageHandler(filters.PHOTO | filters.Document.ALL, ai_chat.handle_media))
    app.add_handler(MessageHandler(filters.COMMAND, menu.handle_unknown_command))
    logger.info("Semua handler terdaftar")
