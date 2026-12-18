"""Fungsi formatting murni: progress bar, ukuran byte, waktu, pemecah pesan HTML, redaksi secret."""

from __future__ import annotations

import html
import re
from datetime import datetime
from typing import Iterable
from zoneinfo import ZoneInfo

BAR_FULL = "▰"
BAR_EMPTY = "▱"
MAX_MESSAGE_LEN = 4000

_TAG_RE = re.compile(r"</?[a-zA-Z][^>]*>")
_TOKEN_RE = re.compile(r"</?[a-zA-Z][^>]*>|&[a-zA-Z#0-9]+;|\n|[ \t]+|[^<&\s]+|[<&]")

_REDACTIONS: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"(?i)\b(bearer)\s+[A-Za-z0-9._~+/=-]{8,}"), r"\1 [REDACTED]"),
    (
        re.compile(
            r"(?i)\b(password|passwd|pwd|passphrase|secret|token|api[_-]?key|apikey|"
            r"access[_-]?key|auth[_-]?token|private[_-]?key)\b(\s*[:=]\s*)"
            r"(\"[^\"]*\"|'[^']*'|\S+)"
        ),
        r"\1\2[REDACTED]",
    ),
    (
        re.compile(
            r"\b(?:nvapi|gsk|xai|ghp|gho|ghs|github_pat|sk|pk|rk|hf|AIza)[-_A-Za-z0-9]{12,}\b"
        ),
        "[REDACTED]",
    ),
    (re.compile(r"\b\d{6,12}:[A-Za-z0-9_-]{30,}\b"), "[REDACTED]"),
    (
        re.compile(
            r"(https?://|postgres(?:ql)?://|mysql://|mongodb(?:\+srv)?://|redis://|amqp://)"
            r"([^/\s:@]+):([^/\s@]+)@"
        ),
        r"\1[REDACTED]@",
    ),
]


def esc(value: object) -> str:
    """Escape teks agar aman dipakai di parse mode HTML."""
    return html.escape(str(value), quote=False)


def redact(text: object) -> str:
    """Sensor token, password, API key, dan kredensial URL dari teks."""
    result = str(text)
    for pattern, replacement in _REDACTIONS:
        result = pattern.sub(replacement, result)
    return result


def progress_bar(percent: float, width: int = 10) -> str:
    """Bilah progres teks, mis. ▰▰▰▱▱▱▱▱▱▱."""
    try:
        value = float(percent)
    except (TypeError, ValueError):
        value = 0.0
    value = max(0.0, min(100.0, value))
    filled = int(round(value / 100.0 * width))
    filled = max(0, min(width, filled))
    return BAR_FULL * filled + BAR_EMPTY * (width - filled)


def level_emoji(percent: float, warn: float = 75.0, crit: float = 90.0) -> str:
    """🟢 🟡 🔴 berdasarkan persentase."""
    try:
        value = float(percent)
    except (TypeError, ValueError):
        return "⚪"
    if value >= crit:
        return "🔴"
    if value >= warn:
        return "🟡"
    return "🟢"


def temp_emoji(temp: float | None) -> str:
    if temp is None:
        return "⚪"
    if temp >= 85:
        return "🔴"
    if temp >= 70:
        return "🟡"
    return "🟢"


def fmt_bytes(num: float | int | None, precision: int = 1) -> str:
    """Format ukuran byte menjadi satuan yang mudah dibaca."""
    if num is None:
        return "N/A"
    value = float(num)
    sign = "-" if value < 0 else ""
    value = abs(value)
    units = ["B", "KB", "MB", "GB", "TB", "PB"]
    idx = 0
    while value >= 1024 and idx < len(units) - 1:
        value /= 1024.0
        idx += 1
    if idx == 0:
        return f"{sign}{int(round(value))} B"
    return f"{sign}{value:.{precision}f} {units[idx]}"


def fmt_speed(bytes_per_sec: float | None) -> str:
    if bytes_per_sec is None:
        return "—"
    return f"{fmt_bytes(bytes_per_sec)}/s"


def fmt_duration(seconds: float | int | None) -> str:
    """Durasi dalam bahasa Indonesia, mis. '3 hari 4 jam'."""
    if seconds is None:
        return "—"
    total = int(max(0, float(seconds)))
    days, rem = divmod(total, 86400)
    hours, rem = divmod(rem, 3600)
    minutes, secs = divmod(rem, 60)
    if days:
        return f"{days} hari {hours} jam"
    if hours:
        return f"{hours} jam {minutes} mnt"
    if minutes:
        return f"{minutes} mnt {secs} dtk"
    return f"{secs} dtk"


def fmt_percent(value: float | None, digits: int = 1) -> str:
    if value is None:
        return "N/A"
    return f"{float(value):.{digits}f}%"


