"""Konfigurasi bot yang dibaca dari environment / file .env."""

from __future__ import annotations

import os
import re
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Mapping

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent
DEFAULT_NVIDIA_MODEL = "nvidia/nemotron-3.5-super-vl-120b-a12b"
DEFAULT_NVIDIA_BASE_URL = "https://integrate.api.nvidia.com/v1"

_UNIT_RE = re.compile(r"^[A-Za-z0-9_.@\-]+$")
_CONTAINER_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.\-]*$")


class ConfigError(RuntimeError):
    """Konfigurasi .env tidak valid atau belum lengkap."""


@dataclass(frozen=True)
class ProviderConfig:
    """Satu provider AI yang kompatibel dengan OpenAI Chat Completions."""

    name: str
    base_url: str
    api_key: str
    model: str
    vision: bool = False


@dataclass(frozen=True)
class Settings:
    """Semua konfigurasi bot yang tidak diubah lewat UI."""

    bot_token: str
    admin_ids: frozenset[int]
    timezone: str = "Asia/Jakarta"
    data_dir: Path = BASE_DIR / "data"
    log_dir: Path = BASE_DIR / "logs"
    monitored_services: tuple[str, ...] = ()
    controllable_services: tuple[str, ...] = ()
    monitored_containers: tuple[str, ...] = ()
    controllable_containers: tuple[str, ...] = ()
    uptime_targets: tuple[str, ...] = ()
    uptime_check_interval: int = 300
    metric_interval: int = 60
    metric_retention_days: int = 7
    docker_host: str | None = None
    ai_enabled: bool = True
    ai_providers: tuple[ProviderConfig, ...] = ()
    ai_timeout: float = 60.0
    ai_max_tokens: int = 4096
    ai_history_messages: int = 10
    ai_log_max_lines: int = 80
    ai_alert_analysis: bool = True
    action_rate_limit: int = 15
    action_rate_window: float = 30.0
    ai_rate_limit: int = 6
    ai_rate_window: float = 60.0

    @property
    def db_path(self) -> Path:
        return self.data_dir / "bot.sqlite3"

    def is_admin(self, user_id: int) -> bool:
        return user_id in self.admin_ids

    def default_settings(self) -> dict[str, str]:
        """Nilai awal tabel settings di SQLite."""
        return {
            "threshold_cpu": "85",
            "threshold_ram": "85",
            "threshold_disk": "90",
            "threshold_temp": "80",
            "alerts_enabled": "1",
            "alert_ai_analysis": "1",
            "alert_cooldown_minutes": "30",
            "report_enabled": "1",
            "report_hour": "7",
            "report_last_date": "",
            "timezone": self.timezone,
            "metric_retention_days": str(self.metric_retention_days),
        }


def _csv(raw: str | None) -> tuple[str, ...]:
    if not raw:
        return ()
    items = [part.strip() for part in raw.split(",")]
    return tuple(dict.fromkeys(item for item in items if item))


def _bool(raw: str | None, default: bool) -> bool:
    if raw is None or raw.strip() == "":
        return default
    return raw.strip().lower() in {"1", "true", "yes", "ya", "on"}


def _int(env: Mapping[str, str], key: str, default: int, minimum: int, maximum: int) -> int:
    raw = env.get(key)
    if raw is None or raw.strip() == "":
        return default
    try:
        value = int(raw.strip())
    except ValueError as exc:
        raise ConfigError(f"{key} harus berupa angka bulat (sekarang: {raw!r})") from exc
    if not minimum <= value <= maximum:
        raise ConfigError(f"{key} harus di antara {minimum} dan {maximum} (sekarang: {value})")
    return value


def _float(env: Mapping[str, str], key: str, default: float, minimum: float, maximum: float) -> float:
    raw = env.get(key)
    if raw is None or raw.strip() == "":
        return default
    try:
        value = float(raw.strip())
    except ValueError as exc:
        raise ConfigError(f"{key} harus berupa angka (sekarang: {raw!r})") from exc
    if not minimum <= value <= maximum:
        raise ConfigError(f"{key} harus di antara {minimum} dan {maximum} (sekarang: {value})")
    return value


def _path(env: Mapping[str, str], key: str, default: Path) -> Path:
    raw = (env.get(key) or "").strip()
    if not raw:
        return default
    path = Path(raw).expanduser()
    return path if path.is_absolute() else (BASE_DIR / path).resolve()


def _validate_units(raw: tuple[str, ...], key: str) -> tuple[str, ...]:
    for name in raw:
        if not _UNIT_RE.match(name) or name.startswith("-"):
            raise ConfigError(f"Nama service tidak valid di {key}: {name!r}")
    return raw


def _validate_containers(raw: tuple[str, ...], key: str) -> tuple[str, ...]:
    for name in raw:
        if not _CONTAINER_RE.match(name):
            raise ConfigError(f"Nama container tidak valid di {key}: {name!r}")
    return raw


