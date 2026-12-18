"""Uptime check URL/website: status code, response time, dan masa berlaku SSL."""

from __future__ import annotations

import asyncio
import socket
import ssl
import time
from dataclasses import dataclass
from typing import Sequence
from urllib.parse import urlsplit

import httpx

from bot.utils.formatting import redact

USER_AGENT = "VPSMonitorBot/1.0 (+https://t.me/BotFather)"


@dataclass(frozen=True)
class UptimeResult:
    url: str
    ok: bool
    status_code: int | None = None
    response_ms: float | None = None
    ssl_days: int | None = None
    error: str | None = None


def _ssl_expiry_days(host: str, port: int = 443, timeout: float = 6.0) -> int | None:
    """Baca tanggal kedaluwarsa sertifikat tanpa memvalidasi (validitas dicek oleh httpx)."""
    context = ssl.create_default_context()
    context.check_hostname = False
    context.verify_mode = ssl.CERT_NONE
    try:
        with socket.create_connection((host, port), timeout=timeout) as sock:
            with context.wrap_socket(sock, server_hostname=host) as tls_sock:
                cert = tls_sock.getpeercert()
    except (OSError, ssl.SSLError):
        return None
    not_after = cert.get("notAfter") if cert else None
    if not not_after:
        return None
    try:
        expiry = ssl.cert_time_to_seconds(not_after)
    except (ValueError, TypeError):
        return None
    return int((expiry - time.time()) // 86400)


def _describe_http_error(exc: Exception) -> str:
    if isinstance(exc, httpx.TimeoutException):
        return "timeout"
    if isinstance(exc, httpx.ConnectError):
        detail = redact(str(exc)).strip()
        return f"gagal terhubung ({detail[:120]})" if detail else "gagal terhubung"
    if isinstance(exc, httpx.TooManyRedirects):
        return "terlalu banyak redirect"
    text = redact(str(exc)).strip().replace("\n", " ")
    return text[:160] or type(exc).__name__


async def check_url(url: str, timeout: float = 10.0) -> UptimeResult:
    """Cek satu URL. ok=True hanya jika status HTTP 200-399."""
    parsed = urlsplit(url)
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        return UptimeResult(url=url, ok=False, error="URL tidak valid (harus http/https)")
    if len(url) > 500:
        return UptimeResult(url=url, ok=False, error="URL terlalu panjang")

    ssl_task: asyncio.Task[int | None] | None = None
    if parsed.scheme == "https":
        port = parsed.port or 443
        ssl_task = asyncio.create_task(asyncio.to_thread(_ssl_expiry_days, parsed.hostname, port))

    status_code: int | None = None
    response_ms: float | None = None
    error: str | None = None
    ok = False
    started = time.perf_counter()
    try:
        async with httpx.AsyncClient(
            timeout=httpx.Timeout(timeout, connect=min(5.0, timeout)),
            follow_redirects=True,
            headers={"User-Agent": USER_AGENT},
        ) as client:
            response = await client.get(url)
        response_ms = round((time.perf_counter() - started) * 1000.0, 1)
        status_code = int(response.status_code)
        ok = 200 <= status_code < 400
        if not ok:
            error = f"HTTP {status_code}"
    except httpx.HTTPError as exc:
        response_ms = round((time.perf_counter() - started) * 1000.0, 1)
        error = _describe_http_error(exc)
    except Exception as exc:  # pragma: no cover - jaring pengaman
        response_ms = round((time.perf_counter() - started) * 1000.0, 1)
        error = redact(str(exc))[:160] or type(exc).__name__

    ssl_days: int | None = None
    if ssl_task is not None:
        try:
            ssl_days = await ssl_task
        except Exception:
            ssl_days = None
    return UptimeResult(
        url=url,
        ok=ok,
        status_code=status_code,
        response_ms=response_ms,
        ssl_days=ssl_days,
        error=error,
    )


async def check_targets(urls: Sequence[str], timeout: float = 10.0) -> list[UptimeResult]:
    if not urls:
        return []
    return list(await asyncio.gather(*(check_url(url, timeout=timeout) for url in urls)))
