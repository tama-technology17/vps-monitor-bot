"""Entry point bot VPS Monitor: logging, inisialisasi, polling, dan cleanup yang aman.

Jalankan dengan:  python -m bot.main
"""

from __future__ import annotations

import asyncio
import logging
import os
import sys
import time
from logging.handlers import RotatingFileHandler
from pathlib import Path

# Pastikan matplotlib (cache font) punya direktori yang bisa ditulis, sebelum diimpor.
os.environ.setdefault("MPLCONFIGDIR", str(Path.home() / ".cache" / "matplotlib"))

from telegram import BotCommand, Update  # noqa: E402
from telegram.error import Conflict, NetworkError, TelegramError  # noqa: E402
from telegram.ext import Application, ContextTypes  # noqa: E402

from bot.ai.client import AIClient  # noqa: E402
from bot.config import ConfigError, Settings, load_settings  # noqa: E402
from bot.database import Database  # noqa: E402
from bot.handlers import register_handlers  # noqa: E402
from bot.scheduler.jobs import setup_jobs, start_cron_scheduler, stop_cron_scheduler  # noqa: E402
from bot.state import AppState  # noqa: E402
from bot.utils.actions import PendingActions  # noqa: E402
from bot.utils.auth import RateLimiter, RedactFilter, RedactingFormatter  # noqa: E402

logger = logging.getLogger("bot")

BOT_COMMANDS: list[tuple[str, str]] = [
    ("start", "Buka menu utama"),
    ("status", "Dashboard VPS"),
    ("cpu", "Detail CPU & top proses"),
    ("ram", "RAM, swap & top proses"),
    ("disk", "Partisi, inode & I/O disk"),
    ("network", "Kecepatan, koneksi & port"),
    ("services", "Service systemd"),
    ("docker", "Container Docker"),
    ("security", "Login & keamanan"),
    ("uptime", "Uptime & SSL website"),
    ("grafik", "Grafik tren CPU/RAM"),
    ("ask", "Tanya AI sekali jalan"),
    ("chat", "Mode chat dengan AI"),
    ("schedule", "Jadwal custom (cron)"),
    ("settings", "Pengaturan bot"),
    ("stop", "Keluar mode chat / batal"),
    ("id", "Tampilkan Telegram ID"),
    ("help", "Bantuan"),
]


# ---------- logging ----------

def configure_logging(log_dir: Path, *, level: int = logging.INFO, console: bool = True) -> None:
    log_dir.mkdir(parents=True, exist_ok=True)
    fmt = RedactingFormatter("%(asctime)s | %(levelname)-8s | %(name)s | %(message)s", "%Y-%m-%d %H:%M:%S")
    redact_filter = RedactFilter()
    root = logging.getLogger()
    root.setLevel(level)
    for handler in list(root.handlers):
        root.removeHandler(handler)

    file_handler = RotatingFileHandler(
        log_dir / "bot.log", maxBytes=5 * 1024 * 1024, backupCount=3, encoding="utf-8"
    )
    file_handler.setFormatter(fmt)
    file_handler.addFilter(redact_filter)
    root.addHandler(file_handler)

    if console:
        stream_handler = logging.StreamHandler(sys.stderr)
        stream_handler.setFormatter(fmt)
        stream_handler.addFilter(redact_filter)
        root.addHandler(stream_handler)

    # Library yang terlalu berisik diturunkan levelnya.
    for noisy in ("httpx", "httpcore", "telegram.ext", "telegram.request", "apscheduler", "docker", "urllib3"):
        logging.getLogger(noisy).setLevel(logging.WARNING)


# ---------- lifecycle ----------

async def post_init(app: Application) -> None:
    """Dipanggil PTB setelah bot terhubung ke Telegram: siapkan DB, state, job, handler."""
    settings: Settings = app.bot_data["settings"]
    db = Database(settings.db_path)
    await db.connect(settings.default_settings())
    limiter = RateLimiter(
        {
            "action": (settings.action_rate_limit, settings.action_rate_window),
            "ai": (settings.ai_rate_limit, settings.ai_rate_window),
        }
    )
    ai_client = AIClient(
        list(settings.ai_providers),
        timeout=settings.ai_timeout,
        max_tokens=settings.ai_max_tokens,
    )
    state = AppState(
        settings=settings,
        db=db,
        limiter=limiter,
        pending=PendingActions(),
        ai=ai_client,
        bot=app.bot,
    )
    app.bot_data["state"] = state
    try:
        await start_cron_scheduler(state)
        setup_jobs(app)
        register_handlers(app)
        await app.bot.set_my_commands([BotCommand(command, desc) for command, desc in BOT_COMMANDS])
    except Exception:
        logger.exception("Inisialisasi bot gagal")
        raise
    logger.info(
        "Bot siap. Admin: %d | timezone: %s | service dipantau: %d (%d bisa dikontrol) | "
        "container dipantau: %d (%d bisa dikontrol) | uptime target: %d | provider AI: %s",
        len(settings.admin_ids),
        settings.timezone,
        len(settings.monitored_services),
        len(settings.controllable_services),
        len(settings.monitored_containers),
        len(settings.controllable_containers),
        len(settings.uptime_targets),
        ", ".join(p.name for p in settings.ai_providers) if settings.ai_providers else "tidak ada",
    )


