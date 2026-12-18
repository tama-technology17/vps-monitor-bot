"""Menu utama, routing navigasi, router teks bebas, dan bantuan."""

from __future__ import annotations

import logging
import socket
import time

from telegram import Update
from telegram.ext import ContextTypes

from bot.handlers import ai_chat, docker, schedule, schedule_ai, security, services, settings, status
from bot.utils.auth import guard, state_of
from bot.utils.formatting import esc, footer
from bot.utils.keyboards import help_keyboard, main_menu_keyboard
from bot.utils.messaging import answer, render_view

logger = logging.getLogger(__name__)

HELP_TEXT = """📖 <b>Bantuan VPS Monitor Bot</b>

<b>Perintah utama</b>
• /start atau /menu — buka menu utama
• /help — bantuan ini
• /id — tampilkan Telegram ID Anda (untuk ADMIN_IDS)

<b>Monitoring</b>
• /status — dashboard ringkas (CPU, RAM, disk, uptime, load)
• /cpu — detail CPU, per core, suhu, top 5 proses
• /ram — RAM &amp; swap + top 5 proses
• /disk — partisi, inode, I/O disk
• /network — kecepatan realtime, total traffic, port listening
• /services — status service systemd (detail, log, kontrol)
• /docker — container Docker (detail, stats, log, image, disk)
• /security — login SSH terakhir, login gagal, user aktif
• /uptime — cek website: status code, response time, SSL
• /suhu — suhu CPU & kecepatan fan (bila sensor tersedia)
• /proses — top proses berdasarkan pemakaian CPU & RAM
• /grafik — grafik tren CPU/RAM 1 jam, 24 jam, 7 hari

<b>AI Assistant</b>
• /ask &lt;pertanyaan&gt; — tanya sekali jalan, dijawab dari data VPS nyata
• /chat — masuk mode chat bebas (bisa kirim gambar, file teks/log, PDF)
• /stop — keluar dari mode chat AI / batalkan input

<b>Otomasi</b>
• /schedule — tambah jadwal lewat AI (mis. <i>"Jam 12:40, info cpu, ram"</i>, <i>"sekali jalan nanti jam 3 sore cek web dan fan"</i>) atau setup manual, lihat &amp; hapus jadwal custom
• /settings — threshold alert, jam laporan, timezone, retensi, cooldown

<b>Perintah tidak dikenal?</b> /batal membatalkan proses input yang sedang berjalan.

<i>Bot ini hanya menyarankan lewat AI. Restart/stop service, restart container, dan hapus jadwal selalu lewat tombol konfirmasi Ya/Batal dan tercatat di audit log.</i>"""


async def _main_text(state) -> str:
    tz = await state.tz()
    return (
        "🖥️ <b>VPS Monitor</b>\n"
        f"Host: <code>{esc(socket.gethostname())}</code>\n\n"
        "Pilih kategori di bawah untuk memantau server:\n"
        "📊 Dashboard · 🖥️ CPU · 🧠 RAM · 💾 Disk · 🌐 Network\n"
        "⚙️ Service · 🐳 Docker · 🔐 Keamanan · 🛰️ Uptime · 📈 Grafik\n\n"
        "🤖 AI siap menganalisis kondisi VPS berdasarkan data nyata.\n"
        "⚠️ Aksi berbahaya selalu meminta konfirmasi.\n\n"
        f"{footer(tz)}"
    )


