"""Handler jadwal custom (/schedule): wizard tambah, daftar, hapus dengan konfirmasi, cron APScheduler."""

from __future__ import annotations

import logging
import time
from datetime import datetime

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.ext import ContextTypes

from bot.handlers import confirm
from bot.scheduler.jobs import add_cron_job, next_run_time, validate_cron
from bot.scheduler.reports import (
    COMMAND_KEYS,
    COMMAND_LABELS,
    commands_label,
    normalize_command,
    parse_commands,
)
from bot.utils.auth import audit_safe, guard, state_of
from bot.utils.formatting import esc, fmt_dt, footer, truncate
from bot.utils.keyboards import (
    CRON_PRESETS,
    cron_presets_keyboard,
    schedule_command_keyboard,
    schedule_menu_keyboard,
)
from bot.utils.messaging import answer, render_view

logger = logging.getLogger(__name__)

MAX_NAME_LEN = 40


def cancel_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([[InlineKeyboardButton("❌ Batal", callback_data="sch:cancel")]])


_cancel_keyboard = cancel_keyboard


def _list_buttons(schedules) -> list[tuple[int, str]]:
    return [(s.id, truncate(s.name, 24)) for s in schedules]


def begin_manual_state(ctx: ContextTypes.DEFAULT_TYPE) -> None:
    """Siapkan wizard manual di langkah 1/3 (nama jadwal)."""
    ctx.user_data.pop("schedule_ai_plan", None)
    ctx.user_data["awaiting"] = {"kind": "schedule", "step": "name", "ts": time.time(), "data": {}}


def manual_step_name_text(tz, notice: str | None = None) -> str:
    body = (
        "➕ <b>Tambah Jadwal Custom (Manual)</b> <i>(langkah 1/3)</i>\n\n"
        "Kirim <b>nama jadwal</b> sebagai pesan teks (maksimal 40 karakter), "
        "contoh: <code>Laporan pagi</code>.\n\n"
        "Ketik /batal atau tekan tombol Batal untuk membatalkan.\n\n"
        f"{footer(tz)}"
    )
    return f"{notice}\n\n{body}" if notice else body


async def start_manual_wizard(
    update: Update, ctx: ContextTypes.DEFAULT_TYPE, notice: str | None = None
) -> None:
    state = state_of(ctx)
    tz = await state.tz()
    begin_manual_state(ctx)
    await render_view(update, ctx, manual_step_name_text(tz, notice), _cancel_keyboard())


async def register_schedule(
    state,
    *,
    chat_id: int,
    user_id: int,
    username: str | None,
    name: str,
    cron_expr: str,
    command: str,
    via_ai: bool = False,
    once_at: float | None = None,
) -> tuple[int | None, str]:
    """Validasi ulang, simpan jadwal ke SQLite, daftarkan ke scheduler, dan catat audit log."""
    clean_name = " ".join((name or "").split())
    if not clean_name or len(clean_name) > MAX_NAME_LEN:
        return None, f"Nama jadwal harus 1–{MAX_NAME_LEN} karakter."
    cmds = parse_commands(command)
    if not cmds:
        return None, "Perintah preset tidak valid."
    cmds_str = ",".join(cmds)
    tz = await state.tz()
    tz_label = getattr(tz, "key", None) or "UTC"
    if once_at is not None:
        if once_at <= time.time():
            return None, "Waktu sekali jalan sudah lewat. Pilih waktu di masa depan."
        cron_clean = ""
        when_text = datetime.fromtimestamp(once_at, tz=tz).strftime("%d-%m-%Y %H:%M")
        audit_when = f"sekali {when_text}"
    else:
        ok, detail = validate_cron(cron_expr, tz)
        if not ok:
            return None, detail
        cron_clean = " ".join((cron_expr or "").split())
        audit_when = cron_clean
    schedule_id = await state.db.add_schedule(
        chat_id=chat_id,
        user_id=user_id,
        name=clean_name,
        cron_expr=cron_clean,
        command=cmds_str,
        once_at=once_at,
    )
    sched = await state.db.get_schedule(schedule_id)
    if sched is not None:
        try:
            await add_cron_job(state, sched)
        except Exception as exc:
            logger.exception("Gagal mendaftarkan job cron untuk jadwal #%s", schedule_id)
            await state.db.delete_schedule(schedule_id)
            return None, f"Gagal mendaftarkan jadwal ke scheduler: {str(exc)[:200]}"
    audit_detail = f"{audit_when} /{cmds_str}" + (" (via AI)" if via_ai else "")
    await audit_safe(state, user_id, username, "schedule_add", f"#{schedule_id} {clean_name}", audit_detail)
    return schedule_id, ""