def fmt_dt(ts: float, tz: ZoneInfo, pattern: str = "%d-%m-%Y %H:%M:%S") -> str:
    return datetime.fromtimestamp(ts, tz).strftime(pattern)


def fmt_time_hhmm(ts: float, tz: ZoneInfo) -> str:
    return datetime.fromtimestamp(ts, tz).strftime("%H:%M")


def footer(tz: ZoneInfo, note: str = "Diperbarui") -> str:
    return f"<i>🕒 {esc(note)}: {fmt_dt(datetime.now(tz).timestamp(), tz)}</i>"


def truncate(text: str, max_chars: int, suffix: str = "…") -> str:
    if max_chars <= 0:
        return ""
    if len(text) <= max_chars:
        return text
    if max_chars <= len(suffix):
        return text[:max_chars]
    return text[: max_chars - len(suffix)] + suffix


def split_html(text: str, limit: int = MAX_MESSAGE_LEN) -> list[str]:
    """Pecah teks HTML menjadi beberapa bagian <= limit tanpa merusak tag.

    Tag yang masih terbuka ditutup di akhir potongan dan dibuka lagi di potongan berikutnya.
    """
    if limit < 200:
        limit = 200
    if len(text) <= limit:
        return [text] if text else []
    tokens = _TOKEN_RE.findall(text)
    chunks: list[str] = []
    buf: list[str] = []
    cur_len = 0
    stack: list[tuple[str, str]] = []

    def closing_len() -> int:
        return sum(len(name) + 3 for name, _ in stack)

    def closing_str() -> str:
        return "".join(f"</{name}>" for name, _ in reversed(stack))

    def reopen_str() -> str:
        return "".join(raw for _, raw in stack)

    def flush() -> None:
        nonlocal buf, cur_len
        body = "".join(buf)
        if body.strip() and _strip_tags(body).strip():
            chunks.append(body + closing_str())
        buf = []
        cur_len = 0
        raw = reopen_str()
        if raw and len(raw) + closing_len() < limit:
            buf.append(raw)
            cur_len = len(raw)

    for tok in tokens:
        if _TAG_RE.fullmatch(tok):
            if tok.startswith("</"):
                name = tok[2:-1].strip().lower()
                buf.append(tok)
                cur_len += len(tok)
                for i in range(len(stack) - 1, -1, -1):
                    if stack[i][0] == name:
                        stack.pop(i)
                        break
            else:
                name = tok[1:-1].split()[0].strip("/").lower()
                if cur_len + len(tok) + closing_len() + (len(name) + 3) > limit and buf:
                    flush()
                buf.append(tok)
                cur_len += len(tok)
                if not tok.endswith("/>"):
                    stack.append((name, tok))
            continue

        remaining = tok
        while remaining:
            avail = limit - cur_len - closing_len()
            if avail <= 0:
                flush()
                continue
            if len(remaining) <= avail:
                buf.append(remaining)
                cur_len += len(remaining)
                remaining = ""
            else:
                piece = remaining[:avail]
                buf.append(piece)
                cur_len += len(piece)
                remaining = remaining[avail:]
                flush()

    tail = "".join(buf)
    if tail.strip() and _strip_tags(tail).strip():
        chunks.append(tail + closing_str())
    return chunks or [text]


def _strip_tags(text: str) -> str:
    return _TAG_RE.sub("", text)


def make_table(headers: Iterable[str], rows: Iterable[Iterable[object]], max_width: int = 72) -> str:
    """Buat tabel teks monospace sederhana untuk ditaruh dalam <pre>."""
    header_list = [str(h) for h in headers]
    row_list = [[str(c) for c in row] for row in rows]
    all_rows = [header_list] + row_list
    if not all_rows:
        return ""
    ncols = len(header_list)
    widths = [0] * ncols
    for row in all_rows:
        for i in range(ncols):
            cell = row[i] if i < len(row) else ""
            widths[i] = max(widths[i], len(cell))
    while sum(widths) + 2 * (ncols - 1) > max_width and max(widths) > 4:
        idx = widths.index(max(widths))
        widths[idx] -= 1

    def fmt_row(row: list[str]) -> str:
        cells = []
        for i in range(ncols):
            cell = row[i] if i < len(row) else ""
            cell = truncate(cell, widths[i], "…") if len(cell) > widths[i] else cell
            if i == ncols - 1:
                cells.append(cell)
            elif i == 0 and ncols > 1 and headers[0] == "PID":
                cells.append(cell.rjust(widths[i]))
            else:
                cells.append(cell.ljust(widths[i]))
        return " ".join(cells)

    lines = [fmt_row(header_list), " ".join("-" * w for w in widths)]
    lines.extend(fmt_row(r) for r in row_list)
    return "\n".join(lines)
