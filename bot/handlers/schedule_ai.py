"""Wizard jadwal via AI: percakapan bebas, klarifikasi, ringkasan + tombol Simpan, fallback manual."""

from __future__ import annotations

import asyncio
import json
import logging
import time
from datetime import datetime

from telegram import Update
from telegram.ext import ContextTypes

from bot.ai.client import AIResult, REASONING_MIN_TOKENS
from bot.handlers import schedule
from bot.handlers.schedule import (
    _list_buttons,
    begin_manual_state,
    cancel_keyboard,
    manual_step_name_text,
    register_schedule,
    saved_schedule_text,
    start_manual_wizard,
)
from bot.scheduler.ai_plan import (
    PlanValidationError,
    SchedulePlan,
    build_planner_prompt,
    parse_plan,
)
from bot.scheduler.jobs import next_run_time
from bot.scheduler.reports import COMMAND_LABELS, parse_commands
from bot.utils.auth import check_rate, guard, state_of
from bot.utils.formatting import esc, footer, truncate
from bot.utils.keyboards import (
    schedule_ai_confirm_keyboard,
    schedule_ai_session_keyboard,
    schedule_menu_keyboard,
)
from bot.utils.messaging import answer, finish_ref, render_view, show_loading

logger = logging.getLogger(__name__)

MAX_AI_TURNS = 6
PLAN_TTL = 600.0


def _ai_ready(state) -> bool:
    return bool(state.settings.ai_enabled and state.ai.providers)


def _tz_name(tz) -> str:
    return getattr(tz, "key", None) or datetime.now(tz).tzname() or "UTC"


def _plan_summary_text(plan: SchedulePlan, tz, next_text: str) -> str:
    cmd_lines = "\n".join(
        f"   • {esc(COMMAND_LABELS.get(c, '/' + c))}" for c in plan.commands
    )
    desc = f"\n• Keterangan: {esc(plan.schedule_desc)}" if plan.schedule_desc else ""
    if plan.once_at:
        when_line = (
            f"• Sekali jalan: <b>{next_text}</b> ({esc(_tz_name(tz))}){desc}\n"
            "• Setelah terkirim, jadwal dihapus otomatis"
        )
    else:
        when_line = (
            f"• Cron: <code>{esc(plan.cron_expr)}</code>{desc}\n"
            f"• Berikutnya: <b>{next_text}</b> ({esc(_tz_name(tz))})"
        )
    return (
        "📋 <b>Usulan Jadwal dari AI</b>\n\n"
        f"• Nama: <b>{esc(plan.name)}</b>\n"
        f"• Perintah:\n{cmd_lines}\n"
        f"{when_line}\n"
        "• Tujuan: chat ini\n\n"
        "<i>Jadwal belum disimpan. Periksa ringkasan ini, lalu tekan ✅ Simpan "
        "atau ✏️ Ubah bila ada yang perlu dikoreksi.</i>\n\n"
        f"{footer(tz)}"
    )


async def _send_or_finish(update, ctx, ref, text: str, keyboard) -> None:
    if ref is not None:
        await finish_ref(ctx, ref, text, keyboard)
    else:
        await render_view(update, ctx, text, keyboard)


async def _fallback_manual_after_ai(update, ctx, notice: str, ref=None) -> None:
    """Bersihkan sesi AI lalu buka wizard manual langkah 1/3 (mengedit pesan loading bila ada)."""
    ctx.user_data.pop("awaiting", None)
    ctx.user_data.pop("schedule_ai_plan", None)
    state = state_of(ctx)
    tz = await state.tz()
    begin_manual_state(ctx)
    text = manual_step_name_text(tz, notice)
    await _send_or_finish(update, ctx, ref, text, cancel_keyboard())


async def _fallback_manual_from_callback(update, ctx, notice: str) -> None:
    await start_manual_wizard(update, ctx, notice)


