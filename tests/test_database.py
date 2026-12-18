"""Test lapisan SQLite (aiosqlite) dengan database sementara."""

from __future__ import annotations

import pytest

from bot.config import parse_settings
from bot.database import Database


@pytest.mark.asyncio
async def test_settings_and_metrics(tmp_path):
    db = Database(tmp_path / "bot.sqlite3")
    defaults = parse_settings({"BOT_TOKEN": "t", "ADMIN_IDS": "1"}).default_settings()
    await db.connect(defaults)
    try:
        assert await db.get_int("threshold_cpu", 0) == 85
        assert await db.get_float("threshold_disk", 0) == 90.0
        assert await db.get_bool("alerts_enabled", False) is True
        await db.set_setting("threshold_cpu", "70")
        assert await db.get_int("threshold_cpu", 0) == 70
        await db.set_setting("alerts_enabled", "0")
        assert await db.get_bool("alerts_enabled", True) is False
        # nilai rusak → default
        await db.set_setting("report_hour", "tujuh")
        assert await db.get_int("report_hour", 7) == 7
        all_settings = await db.get_all_settings()
        assert all_settings["timezone"] == "Asia/Jakarta"

        for i in range(5):
            await db.insert_metric(
                ts=1000.0 + i * 60,
                cpu=10.0 + i * 10,
                ram=40.0 + i * 5,
                swap=1.0,
                disk=50.0,
                load1=0.5 + i * 0.1,
                temp=55.0 if i % 2 else None,
                net_up=100.0,
                net_down=200.0,
            )
        summary = await db.get_metric_summary(1000.0)
        assert summary["count"] == 5
        assert summary["max_cpu"] == 50.0
        assert summary["avg_cpu"] == 30.0
        assert summary["max_temp"] == 55.0
        rows = await db.get_metrics_since(1120.0)
        assert len(rows) == 3
        assert rows[0]["ts"] == 1120.0
        assert "net_down" in rows[0]
        assert await db.get_metric_summary(99999.0) == {
            "count": 0, "avg_cpu": 0.0, "max_cpu": 0.0, "avg_ram": 0.0, "max_ram": 0.0,
            "max_disk": 0.0, "max_temp": None, "avg_load1": 0.0, "max_load1": 0.0,
        }
        deleted = await db.delete_metrics_before(1120.0)
        assert deleted == 2
        assert len(await db.get_metrics_since(0.0)) == 3
    finally:
        await db.close()
    # koneksi tertutup → properti conn error
    with pytest.raises(RuntimeError):
        _ = db.conn


@pytest.mark.asyncio
async def test_schedules_table_migrates_once_at_column(tmp_path):
    import sqlite3

    path = tmp_path / "old.sqlite3"
    conn = sqlite3.connect(path)
    conn.execute(
        "CREATE TABLE schedules ("
        "id INTEGER PRIMARY KEY AUTOINCREMENT, chat_id INTEGER NOT NULL, user_id INTEGER NOT NULL, "
        "name TEXT NOT NULL, cron_expr TEXT NOT NULL, command TEXT NOT NULL, "
        "enabled INTEGER NOT NULL DEFAULT 1, last_run_at REAL, created_at REAL NOT NULL)"
    )
    conn.execute(
        "INSERT INTO schedules (chat_id, user_id, name, cron_expr, command, enabled, created_at) "
        "VALUES (1, 1, 'Lama', '0 8 * * *', 'status', 1, 1.0)"
    )
    conn.commit()
    conn.close()

    db = Database(path)
    await db.connect()
    try:
        old = await db.list_schedules()
        assert len(old) == 1 and old[0].once_at is None
        sid = await db.add_schedule(
            chat_id=1, user_id=1, name="Baru", cron_expr="", command="cpu", once_at=999.0
        )
        assert (await db.get_schedule(sid)).once_at == 999.0
    finally:
        await db.close()


