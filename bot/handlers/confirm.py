"""Konfirmasi aksi berbahaya (Ya/Batal) dan eksekusi aksi yang sudah disetujui."""

from __future__ import annotations

import logging

from telegram import Update
from telegram.ext import ContextTypes

from bot.monitors import docker as docker_mon
from bot.monitors import services as svc_mon
from bot.scheduler.jobs import remove_cron_job
from bot.utils.auth import audit_safe, guard, state_of
from bot.utils.formatting import esc, footer
from bot.utils.keyboards import confirm_keyboard, confirm_result_keyboard, main_menu_keyboard
from bot.utils.messaging import answer, render_view

logger = logging.getLogger(__name__)

OP_LABELS = {
    "start": "▶️ Start",
    "stop": "⏹️ Stop",
    "restart": "🔄 Restart",
    "delete": "🗑️ Hapus",
}

ERROR_TEXTS = {
    "invalid": "Aksi ini sudah tidak berlaku atau sudah diproses. Ulangi dari menu.",
    "forbidden": "⛔ Aksi ini milik admin lain dan tidak bisa Anda konfirmasi.",
    "expired": "⌛ Waktu konfirmasi habis (60 detik). Silakan ulangi aksi dari menu.",
}


async def ask_confirmation(
    update: Update,
    ctx: ContextTypes.DEFAULT_TYPE,
    *,
    kind: str,
    op: str,
    target: str,
    description: str,
    back_cb: str | None,
) -> None:
    """Buat aksi tertunda lalu tampilkan layar konfirmasi Ya/Batal."""
    state = state_of(ctx)
    user = update.effective_user
    chat = update.effective_chat
    if user is None or chat is None:
        return
    action = state.pending.create(
        user_id=user.id,
        chat_id=chat.id,
        kind=kind,
        op=op,
        target=target,
        description=description,
        back_cb=back_cb,
    )
    text = (
        "⚠️ <b>Konfirmasi Aksi</b>\n\n"
        f"Aksi: <b>{esc(OP_LABELS.get(op, op))}</b>\n"
        f"Target: <code>{esc(target)}</code>\n"
        f"Keterangan: {esc(description)}\n\n"
        "⏳ Konfirmasi berlaku <b>60 detik</b>.\n"
        "Tekan <b>✅ Ya, lanjutkan</b> untuk mengeksekusi atau <b>❌ Batal</b> untuk membatalkan.\n"
        "Aksi ini akan dicatat di audit log."
    )
    await render_view(update, ctx, text, confirm_keyboard(action.token))


def _back_info(action) -> tuple[str, str]:
    if action.kind == "service":
        return (action.back_cb or "svc:list", "⬅️ Detail Service")
    if action.kind == "container":
        return (action.back_cb or "dk:list", "⬅️ Detail Container")
    if action.kind == "schedule_delete":
        return (action.back_cb or "sch:list", "⬅️ Daftar Jadwal")
    return (action.back_cb or "nav:main", "⬅️ Kembali")


async def _execute(state, action) -> tuple[bool, str]:
    """Jalankan aksi yang sudah dikonfirmasi. Mengembalikan (sukses, pesan)."""
    if action.kind == "service":
        return await svc_mon.control_service(action.target, action.op)
    if action.kind == "container":
        return await docker_mon.control_container(
            action.target, action.op, state.settings.docker_host
        )
    if action.kind == "schedule_delete":
        try:
            schedule_id = int(action.target)
        except (TypeError, ValueError):
            return False, "ID jadwal tidak valid."
        sched = await state.db.get_schedule(schedule_id)
        if sched is None:
            return False, "Jadwal sudah tidak ada di database."
        deleted = await state.db.delete_schedule(schedule_id)
        remove_cron_job(state, schedule_id)
        if not deleted:
            return False, "Jadwal gagal dihapus."
        return True, f"Jadwal '{sched.name}' ({sched.cron_expr}) dihapus."
    return False, f"Jenis aksi tidak dikenal: {action.kind}"


async def cb_action(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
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
    choice = parts[1] if len(parts) > 1 else ""
    token = parts[2] if len(parts) > 2 else ""

    if choice == "n":
        action, err = state.pending.cancel(token, user.id)
        if err:
            await answer(query, ERROR_TEXTS.get(err, "Aksi tidak valid."), show_alert=True)
            return
        await answer(query, "Dibatalkan")
        assert action is not None
        await audit_safe(
            state, user.id, user.username, "cancel", f"{action.kind}:{action.op}", action.target, "cancelled"
        )
        back_cb, back_label = _back_info(action)
        text = (
            "❌ <b>Aksi dibatalkan</b>\n\n"
            f"Aksi: {esc(OP_LABELS.get(action.op, action.op))}\n"
            f"Target: <code>{esc(action.target)}</code>\n\n"
            "Tidak ada perubahan yang dilakukan.\n\n"
            f"{footer(tz)}"
        )
        await render_view(update, ctx, text, confirm_result_keyboard(back_cb, back_label))
        return

    if choice != "y":
        await answer(query)
        return

    action, err = state.pending.take(token, user.id)
    if err:
        await answer(query, ERROR_TEXTS.get(err, "Aksi tidak valid."), show_alert=True)
        return
    assert action is not None
    await answer(query, "⏳ Menjalankan aksi...")

    # Tampilkan status sementara di pesan yang sama.
    busy = (
        f"⏳ <b>Menjalankan {esc(OP_LABELS.get(action.op, action.op))}...</b>\n\n"
        f"Target: <code>{esc(action.target)}</code>\n"
        "Mohon tunggu sebentar."
    )
    await render_view(update, ctx, busy, None)

    audit_action = f"{action.kind}_{action.op}"
    try:
        ok, message = await _execute(state, action)
    except Exception as exc:
        logger.exception("Aksi %s pada %s gagal", audit_action, action.target)
        ok, message = False, f"Terjadi kesalahan: {type(exc).__name__}: {str(exc)[:200]}"

    message = (message or "").strip()
    await audit_safe(
        state,
        user.id,
        user.username,
        audit_action,
        action.target,
        message,
        "ok" if ok else "failed",
    )

    back_cb, back_label = _back_info(action)
    icon = "✅" if ok else "❌"
    title = "Berhasil" if ok else "Gagal"
    body = esc(message[:900]) if message else ("Aksi selesai." if ok else "Tidak ada detail error.")
    text = (
        f"{icon} <b>{title}: {esc(OP_LABELS.get(action.op, action.op))}</b>\n\n"
        f"Target: <code>{esc(action.target)}</code>\n"
        f"Detail: <i>{body}</i>\n\n"
        f"{footer(tz)}"
    )
    try:
        await render_view(update, ctx, text, confirm_result_keyboard(back_cb, back_label))
    except Exception:
        logger.exception("Gagal menampilkan hasil aksi")
        chat_id = query.message.chat_id if query.message else (update.effective_chat.id if update.effective_chat else None)
        if chat_id is not None:
            try:
                await ctx.bot.send_message(
                    chat_id=chat_id,
                    text=text,
                    parse_mode="HTML",
                    reply_markup=main_menu_keyboard(),
                )
            except Exception:
                logger.exception("Gagal mengirim hasil aksi ke chat %s", chat_id)
