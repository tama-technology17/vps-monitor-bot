"""Test logika validasi input /settings (tanpa Telegram)."""

from __future__ import annotations

import pytest

from bot.handlers.settings import EDITABLE, parse_setting_value, parse_timezone


@pytest.mark.parametrize(
    ("key", "text", "stored"),
    [
        ("threshold_cpu", "85", "85"),
        ("threshold_cpu", " 72.5 ", "72.5"),
        ("threshold_cpu", "1", "1"),
        ("threshold_cpu", "100", "100"),
        ("threshold_ram", "80,5", "80.5"),
        ("threshold_disk", "90.0", "90"),
        ("threshold_temp", "115", "115"),
        ("report_hour", "0", "0"),
        ("report_hour", "23", "23"),
        ("metric_retention_days", "30", "30"),
        ("alert_cooldown_minutes", "1440", "1440"),
    ],
)
def test_parse_setting_value_accepts(key, text, stored):
    ok, message, value = parse_setting_value(key, text)
    assert ok, message
    assert value == stored
    assert "disimpan" in message


@pytest.mark.parametrize(
    ("key", "text"),
    [
        ("threshold_cpu", "0"),
        ("threshold_cpu", "101"),
        ("threshold_cpu", "abc"),
        ("threshold_cpu", ""),
        ("threshold_temp", "20"),
        ("threshold_temp", "200"),
        ("report_hour", "24"),
        ("report_hour", "-1"),
        ("report_hour", "7.5"),
        ("metric_retention_days", "0"),
        ("metric_retention_days", "91"),
        ("alert_cooldown_minutes", "0"),
        ("unknown_key", "10"),
    ],
)
def test_parse_setting_value_rejects(key, text):
    ok, message, value = parse_setting_value(key, text)
    assert not ok
    assert message
    assert value == ""


def test_editable_keys_cover_all_numeric_settings():
    assert set(EDITABLE) == {
        "threshold_cpu", "threshold_ram", "threshold_disk", "threshold_temp",
        "report_hour", "metric_retention_days", "alert_cooldown_minutes",
    }


@pytest.mark.parametrize("name", ["Asia/Jakarta", "Asia/Makassar", "Asia/Jayapura", "UTC", "Europe/London"])
def test_parse_timezone_accepts(name):
    ok, message, stored = parse_timezone(name)
    assert ok and stored == name and name in message


@pytest.mark.parametrize("name", ["", "   ", "Mars/Phobos", "Asia/ Jakarta", "a" * 80])
def test_parse_timezone_rejects(name):
    ok, message, stored = parse_timezone(name)
    assert not ok and stored == "" and message