async def cmd_start(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    if not await guard(update, ctx):
        return
    state = state_of(ctx)
    ctx.user_data.pop("awaiting", None)
    ctx.user_data.pop("schedule_ai_plan", None)
    ctx.user_data["chat_mode"] = False
    user = update.effective_user
    name = esc(user.first_name or "Admin") if user else "Admin"
    tz = await state.tz()
    text = (
        f"👋 Halo, <b>{name}</b>!\n\n"
        f"🖥️ Saya bot pemantau VPS <code>{esc(socket.gethostname())}</code>.\n"
        "Tekan salah satu tombol di bawah untuk mulai memantau.\n"
        "Ketik /help untuk daftar lengkap perintah.\n\n"
        f"{footer(tz)}"
    )
    await render_view(update, ctx, text, main_menu_keyboard())


async def cmd_help(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    if not await guard(update, ctx):
        return
    await render_view(update, ctx, HELP_TEXT, help_keyboard())


async def cmd_id(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    """Tidak butuh whitelist: hanya menampilkan ID pengirim untuk membantu setup .env."""
    user = update.effective_user
    chat = update.effective_chat
    if user is None or chat is None:
        return
    text = (
        "🆔 <b>Informasi ID Telegram</b>\n"
        f"• User ID Anda: <code>{user.id}</code>\n"
        f"• Chat ID ini: <code>{chat.id}</code>\n\n"
        "Masukkan User ID Anda ke <code>ADMIN_IDS</code> di <code>.env</code> agar bisa memakai bot."
    )
    await ctx.bot.send_message(chat_id=chat.id, text=text, parse_mode="HTML")


async def cmd_stop(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    if not await guard(update, ctx):
        return
    awaiting = ctx.user_data.pop("awaiting", None)
    ctx.user_data.pop("schedule_ai_plan", None)
    was_chat = bool(ctx.user_data.get("chat_mode"))
    ctx.user_data["chat_mode"] = False
    if was_chat:
        text = "👋 <b>Mode chat AI dinonaktifkan.</b>"
    elif awaiting is not None:
        text = "❌ <b>Input dibatalkan.</b>"
    else:
        text = "✅ <b>Tidak ada proses yang sedang berjalan.</b>"
    state = state_of(ctx)
    tz = await state.tz()
    await render_view(update, ctx, text + "\n\nPilih menu:", main_menu_keyboard())


async def cb_nav(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    if not await guard(update, ctx):
        return
    if query is None:
        return
    dest = (query.data or "nav:main").split(":", 1)[-1]
    if dest == "ai":
        # analyze_vps menangani check_rate (bucket ai) dan answer-nya sendiri.
        await ai_chat.analyze_vps(update, ctx)
        return
    await answer(query)
    state = state_of(ctx)
    try:
        if dest == "main":
            await render_view(update, ctx, await _main_text(state), main_menu_keyboard())
        elif dest == "status":
            await status.show_status(update, ctx)
        elif dest == "cpu":
            await status.show_cpu(update, ctx)
        elif dest == "mem":
            await status.show_memory(update, ctx)
        elif dest == "disk":
            await status.show_disk(update, ctx)
        elif dest == "net":
            await status.show_network(update, ctx)
        elif dest == "svc":
            await services.show_services(update, ctx)
        elif dest == "docker":
            await docker.show_containers(update, ctx)
        elif dest == "sec":
            await security.show_security(update, ctx)
        elif dest == "uptime":
            await status.show_uptime(update, ctx)
        elif dest == "chart":
            await status.show_charts_menu(update, ctx)
        elif dest == "chat":
            await ai_chat.start_chat_mode(update, ctx)
        elif dest == "settings":
            await settings.show_settings(update, ctx)
        elif dest == "schedule":
            await schedule.show_schedule_menu(update, ctx)
        elif dest == "help":
            await render_view(update, ctx, HELP_TEXT, help_keyboard())
        else:
            await render_view(update, ctx, "❓ Menu tidak dikenal.", main_menu_keyboard())
    except Exception:
        logger.exception("Gagal membuka menu %s", dest)
        await render_view(
            update, ctx, "⚠️ Terjadi kesalahan saat membuka menu ini. Coba lagi sebentar.", main_menu_keyboard()
        )


async def handle_text(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    """Router pesan teks: input setting/jadwal → chat AI → petunjuk menu."""
    if not await guard(update, ctx):
        return
    message = update.effective_message
    if message is None or not (message.text or "").strip():
        return
    text = (message.text or "").strip()

    awaiting = ctx.user_data.get("awaiting")
    if isinstance(awaiting, dict):
        if time.time() - float(awaiting.get("ts", 0)) > 300:
            ctx.user_data.pop("awaiting", None)
            await message.reply_text(
                "⌛ Sesi input sudah kedaluwarsa (lebih dari 5 menit). Silakan ulangi dari menu.",
                reply_markup=main_menu_keyboard(),
            )
            return
        kind = awaiting.get("kind")
        if kind == "setting":
            await settings.handle_setting_input(update, ctx, awaiting, text)
            return
        if kind == "schedule":
            await schedule.handle_schedule_input(update, ctx, awaiting, text)
            return
        if kind == "schedule_ai":
            await schedule_ai.handle_ai_input(update, ctx, awaiting, text)
            return
        ctx.user_data.pop("awaiting", None)

    if ctx.user_data.get("chat_mode"):
        await ai_chat.handle_chat_text(update, ctx)
        return

    await message.reply_text(
        "ℹ️ Ketik /menu untuk membuka menu utama, atau /help untuk bantuan.",
        reply_markup=main_menu_keyboard(),
    )


async def handle_unknown_command(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    if not await guard(update, ctx):
        return
    message = update.effective_message
    if message is None:
        return
    await message.reply_text(
        "❓ Perintah tidak dikenal. Ketik /help untuk melihat daftar perintah, atau /batal untuk membatalkan input.",
        reply_markup=main_menu_keyboard(),
    )