async def cb_schedule_ai(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    if not await guard(update, ctx):
        return
    user = update.effective_user
    if query is None or user is None:
        await answer(query)
        return
    state = state_of(ctx)
    tz = await state.tz()
    parts = (query.data or "").split(":")
    action = parts[2] if len(parts) > 2 else ""

    if action == "start":
        if not _ai_ready(state):
            await answer(query)
            await _fallback_manual_from_callback(
                update,
                ctx,
                "⚠️ AI belum dikonfigurasi atau dinonaktifkan. Beralih ke setup manual.",
            )
            return
        ctx.user_data.pop("schedule_ai_plan", None)
        ctx.user_data["awaiting"] = {
            "kind": "schedule_ai",
            "history": [],
            "turns": 0,
            "ts": time.time(),
        }
        await answer(query)
        text = (
            "🤖 <b>Tambah Jadwal dengan AI</b>\n\n"
            "Ceritakan jadwal yang Anda inginkan dalam bahasa sehari-hari, contoh:\n"
            "• <code>Jam 12:40, info cpu, ram</code>\n"
            "• <code>Setiap hari jam 7 pagi kirim status</code>\n"
            "• <code>Senin–Jumat jam 8 pagi info disk dan network</code>\n"
            "• <code>Nanti jam 3 sore sekali jalan cek web, uptime, dan fan</code>\n"
            "• <code>Setiap 15 menit laporan proses teratas</code>\n\n"
            "Perintah yang bisa dijadwalkan: /status, /cpu, /ram, /disk, /network, "
            "/services, /docker, /security, /uptime, /suhu, /proses. "
            "Jadwal berulang maupun sekali jalan didukung.\n\n"
            "Jika ada yang ambigu, AI akan bertanya balik (mis. setiap hari atau hari tertentu). "
            "Hasilnya ditampilkan sebagai ringkasan dengan tombol ✅ Simpan.\n\n"
            "Ketik /batal untuk membatalkan.\n\n"
            f"{footer(tz)}"
        )
        await render_view(update, ctx, text, schedule_ai_session_keyboard())
        return

    if action == "manual":
        await answer(query, "Setup manual")
        await _fallback_manual_from_callback(
            update, ctx, "🛠️ <b>Setup Manual</b> — lengkapi jadwal lewat 3 langkah berikut."
        )
        return

    plan_data = ctx.user_data.get("schedule_ai_plan")

    def current_plan() -> dict | None:
        if not isinstance(plan_data, dict):
            return None
        if time.time() - float(plan_data.get("ts", 0)) > PLAN_TTL:
            return None
        if int(plan_data.get("user_id", -1)) != user.id:
            return None
        return plan_data

    if action == "save":
        plan = current_plan()
        if plan is None:
            ctx.user_data.pop("schedule_ai_plan", None)
            await answer(
                query,
                "Usulan jadwal tidak ditemukan atau sudah kedaluwarsa. Mulai lagi lewat /schedule.",
                show_alert=True,
            )
            await schedule.show_schedule_menu(update, ctx)
            return
        chat_id = query.message.chat_id if query.message else (
            update.effective_chat.id if update.effective_chat else None
        )
        if chat_id is None or int(plan.get("chat_id", -1)) != chat_id:
            await answer(query, "Usulan ini bukan untuk chat ini.", show_alert=True)
            return
        cmds = parse_commands(plan.get("commands"))
        if not cmds:
            await answer(query)
            await _fallback_manual_from_callback(
                update,
                ctx,
                "⚠️ Perintah dari AI tidak valid. Beralih ke setup manual.",
            )
            return
        once_raw = plan.get("once_at")
        once_ts = float(once_raw) if once_raw not in (None, "") else None
        schedule_id, error = await register_schedule(
            state,
            chat_id=chat_id,
            user_id=user.id,
            username=user.username,
            name=str(plan.get("name") or ""),
            cron_expr=str(plan.get("cron_expr") or ""),
            command=",".join(cmds),
            via_ai=True,
            once_at=once_ts,
        )
        if schedule_id is None:
            if error.startswith("Gagal mendaftarkan"):
                ctx.user_data.pop("schedule_ai_plan", None)
                await answer(query, "Gagal mendaftarkan jadwal.", show_alert=True)
                schedules = await state.db.list_schedules()
                await render_view(
                    update,
                    ctx,
                    f"⚠️ {esc(error)}\n\n{footer(tz)}",
                    schedule_menu_keyboard(_list_buttons(schedules)),
                )
                return
            await answer(query)
            await _fallback_manual_from_callback(
                update,
                ctx,
                "⚠️ Jadwal dari AI tidak valid. Beralih ke setup manual.",
            )
            return
        ctx.user_data.pop("schedule_ai_plan", None)
        await answer(query, "Jadwal disimpan")
        schedules = await state.db.list_schedules()
        sched = await state.db.get_schedule(schedule_id)
        text = saved_schedule_text(sched, tz) if sched is not None else "✅ Jadwal disimpan."
        await render_view(update, ctx, text, schedule_menu_keyboard(_list_buttons(schedules)))
        return

    if action == "edit":
        plan = current_plan()
        if plan is None:
            ctx.user_data.pop("schedule_ai_plan", None)
            await answer(
                query,
                "Usulan jadwal tidak ditemukan atau sudah kedaluwarsa. Mulai lagi lewat /schedule.",
                show_alert=True,
            )
            await schedule.show_schedule_menu(update, ctx)
            return
        history = list(plan.get("history") or [])
        turns = int(plan.get("turns", 1))
        ctx.user_data.pop("schedule_ai_plan", None)
        ctx.user_data["awaiting"] = {
            "kind": "schedule_ai",
            "history": history,
            "turns": turns,
            "ts": time.time(),
        }
        await answer(query)
        text = (
            "✏️ <b>Ubah Usulan Jadwal</b>\n\n"
            "Kirim perubahan yang Anda inginkan, contoh: <i>\"ganti jadi jam 13:00\"</i> "
            "atau <i>\"tambahkan disk\"</i>.\n\n"
            "Ketik /batal untuk membatalkan.\n\n"
            f"{footer(tz)}"
        )
        await render_view(update, ctx, text, schedule_ai_session_keyboard())
        return

    await answer(query)
    await schedule.show_schedule_menu(update, ctx)


async def handle_ai_input(
    update: Update, ctx: ContextTypes.DEFAULT_TYPE, awaiting: dict, text: str
) -> None:
    """Proses satu pesan pengguna dalam sesi perencanaan jadwal via AI."""
    message = update.effective_message
    user = update.effective_user
    chat = update.effective_chat
    if message is None or user is None or chat is None:
        return
    state = state_of(ctx)
    tz = await state.tz()

    if not _ai_ready(state):
        await _fallback_manual_after_ai(
            update,
            ctx,
            "⚠️ AI belum dikonfigurasi atau dinonaktifkan. Beralih ke setup manual.",
            None,
        )
        return
    if not await check_rate(update, ctx, "ai"):
        return

    turns = int(awaiting.get("turns", 0))
    if turns >= MAX_AI_TURNS:
        await _fallback_manual_after_ai(
            update,
            ctx,
            f"⚠️ Sesi AI mencapai batas {MAX_AI_TURNS} putaran. Beralih ke setup manual.",
            None,
        )
        return

    user_text = truncate(" ".join(text.split()), 1000)
    if not user_text:
        return
    history = list(awaiting.get("history") or [])
    ref = await show_loading(update, ctx, "🤖 <b>AI sedang menyusun jadwal...</b>")

    now = datetime.now(tz)
    system_extra = build_planner_prompt(now, tz)
    timeout = state.settings.ai_timeout * 2 + 20
    try:
        result = await asyncio.wait_for(
            state.ai.ask(
                user_text=user_text,
                history=history,
                allow_tools=False,
                fallback_context="",
                system_extra=system_extra,
                max_tokens=REASONING_MIN_TOKENS,
                temperature=0.2,
                tz=tz,
            ),
            timeout=timeout,
        )
    except asyncio.TimeoutError:
        result = AIResult(error="Permintaan AI melebihi batas waktu.")
    except Exception as exc:
        logger.exception("Permintaan AI jadwal gagal")
        result = AIResult(error=f"Terjadi kesalahan internal: {type(exc).__name__}")

    if not result.ok:
        logger.info("Perencana jadwal AI gagal: %s", result.error)
        await _fallback_manual_after_ai(
            update,
            ctx,
            f"⚠️ AI gagal memproses permintaan jadwal ({esc(result.error or 'tidak diketahui')}). "
            "Beralih ke setup manual.",
            ref,
        )
        return

    try:
        plan = parse_plan(result.text, tz)
    except PlanValidationError as exc:
        logger.info("Balasan AI jadwal tidak valid: %s", exc)
        await _fallback_manual_after_ai(
            update,
            ctx,
            f"⚠️ Balasan AI tidak bisa dipahami ({esc(str(exc))}). Beralih ke setup manual.",
            ref,
        )
        return

    history.append({"role": "user", "content": user_text})
    history.append(
        {
            "role": "assistant",
            "content": truncate(json.dumps(plan.as_payload(), ensure_ascii=False), 1500),
        }
    )
    turns += 1

    if plan.status == "need_info":
        ctx.user_data["awaiting"] = {
            "kind": "schedule_ai",
            "history": history,
            "turns": turns,
            "ts": time.time(),
        }
        out = (
            "🤖 <b>AI butuh klarifikasi</b>\n\n"
            f"{esc(plan.message)}\n\n"
            "<i>Balas pertanyaan di atas, atau ketik /batal.</i>\n\n"
            f"{footer(tz)}"
        )
        await _send_or_finish(update, ctx, ref, out, schedule_ai_session_keyboard())
        return

    if plan.status == "unsupported":
        ctx.user_data["awaiting"] = {
            "kind": "schedule_ai",
            "history": history,
            "turns": turns,
            "ts": time.time(),
        }
        out = (
            "⚠️ <b>Permintaan belum bisa dijadwalkan</b>\n\n"
            f"{esc(plan.message)}\n\n"
            "<i>Kirim permintaan lain untuk merevisi, atau pilih Setup Manual.</i>\n\n"
            f"{footer(tz)}"
        )
        await _send_or_finish(update, ctx, ref, out, schedule_ai_session_keyboard())
        return

    if plan.once_at:
        try:
            next_dt = datetime.fromisoformat(plan.once_at)
        except ValueError:
            next_dt = None
        once_ts = next_dt.timestamp() if next_dt is not None else None
    else:
        next_dt = next_run_time(plan.cron_expr, tz)
        once_ts = None
    if next_dt is None:
        await _fallback_manual_after_ai(
            update,
            ctx,
            "⚠️ Jadwal dari AI tidak dapat dihitung. Beralih ke setup manual.",
            ref,
        )
        return

    ctx.user_data.pop("awaiting", None)
    ctx.user_data["schedule_ai_plan"] = {
        "name": plan.name,
        "cron_expr": plan.cron_expr,
        "once_at": once_ts,
        "commands": list(plan.commands),
        "schedule_desc": plan.schedule_desc,
        "history": history,
        "turns": turns,
        "chat_id": chat.id,
        "user_id": user.id,
        "ts": time.time(),
    }
    out = _plan_summary_text(plan, tz, next_dt.strftime("%d-%m-%Y %H:%M"))
    await _send_or_finish(update, ctx, ref, out, schedule_ai_confirm_keyboard())