def saved_schedule_text(sched, tz) -> str:
    tz_label = esc(getattr(tz, "key", None) or "UTC")
    cmds = parse_commands(sched.command) or []
    if cmds:
        cmd_lines = "\n".join(
            f"   • {esc(COMMAND_LABELS.get(c, '/' + c))}" for c in cmds
        )
    else:
        cmd_lines = f"   • <code>/{esc(sched.command)}</code>"
    if sched.once_at is not None:
        when_text = fmt_dt(sched.once_at, tz, "%d-%m-%Y %H:%M")
        schedule_lines = (
            f"• Sekali jalan: <b>{when_text}</b> ({tz_label})\n"
            f"• Perintah:\n{cmd_lines}\n"
            "• Jadwal akan dihapus otomatis setelah terkirim"
        )
    else:
        nxt = next_run_time(sched.cron_expr, tz)
        next_text = nxt.strftime("%d-%m-%Y %H:%M") if nxt else "-"
        schedule_lines = (
            f"• Cron: <code>{esc(sched.cron_expr)}</code>\n"
            f"• Perintah:\n{cmd_lines}\n"
            f"• Berikutnya: <b>{next_text}</b> ({tz_label})"
        )
    return (
        "✅ <b>Jadwal Custom Disimpan</b>\n\n"
        f"• Nama: <b>{esc(sched.name)}</b>\n"
        f"{schedule_lines}\n"
        "• Tujuan: chat ini\n\n"
        "<i>Jadwal tersimpan di SQLite dan tetap aktif setelah bot restart.</i>\n\n"
        f"{footer(tz)}"
    )