async def post_shutdown(app: Application) -> None:
    state: AppState | None = app.bot_data.get("state")
    if state is None:
        return
    stop_cron_scheduler(state)
    try:
        await state.ai.aclose()
    except Exception:
        logger.exception("Gagal menutup klien AI")
    try:
        await state.db.close()
    except Exception:
        logger.exception("Gagal menutup database")
    logger.info("Bot berhenti dengan aman.")


async def error_handler(update: object, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    """Handler error global: log yang aman + pesan ramah ke pengguna untuk error internal."""
    exc = ctx.error
    if isinstance(exc, Conflict):
        logger.warning("Konflik getUpdates: kemungkinan ada instance bot lain yang berjalan (%s)", exc)
        return
    if isinstance(exc, NetworkError):
        logger.warning("Gangguan jaringan Telegram: %s", exc)
        return
    logger.error("Error saat memproses update %s", type(update).__name__, exc_info=exc)
    if isinstance(update, Update) and not isinstance(exc, TelegramError):
        chat = update.effective_chat
        if chat is not None:
            try:
                await ctx.bot.send_message(
                    chat_id=chat.id,
                    text="⚠️ Terjadi kesalahan internal saat memproses permintaan. Coba lagi atau ketik /menu.",
                )
            except TelegramError:
                pass


def build_application(settings: Settings) -> Application:
    app = (
        Application.builder()
        .token(settings.bot_token)
        .post_init(post_init)
        .post_shutdown(post_shutdown)
        .concurrent_updates(True)
        .connect_timeout(20)
        .read_timeout(30)
        .write_timeout(30)
        .media_write_timeout(60)
        .pool_timeout(10)
        .get_updates_read_timeout(40)
        .get_updates_connect_timeout(20)
        .build()
    )
    app.bot_data["settings"] = settings
    app.add_error_handler(error_handler)
    return app


def run_bot(settings: Settings) -> None:
    """Bangun Application lalu mulai polling (blocking sampai SIGINT/SIGTERM)."""
    app = build_application(settings)
    app.run_polling(
        allowed_updates=Update.ALL_TYPES,
        drop_pending_updates=True,
        bootstrap_retries=-1,
        close_loop=True,
    )


def main() -> int:
    # Pastikan SIGTERM (dari systemd) ditangani sebagai penghentian yang rapi.
    try:
        settings = load_settings()
    except ConfigError as exc:
        print(
            f"❌ Konfigurasi tidak valid: {exc}\n"
            "Periksa file .env Anda (contoh lengkap ada di .env.example).",
            file=sys.stderr,
        )
        return 1

    try:
        settings.data_dir.mkdir(parents=True, exist_ok=True)
        configure_logging(settings.log_dir)
    except OSError as exc:
        print(f"❌ Tidak bisa menyiapkan direktori data/log: {exc}", file=sys.stderr)
        return 1

    logger.info("Memulai VPS Monitor Bot (pid %s)...", os.getpid())

    while True:
        # Setiap percobaan butuh event loop baru karena run_polling menutup loop-nya.
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        try:
            run_bot(settings)
        except (KeyboardInterrupt, SystemExit):
            logger.info("Bot dihentikan oleh sinyal sistem.")
            break
        except Exception:
            logger.exception("Bot berhenti karena error tak terduga; mencoba lagi dalam 5 detik")
            try:
                time.sleep(5)
            except KeyboardInterrupt:
                logger.info("Bot dihentikan saat menunggu restart.")
                break
            continue
        else:
            logger.info("Polling selesai dengan normal.")
            break
        finally:
            try:
                if not loop.is_closed():
                    loop.close()
            except Exception:
                pass

    logging.shutdown()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
