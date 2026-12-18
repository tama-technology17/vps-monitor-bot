"""State aplikasi yang dibagi ke semua handler lewat bot_data['state']."""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from functools import lru_cache
from typing import TYPE_CHECKING
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from telegram import Bot

from bot.config import Settings
from bot.database import Database
from bot.utils.actions import PendingActions
from bot.utils.auth import RateLimiter

if TYPE_CHECKING:  # pragma: no cover
    from apscheduler.schedulers.asyncio import AsyncIOScheduler

    from bot.ai.client import AIClient


@lru_cache(maxsize=32)
def _zone(name: str) -> ZoneInfo:
    return ZoneInfo(name)


def safe_zone(name: str, fallback: str = "Asia/Jakarta") -> ZoneInfo:
    try:
        return _zone(name)
    except (ZoneInfoNotFoundError, ValueError, KeyError):
        try:
            return _zone(fallback)
        except Exception:  # pragma: no cover
            return ZoneInfo("UTC")


@dataclass
class AppState:
    settings: Settings
    db: Database
    limiter: RateLimiter
    pending: PendingActions
    ai: "AIClient"
    cron_scheduler: "AsyncIOScheduler | None" = None
    bot: Bot | None = None
    net_prev: tuple[float, int, int] | None = None
    started_at: float = field(default_factory=time.time)

    async def tz(self) -> ZoneInfo:
        name = await self.db.get_setting("timezone") or self.settings.timezone
        return safe_zone(name, self.settings.timezone)