@pytest.mark.asyncio
async def test_schedules_audit_alert_chat_uptime(tmp_path):
    db = Database(tmp_path / "bot.sqlite3")
    await db.connect()
    try:
        # ---- jadwal ----
        sid = await db.add_schedule(
            chat_id=100, user_id=1, name="Pagi", cron_expr="0 8 * * *", command="status"
        )
        assert sid > 0
        sched = await db.get_schedule(sid)
        assert sched is not None
        assert (sched.name, sched.cron_expr, sched.command, sched.enabled) == ("Pagi", "0 8 * * *", "status", True)
        assert sched.once_at is None
        sid_once = await db.add_schedule(
            chat_id=100, user_id=1, name="Sekali", cron_expr="", command="uptime", once_at=123456.5
        )
        sched_once = await db.get_schedule(sid_once)
        assert sched_once is not None and sched_once.once_at == 123456.5
        assert sched_once.cron_expr == ""
        assert await db.delete_schedule(sid_once) is True
        await db.update_schedule_last_run(sid, 1234.5)
        assert (await db.get_schedule(sid)).last_run_at == 1234.5
        assert [s.id for s in await db.list_schedules()] == [sid]
        assert await db.delete_schedule(sid) is True
        assert await db.get_schedule(sid) is None
        assert await db.delete_schedule(sid) is False

        # ---- audit ----
        await db.add_audit(user_id=1, username="admin", action="service_restart", target="nginx", detail="ok", status="ok")
        await db.add_audit(user_id=2, username="x", action="unauthorized", status="denied")
        audit = await db.list_audit(10)
        assert len(audit) == 2
        assert audit[0]["action"] == "unauthorized"
        assert audit[0]["status"] == "denied"
        assert audit[1]["target"] == "nginx"

        # ---- alert state ----
        assert await db.get_alert_state("cpu") is None
        await db.set_alert_state("cpu", active=True, since=100.0, last_sent=110.0, detail="CPU 95%")
        state = await db.get_alert_state("cpu")
        assert state is not None and state.active is True and state.since == 100.0 and state.detail == "CPU 95%"
        await db.set_alert_state("cpu", active=True, since=100.0, last_sent=200.0, detail="masih")
        assert (await db.get_alert_state("cpu")).last_sent == 200.0
        await db.delete_alert_state("cpu")
        assert await db.get_alert_state("cpu") is None

        # ---- riwayat chat ----
        for i in range(8):
            await db.add_chat_message(1, "user" if i % 2 == 0 else "assistant", f"pesan {i}", ts=100.0 + i)
        await db.add_chat_message(2, "user", "user lain", ts=200.0)
        hist = await db.get_chat_history(1, limit=4)
        assert [h["content"] for h in hist] == ["pesan 4", "pesan 5", "pesan 6", "pesan 7"]
        assert hist[0]["role"] == "user" and hist[1]["role"] == "assistant"
        assert await db.get_chat_history(1, limit=0) == []
        await db.trim_chat_history(1, keep=2)
        assert [h["content"] for h in await db.get_chat_history(1, 10)] == ["pesan 6", "pesan 7"]
        await db.clear_chat_history(1)
        assert await db.get_chat_history(1, 10) == []
        assert len(await db.get_chat_history(2, 10)) == 1

        # ---- uptime ----
        await db.insert_uptime(ts=1000.0, target="https://a.test", ok=True, status_code=200, response_ms=100.0, ssl_days=30)
        await db.insert_uptime(ts=1300.0, target="https://a.test", ok=False, status_code=503, response_ms=500.0, ssl_days=30)
        await db.insert_uptime(ts=1600.0, target="https://a.test", ok=True, status_code=200, response_ms=200.0, ssl_days=29)
        await db.insert_uptime(ts=1600.0, target="https://b.test", ok=True, status_code=200, response_ms=50.0, ssl_days=None)
        summary = await db.get_uptime_summary(0.0)
        by_target = {row["target"]: row for row in summary}
        assert by_target["https://a.test"]["total"] == 3
        assert by_target["https://a.test"]["ok_count"] == 2
        assert by_target["https://a.test"]["avg_ms"] == 150.0
        assert by_target["https://b.test"]["avg_ms"] == 50.0
        latest = await db.get_latest_uptime()
        by_target_latest = {row["target"]: row for row in latest}
        assert by_target_latest["https://a.test"]["ts"] == 1600.0
        assert by_target_latest["https://a.test"]["ok"] == 1
        assert by_target_latest["https://b.test"]["ssl_days"] is None
    finally:
        await db.close()
