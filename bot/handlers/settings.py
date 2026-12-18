"""Handler pengaturan: threshold, jam laporan, timezone, retensi, cooldown, toggle alert."""

from __future__ import annotations

import logging
import time
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from telegram import Update
from telegram.ext import ContextTypes

from bot.scheduler.jobs import reschedule_all_cron
from bot.utils.auth import audit_safe, guard, state_of
from bot.utils.formatting import esc, footer
from bot.utils.keyboards import (
    input_cancel_keyboard,
    main_menu_keyboard,
    settings_keyboard,
    timezone_keyboard,
)
from bot.utils.messaging import answer, render_view

logger = logging.getLogger(__name__)

# key -> (label, tipe, min, max, satuan)
EDITABLE: dict[str, tuple[str, str, float, float, str]] = {
    "threshold_cpu": ("Ambang CPU", "float", 1, 100, "%"),
    "threshold_ram": ("Ambang RAM", "float", 1, 100, "%"),
    "threshold_disk": ("Ambang Disk", "float", 1, 100, "%"),
    "threshold_temp": ("Ambang Suhu CPU", "float", 30, 115, "°C"),
    "report_hour": ("Jam Laporan Harian", "int", 0, 23, "jam"),
    "metric_retention_days": ("Retensi Metrik", "int", 1, 90, "hari"),
    "alert_cooldown_minutes": ("Cooldown Alert", "int", 1, 1440, "menit"),
}

TOGGLES: dict[str, str] = {
    "alerts_enabled": "Alert otomatis",
    "report_enabled": "Laporan harian",
    "alert_ai_analysis": "Analisis AI pada alert",
}

INPUT_HINTS: dict[str, str] = {
    "threshold_cpu": "angka 1–100 (persen), contoh: <code>85</code>",
    "threshold_ram": "angka 1–100 (persen), contoh: <code>85</code>",
    "threshold_disk": "angka 1–100 (persen), contoh: <code>90</code>",
    "threshold_temp": "angka 30–115 (°C), contoh: <code>80</code>",
    "report_hour": "angka 0–23 (jam dalam timezone Anda), contoh: <code>7</code>",
    "metric_retention_days": "angka 1–90 (hari), contoh: <code>7</code>",
    "alert_cooldown_minutes": "angka 1–1440 (menit), contoh: <code>30</code>",
    "timezone": "nama zona IANA, contoh: <code>Asia/Jakarta</code>, <code>Asia/Makassar</code>, <code>UTC</code>",
}


def _num(raw: str) -> str:
    return str(int(raw)) if float(raw).is_integer() else f"{float(raw):g}"


def parse_setting_value(key: str, text: str) -> tuple[bool, str, str]:
    """Validasi input nilai setting. Mengembalikan (ok, pesan, nilai_tersimpan)."""
    spec = EDITABLE.get(key)
    if spec is None:
        return False, "Pengaturan tidak dikenal.", ""
    label, kind, minimum, maximum, unit = spec
    raw = text.strip().replace(",", ".")
    try:
        value = int(raw) if kind == "int" else float(raw)
    except ValueError:
        return False, f"{label} harus berupa angka. Contoh: {INPUT_HINTS.get(key, '85')}", ""
    if not minimum <= value <= maximum:
        return (
            False,
            f"{label} harus di antara {minimum:g} dan {maximum:g} {unit}. Kirim angka lain.",
            "",
        )
    stored = str(int(value)) if float(value).is_integer() else f"{float(value):g}"
    shown = f"{stored}{unit}" if unit in ("%", "°C") else f"{stored} {unit}"
    return True, f"{label} disimpan: <b>{esc(shown)}</b>", stored


def parse_timezone(text: str) -> tuple[bool, str, str]:
    name = text.strip()
    if not name or len(name) > 64 or " " in name:
        return False, "Nama timezone tidak valid. Contoh: <code>Asia/Jakarta</code>", ""
    try:
        ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError, KeyError):
        return (
            False,
            f"Timezone <code>{esc(name)}</code> tidak dikenal. Gunakan nama IANA seperti "
            "<code>Asia/Jakarta</code>, <code>Asia/Makassar</code>, <code>Asia/Jayapura</code>, atau <code>UTC</code>.",
            "",
        )
    return True, f"Timezone disimpan: <b>{esc(name)}</b>", name


