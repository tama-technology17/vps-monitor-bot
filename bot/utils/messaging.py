"""Helper pengiriman pesan Telegram: edit di tempat, pecah pesan panjang, kirim sebagai file."""

from __future__ import annotations

import html
import logging
import re
from io import BytesIO

from telegram import InputFile, InlineKeyboardMarkup, LinkPreviewOptions, Message, Update
from telegram.constants import ParseMode
from telegram.error import BadRequest, TelegramError
from telegram.ext import ContextTypes

from bot.utils.formatting import split_html

logger = logging.getLogger(__name__)

CHUNK_LIMIT = 3900
MAX_CHUNKS = 3
_TAG_STRIP_RE = re.compile(r"<[^>]+>")
NO_PREVIEW = LinkPreviewOptions(is_disabled=True)


def html_to_plain(text: str) -> str:
    return html.unescape(_TAG_STRIP_RE.sub("", text))


async def _send_as_file(
    bot, chat_id: int, text: str, reply_markup: InlineKeyboardMarkup | None, file_name: str
) -> list[Message]:
    plain = html_to_plain(text)
    data = plain.encode("utf-8")
    document = InputFile(BytesIO(data), filename=file_name)
    try:
        sent = await bot.send_document(
            chat_id=chat_id,
            document=document,
            caption="📄 Pesan terlalu panjang, dikirim sebagai file.",
            reply_markup=reply_markup,
        )
        return [sent]
    except TelegramError:
        logger.exception("Gagal mengirim file ke chat %s", chat_id)
        return []


async def send_long(
    bot,
    chat_id: int,
    text: str,
    *,
    reply_markup: InlineKeyboardMarkup | None = None,
    file_name: str = "pesan.txt",
) -> list[Message]:
    """Kirim teks HTML; pecah otomatis bila > 4096, atau kirim sebagai file bila terlalu panjang."""
    chunks = split_html(text, CHUNK_LIMIT)
    if not chunks:
        return []
    if len(chunks) > MAX_CHUNKS or len(text) > 16000:
        return await _send_as_file(bot, chat_id, text, reply_markup, file_name)
    sent_messages: list[Message] = []
    for idx, chunk in enumerate(chunks):
        try:
            sent = await bot.send_message(
                chat_id=chat_id,
                text=chunk,
                parse_mode=ParseMode.HTML,
                reply_markup=reply_markup if idx == 0 else None,
                link_preview_options=NO_PREVIEW,
            )
            sent_messages.append(sent)
        except TelegramError:
            logger.exception("Gagal mengirim pesan ke chat %s (bagian %s)", chat_id, idx + 1)
            break
    return sent_messages


async def render_view(
    update: Update,
    ctx: ContextTypes.DEFAULT_TYPE,
    text: str,
    keyboard: InlineKeyboardMarkup | None = None,
    *,
    file_name: str = "pesan.txt",
) -> None:
    """Tampilkan layar: edit pesan lama kalau berasal dari tombol, kirim baru kalau dari command."""
    query = update.callback_query
    if query is not None:
        try:
            await query.edit_message_text(
                text=text,
                parse_mode=ParseMode.HTML,
                reply_markup=keyboard,
                link_preview_options=NO_PREVIEW,
            )
            return
        except BadRequest as exc:
            if "not modified" in str(exc).lower():
                return
            logger.debug("Edit pesan gagal (%s); mengirim pesan baru", exc)
        chat = query.message.chat if query.message else update.effective_chat
        if chat is None:
            return
        try:
            await query.message.delete()
        except (TelegramError, AttributeError):
            pass
        await send_long(ctx.bot, chat.id, text, reply_markup=keyboard, file_name=file_name)
        return
    chat = update.effective_chat
    if chat is None:
        return
    await send_long(ctx.bot, chat.id, text, reply_markup=keyboard, file_name=file_name)


async def show_loading(update: Update, ctx: ContextTypes.DEFAULT_TYPE, text: str) -> tuple[int, int] | None:
    """Tampilkan pesan 'sedang memproses' dan kembalikan (chat_id, message_id) untuk diedit nanti."""
    query = update.callback_query
    if query is not None:
        try:
            await query.edit_message_text(text=text, parse_mode=ParseMode.HTML, link_preview_options=NO_PREVIEW)
            if query.message is not None:
                return query.message.chat_id, query.message.message_id
            return None
        except BadRequest as exc:
            if "not modified" in str(exc).lower() and query.message is not None:
                return query.message.chat_id, query.message.message_id
        except TelegramError:
            logger.debug("Gagal edit pesan loading", exc_info=True)
    chat = update.effective_chat
    if chat is None:
        return None
    try:
        sent = await ctx.bot.send_message(
            chat_id=chat.id, text=text, parse_mode=ParseMode.HTML, link_preview_options=NO_PREVIEW
        )
        return chat.id, sent.message_id
    except TelegramError:
        logger.exception("Gagal mengirim pesan loading ke chat %s", chat.id)
        return None


async def finish_ref(
    ctx: ContextTypes.DEFAULT_TYPE,
    ref: tuple[int, int] | None,
    text: str,
    keyboard: InlineKeyboardMarkup | None = None,
    *,
    file_name: str = "pesan.txt",
) -> None:
    """Edit pesan loading dengan hasil akhir; sisa bagian panjang dikirim sebagai pesan lanjutan."""
    if ref is None:
        return
    chat_id, message_id = ref
    chunks = split_html(text, CHUNK_LIMIT)
    if not chunks:
        return
    if len(chunks) > MAX_CHUNKS or len(text) > 16000:
        try:
            await ctx.bot.edit_message_text(
                chat_id=chat_id,
                message_id=message_id,
                text="📄 Jawaban terlalu panjang, dikirim sebagai file di bawah ini.",
                parse_mode=ParseMode.HTML,
                link_preview_options=NO_PREVIEW,
            )
        except TelegramError:
            pass
        await _send_as_file(ctx.bot, chat_id, text, keyboard, file_name)
        return
    try:
        await ctx.bot.edit_message_text(
            chat_id=chat_id,
            message_id=message_id,
            text=chunks[0],
            parse_mode=ParseMode.HTML,
            reply_markup=keyboard,
            link_preview_options=NO_PREVIEW,
        )
    except BadRequest as exc:
        if "not modified" in str(exc).lower():
            return
        logger.debug("Edit hasil gagal (%s); mengirim pesan baru", exc)
        await send_long(ctx.bot, chat_id, text, reply_markup=keyboard, file_name=file_name)
        return
    except TelegramError:
        logger.exception("Gagal mengedit pesan hasil di chat %s", chat_id)
        return
    for extra in chunks[1:]:
        await send_long(ctx.bot, chat_id, extra)


async def answer(query, text: str | None = None, show_alert: bool = False) -> None:
    """Answer callback query tanpa melempar error (query bisa sudah kedaluwarsa)."""
    if query is None:
        return
    try:
        await query.answer(text, show_alert=show_alert)
    except TelegramError:
        pass