def _build_providers(env: Mapping[str, str]) -> tuple[ProviderConfig, ...]:
    """Bangun rantai provider: NVIDIA dulu, lalu fallback yang API key-nya diisi."""
    specs: list[tuple[str, str, str, str, bool, str]] = [
        (
            "nvidia",
            "NVIDIA_API_KEY",
            "NVIDIA_BASE_URL",
            DEFAULT_NVIDIA_BASE_URL,
            _bool(env.get("NVIDIA_VISION"), True),
            env.get("NVIDIA_MODEL", DEFAULT_NVIDIA_MODEL).strip() or DEFAULT_NVIDIA_MODEL,
        ),
        (
            "groq",
            "GROQ_API_KEY",
            "GROQ_BASE_URL",
            "https://api.groq.com/openai/v1",
            _bool(env.get("GROQ_VISION"), False),
            env.get("GROQ_MODEL", "llama-3.3-70b-versatile").strip() or "llama-3.3-70b-versatile",
        ),
        (
            "openrouter",
            "OPENROUTER_API_KEY",
            "OPENROUTER_BASE_URL",
            "https://openrouter.ai/api/v1",
            _bool(env.get("OPENROUTER_VISION"), True),
            env.get("OPENROUTER_MODEL", "openai/gpt-4o-mini").strip() or "openai/gpt-4o-mini",
        ),
        (
            "gemini",
            "GEMINI_API_KEY",
            "GEMINI_BASE_URL",
            "https://generativelanguage.googleapis.com/v1beta/openai",
            _bool(env.get("GEMINI_VISION"), True),
            env.get("GEMINI_MODEL", "gemini-2.5-flash").strip() or "gemini-2.5-flash",
        ),
    ]
    providers: list[ProviderConfig] = []
    for name, key_var, url_var, default_url, vision, model in specs:
        api_key = (env.get(key_var) or "").strip()
        if not api_key:
            continue
        base_url = (env.get(url_var) or default_url).strip().rstrip("/")
        providers.append(
            ProviderConfig(name=name, base_url=base_url, api_key=api_key, model=model, vision=vision)
        )
    return tuple(providers)


def parse_settings(env: Mapping[str, str]) -> Settings:
    """Validasi environment dan hasilkan Settings (tanpa membaca file .env)."""
    token = (env.get("BOT_TOKEN") or "").strip()
    if not token:
        raise ConfigError("BOT_TOKEN belum diisi di .env (dapatkan dari @BotFather)")

    raw_admins = _csv(env.get("ADMIN_IDS"))
    if not raw_admins:
        raise ConfigError("ADMIN_IDS belum diisi di .env (contoh: ADMIN_IDS=123456789)")
    admin_ids: set[int] = set()
    for item in raw_admins:
        if not item.lstrip("-").isdigit():
            raise ConfigError(f"ADMIN_IDS berisi nilai yang bukan angka: {item!r}")
        admin_ids.add(int(item))

    controllable_services = _validate_units(_csv(env.get("CONTROLLABLE_SERVICES")), "CONTROLLABLE_SERVICES")
    monitored_services = _validate_units(
        tuple(dict.fromkeys(_csv(env.get("MONITORED_SERVICES")) + controllable_services)),
        "MONITORED_SERVICES",
    )
    controllable_containers = _validate_containers(
        _csv(env.get("CONTROLLABLE_CONTAINERS")), "CONTROLLABLE_CONTAINERS"
    )
    monitored_containers = _validate_containers(
        tuple(dict.fromkeys(_csv(env.get("MONITORED_CONTAINERS")) + controllable_containers)),
        "MONITORED_CONTAINERS",
    )

    uptime_targets = _csv(env.get("UPTIME_TARGETS"))
    for target in uptime_targets:
        if not re.match(r"^https?://[^\s/]+", target):
            raise ConfigError(f"UPTIME_TARGETS harus diawali http:// atau https:// (sekarang: {target!r})")

    providers = _build_providers(env)
    ai_enabled = _bool(env.get("AI_ENABLED"), True) and bool(providers)
    if ai_enabled and not providers:
        ai_enabled = False

    timezone = (env.get("TIMEZONE") or "Asia/Jakarta").strip() or "Asia/Jakarta"

    return Settings(
        bot_token=token,
        admin_ids=frozenset(admin_ids),
        timezone=timezone,
        data_dir=_path(env, "DATA_DIR", BASE_DIR / "data"),
        log_dir=_path(env, "LOG_DIR", BASE_DIR / "logs"),
        monitored_services=monitored_services,
        controllable_services=controllable_services,
        monitored_containers=monitored_containers,
        controllable_containers=controllable_containers,
        uptime_targets=uptime_targets,
        uptime_check_interval=_int(env, "UPTIME_CHECK_INTERVAL", 300, 60, 86400),
        metric_interval=_int(env, "METRIC_INTERVAL", 60, 30, 3600),
        metric_retention_days=_int(env, "METRIC_RETENTION_DAYS", 7, 1, 90),
        docker_host=(env.get("DOCKER_HOST") or "").strip() or None,
        ai_enabled=ai_enabled,
        ai_providers=providers,
        ai_timeout=_float(env, "AI_TIMEOUT_SECONDS", 60.0, 5.0, 300.0),
        ai_max_tokens=_int(env, "AI_MAX_OUTPUT_TOKENS", 4096, 128, 8192),
        ai_history_messages=_int(env, "AI_HISTORY_MESSAGES", 10, 0, 40),
        ai_log_max_lines=_int(env, "AI_LOG_MAX_LINES", 80, 10, 300),
        ai_alert_analysis=_bool(env.get("AI_ALERT_ANALYSIS"), True),
        action_rate_limit=_int(env, "RATE_LIMIT_ACTIONS", 15, 1, 1000),
        action_rate_window=_float(env, "RATE_LIMIT_WINDOW_SECONDS", 30.0, 1.0, 3600.0),
        ai_rate_limit=_int(env, "RATE_LIMIT_AI", 6, 1, 1000),
        ai_rate_window=_float(env, "RATE_LIMIT_AI_WINDOW_SECONDS", 60.0, 1.0, 3600.0),
    )


def load_settings(env: Mapping[str, str] | None = None) -> Settings:
    """Baca .env (kecuali env diberikan langsung) lalu validasi."""
    if env is not None:
        return parse_settings(env)
    load_dotenv(BASE_DIR / ".env")
    return parse_settings(os.environ)


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return load_settings()