async def settings_view(state) -> tuple[str, dict[str, str]]:
    values = await state.db.get_all_settings()
    tz = await state.tz()
    tz_name = await state.db.get_setting("timezone") or state.settings.timezone
    on = lambda key: "✅ Aktif" if values.get(key, "1") == "1" else "❌ Nonaktif"  # noqa: E731
    ai_status = (
        f"aktif ({esc(', '.join(p.name for p in state.settings.ai_providers))})"
        if state.settings.ai_enabled and state.settings.ai_providers
        else "nonaktif (isi API key di .env)"
    )
    lines = [
        "⚙️ <b>Pengaturan Bot</b>",
        "",
        "<b>🔔 Notifikasi</b>",
        f"• Alert otomatis: {on('alerts_enabled')}",
        f"• Laporan harian: {on('report_enabled')} · jam <b>{esc(values.get('report_hour', '7'))}:00</b>",
        f"• AI pada alert: {on('alert_ai_analysis')}",
        f"• Cooldown alert: <b>{esc(values.get('alert_cooldown_minutes', '30'))} menit</b>",
        "",
        "<b>📏 Ambang Alert</b>",
        f"• CPU ≥ <b>{esc(values.get('threshold_cpu', '85'))}%</b> · RAM ≥ <b>{esc(values.get('threshold_ram', '85'))}%</b>",
        f"• Disk ≥ <b>{esc(values.get('threshold_disk', '90'))}%</b> · Suhu ≥ <b>{esc(values.get('threshold_temp', '80'))}°C</b>",
        "",
        "<b>🗄️ Data &amp; Waktu</b>",
        f"• Timezone: <b>{esc(tz_name)}</b>",
        f"• Retensi metrik: <b>{esc(values.get('metric_retention_days', str(state.settings.metric_retention_days)))} hari</b>",
        f"• Kolektor metrik: tiap <b>{state.settings.metric_interval} detik</b> (dari .env)",
        "",
        f"🤖 <b>AI:</b> {ai_status}",
        "",
        "<i>Tekan tombol untuk mengubah. Perubahan tersimpan langsung di database.</i>",
        "",
        footer(tz),
    ]
    return "\n".join(lines), values


