"""Test fungsi formatting murni & pemecah pesan HTML."""

from __future__ import annotations

import re
from datetime import datetime
from zoneinfo import ZoneInfo

from bot.utils.formatting import (
    esc,
    fmt_bytes,
    fmt_dt,
    fmt_duration,
    fmt_percent,
    fmt_speed,
    footer,
    level_emoji,
    make_table,
    progress_bar,
    redact,
    split_html,
    temp_emoji,
    truncate,
)

JKT = ZoneInfo("Asia/Jakarta")


def test_progress_bar():
    assert progress_bar(0) == "▱" * 10
    assert progress_bar(100) == "▰" * 10
    assert progress_bar(50) == "▰" * 5 + "▱" * 5
    assert progress_bar(150) == "▰" * 10
    assert progress_bar(-5) == "▱" * 10
    assert progress_bar("bukan angka") == "▱" * 10
    assert len(progress_bar(37, width=6)) == 6


def test_level_and_temp_emoji():
    assert level_emoji(10) == "🟢"
    assert level_emoji(75) == "🟡"
    assert level_emoji(90) == "🔴"
    assert level_emoji(None) == "⚪"
    assert temp_emoji(50) == "🟢"
    assert temp_emoji(75) == "🟡"
    assert temp_emoji(90) == "🔴"
    assert temp_emoji(None) == "⚪"


def test_fmt_bytes_and_speed():
    assert fmt_bytes(0) == "0 B"
    assert fmt_bytes(512) == "512 B"
    assert fmt_bytes(1024) == "1.0 KB"
    assert fmt_bytes(1536) == "1.5 KB"
    assert fmt_bytes(5 * 1024**3) == "5.0 GB"
    assert fmt_bytes(None) == "N/A"
    assert fmt_speed(None) == "—"
    assert fmt_speed(2048) == "2.0 KB/s"


def test_fmt_duration():
    assert fmt_duration(45) == "45 dtk"
    assert fmt_duration(125) == "2 mnt 5 dtk"
    assert fmt_duration(3 * 3600 + 120) == "3 jam 2 mnt"
    assert fmt_duration(2 * 86400 + 3600) == "2 hari 1 jam"
    assert fmt_duration(None) == "—"
    assert fmt_duration(-5) == "0 dtk"


def test_fmt_percent_and_dt():
    assert fmt_percent(12.345) == "12.3%"
    assert fmt_percent(None) == "N/A"
    ts = datetime(2026, 1, 2, 3, 4, 5, tzinfo=JKT).timestamp()
    assert fmt_dt(ts, JKT) == "02-01-2026 03:04:05"
    assert "Diperbarui" in footer(JKT)
    assert re.search(r"\d{2}-\d{2}-\d{4} \d{2}:\d{2}:\d{2}", footer(JKT))


def test_esc_and_truncate():
    assert esc("<b>&'\"") == "&lt;b&gt;&amp;'\""
    assert truncate("abcdefghij", 5) == "abcd…"
    assert truncate("abc", 10) == "abc"
    assert truncate("abc", 0) == ""


def test_redact_secrets():
    text = (
        "password=hunter2 api_key: 'abc123'\n"
        "Bearer abcdefghijklmnop.qrstuv\n"
        "bot 123456789:AAHabcdefghijklmnopqrstuvwxyz012345\n"
        "key nvapi-ABCDEFGHIJKLMNOPQRSTUVWXYZ\n"
        "postgres://user:supersecret@db.local:5432/app\n"
        "baris normal tetap utuh"
    )
    out = redact(text)
    for secret in ("hunter2", "abc123", "abcdefghijklmnop", "AAHabcdef", "nvapi-ABCDEF", "supersecret"):
        assert secret not in out, secret
    assert "[REDACTED]" in out
    assert "baris normal tetap utuh" in out
    assert "password=[REDACTED]" in out


def test_redact_keeps_normal_text():
    text = "CPU 45.2% | RAM 60% | token bucket normal"
    assert redact(text) == text


def _balanced(fragment: str) -> bool:
    stack: list[str] = []
    for tag in re.findall(r"</?([a-zA-Z][a-zA-Z0-9]*)[^>]*>", fragment):
        pass
    for m in re.finditer(r"<(/?)([a-zA-Z][a-zA-Z0-9]*)[^>]*>", fragment):
        closing, name = m.group(1), m.group(2).lower()
        if not closing:
            stack.append(name)
        else:
            if not stack or stack[-1] != name:
                return False
            stack.pop()
    return not stack


def test_split_html_short_text():
    assert split_html("halo", 4000) == ["halo"]
    assert split_html("", 4000) == []


def test_split_html_preserves_content_and_tags():
    body = "".join(f"baris {i} <nilai> & data\n" for i in range(180))
    html = f"<b>Judul</b>\n<pre>{esc(body)}</pre>\n<i>akhir</i>"
    chunks = split_html(html, limit=400)
    assert len(chunks) > 2
    for chunk in chunks:
        assert len(chunk) <= 400
        assert _balanced(chunk), chunk[:120]
    plain = "".join(re.sub(r"<[^>]+>", "", c) for c in chunks)
    for word in ("Judul", "baris 0", "baris 179", "akhir"):
        assert word in plain


def test_split_html_long_unbroken_word():
    text = "a" * 1200
    chunks = split_html(text, limit=400)
    assert all(len(c) <= 400 for c in chunks)
    assert "".join(chunks) == text


def test_make_table():
    table = make_table(["PID", "NAMA", "CPU%"], [[1, "nginx", "12.5"], [123456, "a-very-long-process-name-here", "9.0"]], max_width=30)
    lines = table.splitlines()
    assert lines[0].startswith("  PID") or "PID" in lines[0]
    assert "NAMA" in lines[0]
    assert len(lines) == 4
    assert all(len(line) <= 34 for line in lines)
