"""Whitelist admin, rate limit per user, dan formatter log yang meredaksi secret."""

from __future__ import annotations

import logging
import math
import time
from collections import deque
from typing import TYPE_CHECKING, Any

from telegram import Update
from telegram.error import TelegramError
from telegram.ext import ContextTypes

from bot.utils.formatting import redact

if TYPE_CHECKING:  # pragma: no cover
    from bot.state import AppState

DENIED_TEXT = "⛔ Maaf, Anda tidak diizinkan memakai bot ini."


class RateLimiter:
    """Sliding-window rate limiter per (user, bucket)."""

    def __init__(self, limits: dict[str, tuple[int, float]]) -> None:
        self._limits = limits
        self._events: dict[tuple[int, str], deque[float]] = {}

    def allow(self, user_id: int, bucket: str = "action", now: float | None = None) -> tuple[bool, float]:
        """Kembalikan (boleh?, sisa tunggu dalam detik)."""
        limit, window = self._limits.get(bucket, (30, 30.0))
        current = time.monotonic() if now is None else now
        key = (user_id, bucket)
        events = self._events.get(key)
        if events is None:
            events = deque()
            self._events[key] = events
        cutoff = current - window
        while events and events[0] <= cutoff:
            events.popleft()
        if len(events) >= limit:
            retry = max(1.0, window - (current - events[0]))
            return False, retry
        events.append(current)
        if len(self._events) > 4000:
            self._prune(cutoff)
        return True, 0.0

    def _prune(self, cutoff: float) -> None:
        stale = [key for key, ev in self._events.items() if not ev or ev[-1] <= cutoff]
        for key in stale:
            self._events.pop(key, None)

    def reset(self, user_id: int | None = None) -> None:
        if user_id is None:
            self._events.clear()
            return
        for key in [k for k in self._events if k[0] == user_id]:
            self._events.pop(key, None)


class RedactFilter(logging.Filter):
    """Filter logging yang meredaksi token/password sebelum ditulis ke log."""

    def filter(self, record: logging.LogRecord) -> bool:
        try:
            record.msg = redact(record.getMessage())
            record.args = None
        except Exception:  # pragma: no cover - jangan pernah mematikan logging
            pass
        return True


class RedactingFormatter(logging.Formatter):
    """Formatter yang juga meredaksi teks traceback."""

    def formatException(self, ei: Any) -> str:  # noqa: N802 (mengikuti API logging)
        return redact(super().formatException(ei))

    def format(self, record: logging.LogRecord) -> str:
        return redact(super().format(record))


async def _deny(update: Update, text: str) -> None:
    query = update.callback_query
    if query is not None:
        try:
            await query.answer(text, show_alert=True)
            return
        except TelegramError:
            pass
    message = update.effective_message
    if message is not None:
        try:
            await message.reply_text(text)
        except TelegramError:
            pass


def _get_state(ctx: ContextTypes.DEFAULT_TYPE) -> "AppState | None":
    return ctx.application.bot_data.get("state")


def state_of(ctx: ContextTypes.DEFAULT_TYPE) -> "AppState":
    """Ambil AppState dari bot_data (dipasang di post_init)."""
    state: "AppState | None" = ctx.application.bot_data.get("state")
    if state is None:
        raise RuntimeError("AppState belum diinisialisasi")
    return state


async def audit_safe(
    state: "AppState",
    user_id: int,
    username: str | None,
    action: str,
    target: str = "",
    detail: str = "",
    status: str = "ok",
) -> None:
    """Tulis audit log tanpa pernah melempar exception ke handler."""
    try:
        await state.db.add_audit(
            user_id=user_id,
            username=username or "",
            action=action,
            target=target[:200],
            detail=redact(detail)[:500],
            status=status,
        )
    except Exception:  # pragma: no cover
        logging.getLogger(__name__).exception("Gagal menulis audit log")


async def guard(update: Update, ctx: ContextTypes.DEFAULT_TYPE, bucket: str = "action") -> bool:
    """Pastikan pengirim adalah admin dan belum melewati rate limit."""
    user = update.effective_user
    state = _get_state(ctx)
    if user is None or state is None:
        return False
    if not state.settings.is_admin(user.id):
        await audit_safe(state, user.id, user.username, "unauthorized", str(update.effective_chat.id if update.effective_chat else ""), "", "denied")
        await _deny(update, DENIED_TEXT)
        return False
    allowed, retry = state.limiter.allow(user.id, bucket)
    if not allowed:
        await _deny(update, f"⏳ Terlalu banyak permintaan. Coba lagi dalam {max(1, math.ceil(retry))} detik.")
        return False
    return True


async def check_rate(update: Update, ctx: ContextTypes.DEFAULT_TYPE, bucket: str) -> bool:
    """Cek rate limit saja (dipakai untuk bucket AI setelah lolos guard)."""
    user = update.effective_user
    state = _get_state(ctx)
    if user is None or state is None:
        return False
    allowed, retry = state.limiter.allow(user.id, bucket)
    if not allowed:
        await _deny(update, f"⏳ Terlalu banyak permintaan AI. Coba lagi dalam {max(1, math.ceil(retry))} detik.")
        return False
    return True