async def show_settings(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    state = state_of(ctx)
    text, values = await settings_view(state)
    await render_view(update, ctx, text, settings_keyboard(values))


async def cmd_settings(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    if not await guard(update, ctx):
        return
    ctx.user_data.pop("awaiting", None)
    ctx.user_data["chat_mode"] = False
    await show_settings(update, ctx)


async def cb_settings(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    if not await guard(update, ctx):
        return
    if query is None or update.effective_user is None:
        await answer(query)
        return
    state = state_of(ctx)
    user = update.effective_user
    tz = await state.tz()
    ctx.user_data.pop("awaiting", None)
    parts = (query.data or "").split(":")
    action = parts[1] if len(parts) > 1 else "menu"

    if action == "menu":
        await answer(query)
        await show_settings(update, ctx)
        return

    if action == "t":
        key = parts[2] if len(parts) > 2 else ""
        if key not in TOGGLES:
            await answer(query, "Pengaturan tidak dikenal.", show_alert=True)
            return
        current = await state.db.get_bool(key, True)
        new_value = "0" if current else "1"
        await state.db.set_setting(key, new_value)
        await audit_safe(state, user.id, user.username, "setting_toggle", key, new_value)
        await answer(query, f"{TOGGLES[key]}: {'AKTIF' if new_value == '1' else 'NONAKTIF'}")
        await show_settings(update, ctx)
        return

    if action == "e":
        key = parts[2] if len(parts) > 2 else ""
        if key == "timezone":
            await answer(query)
            text = (
                "🌍 <b>Pilih Timezone</b>\n\n"
                "Timezone memengaruhi jam laporan harian, jadwal custom, dan tampilan waktu.\n"
                f"Saat ini: <b>{esc(await state.db.get_setting('timezone') or state.settings.timezone)}</b>\n\n"
                "Pilih salah satu di bawah atau tekan <b>Zona lain (ketik)</b>."
            )
            await render_view(update, ctx, text, timezone_keyboard())
            return
        if key not in EDITABLE:
            await answer(query, "Pengaturan tidak dikenal.", show_alert=True)
            return
        await answer(query)
        label = EDITABLE[key][0]
        ctx.user_data["awaiting"] = {"kind": "setting", "key": key, "ts": time.time()}
        text = (
            f"✏️ <b>Ubah {esc(label)}</b>\n\n"
            f"Kirim nilai baru sebagai pesan teks: {INPUT_HINTS.get(key, '')}.\n"
            "Ketik /batal atau tekan tombol Batal untuk membatalkan.\n\n"
            f"{footer(tz)}"
        )
        await render_view(update, ctx, text, input_cancel_keyboard())
        return

    if action == "z":
        zone = ":".join(parts[2:]) if len(parts) > 2 else ""
        if not zone:
            await answer(query, "Timezone tidak valid.", show_alert=True)
            return
        if zone == "custom":
            await answer(query)
            ctx.user_data["awaiting"] = {"kind": "setting", "key": "timezone", "ts": time.time()}
            text = (
                "🌍 <b>Timezone Kustom</b>\n\n"
                f"Kirim nama zona IANA sebagai pesan teks: {INPUT_HINTS['timezone']}.\n"
                "Ketik /batal atau tekan tombol Batal untuk membatalkan.\n\n"
                f"{footer(tz)}"
            )
            await render_view(update, ctx, text, input_cancel_keyboard())
            return
        ok, message, stored = parse_timezone(zone)
        if not ok:
            await answer(query, "Timezone tidak dikenal.", show_alert=True)
            return
        old = await state.db.get_setting("timezone") or state.settings.timezone
        await state.db.set_setting("timezone", stored)
        await reschedule_all_cron(state)
        await audit_safe(state, user.id, user.username, "setting_change", "timezone", f"{old} -> {stored}")
        await answer(query, f"Timezone diubah ke {stored}")
        await show_settings(update, ctx)
        return

    await answer(query)
    await show_settings(update, ctx)


async def handle_setting_input(
    update: Update, ctx: ContextTypes.DEFAULT_TYPE, awaiting: dict, text: str
) -> None:
    """Proses pesan teks yang berisi nilai setting baru."""
    message = update.effective_message
    if message is None or update.effective_user is None:
        return
    state = state_of(ctx)
    user = update.effective_user
    ctx.user_data.pop("awaiting", None)
    key = str(awaiting.get("key") or "")
    tz = await state.tz()

    if key == "timezone":
        ok, message_text, stored = parse_timezone(text)
        if not ok:
            ctx.user_data["awaiting"] = {"kind": "setting", "key": key, "ts": time.time()}
            await message.reply_text(
                f"⚠️ {message_text}\n\nCoba kirim lagi atau ketik /batal.",
                parse_mode="HTML",
                reply_markup=input_cancel_keyboard(),
            )
            return
        old = await state.db.get_setting("timezone") or state.settings.timezone
        await state.db.set_setting("timezone", stored)
        try:
            await reschedule_all_cron(state)
        except Exception:
            logger.exception("Gagal menjadwalkan ulang cron setelah perubahan timezone")
        await audit_safe(state, user.id, user.username, "setting_change", "timezone", f"{old} -> {stored}")
        await message.reply_text(f"✅ {message_text}", parse_mode="HTML")
        await show_settings(update, ctx)
        return

    ok, message_text, stored = parse_setting_value(key, text)
    if not ok:
        ctx.user_data["awaiting"] = {"kind": "setting", "key": key, "ts": time.time()}
        await message.reply_text(
            f"⚠️ {esc(message_text)}\n\nCoba kirim lagi atau ketik /batal.",
            parse_mode="HTML",
            reply_markup=input_cancel_keyboard(),
        )
        return
    await state.db.set_setting(key, stored)
    await audit_safe(state, user.id, user.username, "setting_change", key, stored)
    await message.reply_text(
        f"✅ {message_text}\n\n{footer(tz)}",
        parse_mode="HTML",
        reply_markup=main_menu_keyboard(),
    )
    await show_settings(update, ctx)