async def show_schedule_menu(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    state = state_of(ctx)
    tz = await state.tz()
    try:
        schedules = await state.db.list_schedules()
    except Exception:
        logger.exception("Gagal membaca daftar jadwal")
        await render_view(
            update, ctx, f"⚠️ Gagal membaca daftar jadwal.\n\n{footer(tz)}", _cancel_keyboard()
        )
        return
    tz_label = getattr(tz, "key", None) or str(tz)
    lines = [
        "🗓️ <b>Jadwal Custom</b>",
        "",
        "Buat jadwal laporan otomatis: ceritakan permintaan Anda ke <b>🤖 AI</b> (mis. "
        "<i>\"Jam 12:40, info cpu, ram\"</i>) atau gunakan <b>🛠️ Setup Manual</b>.",
        f"Timezone: <b>{esc(tz_label)}</b> · Interval minimal 5 menit.",
        "",
    ]
    if not schedules:
        lines.append("<i>Belum ada jadwal custom. Tekan 🤖 Tambah dengan AI untuk membuat.</i>")
    else:
        lines.append(f"<b>Daftar jadwal ({len(schedules)})</b>")
        for s in schedules:
            if s.once_at is not None:
                next_text = fmt_dt(s.once_at, tz, "%d-%m-%Y %H:%M") + " (sekali)"
                expr_text = "sekali jalan"
            else:
                nxt = next_run_time(s.cron_expr, tz)
                next_text = nxt.strftime("%d-%m-%Y %H:%M") if nxt else "tidak valid"
                expr_text = s.cron_expr
            last_text = fmt_dt(s.last_run_at, tz, "%d-%m-%Y %H:%M") if s.last_run_at else "belum pernah"
            active = "🟢" if s.enabled else "⚪"
            lines += [
                f"{active} <b>#{s.id} {esc(s.name)}</b>",
                f"   <code>{esc(expr_text)}</code> → <code>{esc(commands_label(s.command))}</code>",
                f"   ⏭️ Berikutnya: {next_text} · Terakhir: {last_text}",
            ]
    lines += ["", "<i>Tekan tombol 🗑️ di bawah untuk menghapus jadwal (wajib konfirmasi).</i>", "", footer(tz)]
    await render_view(update, ctx, "\n".join(lines), schedule_menu_keyboard(_list_buttons(schedules)))


async def cmd_schedule(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    if not await guard(update, ctx):
        return
    ctx.user_data.pop("awaiting", None)
    ctx.user_data.pop("schedule_ai_plan", None)
    ctx.user_data["chat_mode"] = False
    await show_schedule_menu(update, ctx)


async def cb_schedule(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    if not await guard(update, ctx):
        return
    if query is None or update.effective_user is None:
        await answer(query)
        return
    state = state_of(ctx)
    user = update.effective_user
    tz = await state.tz()
    parts = (query.data or "").split(":")
    action = parts[1] if len(parts) > 1 else "list"
    awaiting = ctx.user_data.get("awaiting")

    def active_awaiting() -> dict | None:
        if not isinstance(awaiting, dict) or awaiting.get("kind") != "schedule":
            return None
        if time.time() - float(awaiting.get("ts", 0)) > 300:
            return None
        return awaiting

    if action == "cancel":
        ctx.user_data.pop("awaiting", None)
        ctx.user_data.pop("schedule_ai_plan", None)
        await answer(query, "Dibatalkan")
        await show_schedule_menu(update, ctx)
        return

    if action == "list":
        ctx.user_data.pop("awaiting", None)
        ctx.user_data.pop("schedule_ai_plan", None)
        await answer(query)
        await show_schedule_menu(update, ctx)
        return

    if action == "add":
        begin_manual_state(ctx)
        await answer(query)
        await render_view(update, ctx, manual_step_name_text(tz), _cancel_keyboard())
        return

    if action == "askdel":
        try:
            schedule_id = int(parts[2]) if len(parts) > 2 else -1
        except (TypeError, ValueError):
            schedule_id = -1
        sched = await state.db.get_schedule(schedule_id) if schedule_id > 0 else None
        if sched is None:
            await answer(query, "Jadwal tidak ditemukan (mungkin sudah dihapus).", show_alert=True)
            return
        await answer(query)
        await confirm.ask_confirmation(
            update,
            ctx,
            kind="schedule_delete",
            op="delete",
            target=str(sched.id),
            description=(
                f"Menghapus jadwal '{sched.name}' ("
                + (f"sekali jalan: {fmt_dt(sched.once_at, tz, '%d-%m-%Y %H:%M')}" if sched.once_at is not None else f"cron: {sched.cron_expr}")
                + f", perintah: {commands_label(sched.command)}). Jadwal akan berhenti mengirim."
            ),
            back_cb="sch:list",
        )
        return

    if action == "cron":
        pending = active_awaiting()
        if pending is None or pending.get("step") != "cron":
            await answer(
                query,
                "Sesi input sudah berakhir. Mulai lagi dengan menekan ➕ Tambah Jadwal.",
                show_alert=True,
            )
            await show_schedule_menu(update, ctx)
            return
        try:
            idx = int(parts[2]) if len(parts) > 2 else -1
        except (TypeError, ValueError):
            idx = -1
        if not 0 <= idx < len(CRON_PRESETS):
            await answer(query, "Preset tidak dikenal.", show_alert=True)
            return
        label, expr = CRON_PRESETS[idx]
        ok, detail = validate_cron(expr, tz)
        if not ok:
            await answer(query, f"Preset tidak valid: {detail}", show_alert=True)
            return
        await answer(query, f"Preset dipilih: {label}")
        data = dict(pending.get("data") or {})
        data["cron_expr"] = " ".join(expr.split())
        ctx.user_data["awaiting"] = {
            "kind": "schedule",
            "step": "command",
            "ts": time.time(),
            "data": data,
        }
        name = str(data.get("name") or "-")
        text = (
            "➕ <b>Tambah Jadwal Custom</b> <i>(langkah 3/3)</i>\n\n"
            f"Nama: <b>{esc(name)}</b>\n"
            f"Cron: <code>{esc(data['cron_expr'])}</code> ({esc(label)})\n\n"
            "Pilih <b>perintah</b> yang akan dijalankan dan dikirim ke chat ini:"
        )
        await render_view(update, ctx, text, schedule_command_keyboard())
        return

    if action == "cmd":
        pending = active_awaiting()
        if pending is None or pending.get("step") != "command":
            await answer(
                query,
                "Sesi input sudah berakhir. Mulai lagi dengan menekan ➕ Tambah Jadwal.",
                show_alert=True,
            )
            await show_schedule_menu(update, ctx)
            return
        command = normalize_command(parts[2] if len(parts) > 2 else "")
        data = dict(pending.get("data") or {})
        name = str(data.get("name") or "").strip()
        cron_expr = str(data.get("cron_expr") or "").strip()
        if command is None or command not in COMMAND_KEYS:
            await answer(query, "Perintah tidak dikenal.", show_alert=True)
            return
        if not name or not cron_expr:
            await answer(query, "Data jadwal tidak lengkap. Ulangi dari awal.", show_alert=True)
            return
        chat_id = query.message.chat_id if query.message else (update.effective_chat.id if update.effective_chat else None)
        if chat_id is None:
            await answer(query, "Chat tidak ditemukan.", show_alert=True)
            return
        # Validasi ulang sebelum menyimpan (jaga-jaga bila timezone berubah).
        schedule_id, error = await register_schedule(
            state,
            chat_id=chat_id,
            user_id=user.id,
            username=user.username,
            name=name,
            cron_expr=cron_expr,
            command=command,
            via_ai=False,
        )
        if schedule_id is None:
            ctx.user_data.pop("awaiting", None)
            await answer(query, "Gagal menyimpan jadwal.", show_alert=True)
            schedules = await state.db.list_schedules()
            await render_view(
                update,
                ctx,
                f"⚠️ {esc(error)}\n\n{footer(tz)}",
                schedule_menu_keyboard(_list_buttons(schedules)),
            )
            return
        ctx.user_data.pop("awaiting", None)
        await answer(query, "Jadwal disimpan")
        schedules = await state.db.list_schedules()
        sched = await state.db.get_schedule(schedule_id)
        text = saved_schedule_text(sched, tz) if sched is not None else "✅ Jadwal disimpan."
        await render_view(update, ctx, text, schedule_menu_keyboard(_list_buttons(schedules)))
        return

    await answer(query)
    await show_schedule_menu(update, ctx)


async def handle_schedule_input(
    update: Update, ctx: ContextTypes.DEFAULT_TYPE, awaiting: dict, text: str
) -> None:
    """Proses langkah wizard jadwal yang berupa teks (nama & ekspresi cron)."""
    message = update.effective_message
    if message is None:
        return
    state = state_of(ctx)
    tz = await state.tz()
    step = awaiting.get("step")
    data = dict(awaiting.get("data") or {})
    clean = " ".join(text.strip().split())

    if step == "name":
        if not clean or len(clean) > MAX_NAME_LEN:
            ctx.user_data["awaiting"] = {"kind": "schedule", "step": "name", "ts": time.time(), "data": data}
            await message.reply_text(
                f"⚠️ Nama jadwal harus 1–{MAX_NAME_LEN} karakter. Kirim nama lain atau ketik /batal.",
                parse_mode="HTML",
                reply_markup=_cancel_keyboard(),
            )
            return
        data["name"] = clean
        ctx.user_data["awaiting"] = {"kind": "schedule", "step": "cron", "ts": time.time(), "data": data}
        await message.reply_text(
            "➕ <b>Tambah Jadwal Custom</b> <i>(langkah 2/3)</i>\n\n"
            f"Nama: <b>{esc(clean)}</b>\n\n"
            "Sekarang kirim <b>ekspresi cron 5 field</b> (menit jam tanggal bulan hari), "
            "atau pilih salah satu preset di bawah.\n\n"
            "Contoh:\n"
            "• <code>0 8 * * *</code> — tiap hari pukul 08:00\n"
            "• <code>*/15 * * * *</code> — tiap 15 menit\n"
            "• <code>0 9 * * mon</code> — tiap Senin pukul 09:00\n\n"
            "Gunakan nama hari bahasa Inggris: <code>sun, mon, tue, wed, thu, fri, sat</code> "
            "(rentang mis. <code>mon-fri</code>). Minimal interval 5 menit. Ketik /batal untuk membatalkan.",
            parse_mode="HTML",
            reply_markup=cron_presets_keyboard(),
        )
        return

    if step == "cron":
        ok, detail = validate_cron(clean, tz)
        if not ok:
            ctx.user_data["awaiting"] = {"kind": "schedule", "step": "cron", "ts": time.time(), "data": data}
            await message.reply_text(
                f"⚠️ {esc(detail)}\n\nKirim ekspresi cron lain atau pilih preset di bawah. Ketik /batal untuk membatalkan.",
                parse_mode="HTML",
                reply_markup=cron_presets_keyboard(),
            )
            return
        data["cron_expr"] = " ".join(clean.split())
        ctx.user_data["awaiting"] = {"kind": "schedule", "step": "command", "ts": time.time(), "data": data}
        await message.reply_text(
            "➕ <b>Tambah Jadwal Custom</b> <i>(langkah 3/3)</i>\n\n"
            f"Nama: <b>{esc(str(data.get('name') or '-'))}</b>\n"
            f"Cron: <code>{esc(data['cron_expr'])}</code>\n"
            f"✅ {esc(detail)}\n\n"
            "Pilih <b>perintah</b> yang akan dijalankan dan dikirim ke chat ini:",
            parse_mode="HTML",
            reply_markup=schedule_command_keyboard(),
        )
        return

    ctx.user_data.pop("awaiting", None)
    await message.reply_text(
        "ℹ️ Sesi jadwal tidak dikenal. Mulai lagi lewat /schedule.",
        parse_mode="HTML",
    )
