"""Lapisan SQLite (aiosqlite): settings, riwayat metrik, jadwal, audit, alert, chat, uptime."""

from __future__ import annotations

import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping

import aiosqlite

SCHEMA = """
CREATE TABLE IF NOT EXISTS settings (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS metrics (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts REAL NOT NULL,
    cpu REAL NOT NULL,
    ram REAL NOT NULL,
    swap REAL NOT NULL,
    disk REAL NOT NULL,
    load1 REAL NOT NULL,
    temp REAL,
    net_up REAL NOT NULL DEFAULT 0,
    net_down REAL NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_metrics_ts ON metrics(ts);
CREATE TABLE IF NOT EXISTS schedules (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    chat_id INTEGER NOT NULL,
    user_id INTEGER NOT NULL,
    name TEXT NOT NULL,
    cron_expr TEXT NOT NULL,
    command TEXT NOT NULL,
    enabled INTEGER NOT NULL DEFAULT 1,
    last_run_at REAL,
    created_at REAL NOT NULL,
    once_at REAL
);
CREATE TABLE IF NOT EXISTS audit_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts REAL NOT NULL,
    user_id INTEGER NOT NULL,
    username TEXT,
    action TEXT NOT NULL,
    target TEXT,
    detail TEXT,
    status TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_audit_ts ON audit_log(ts);
CREATE TABLE IF NOT EXISTS alert_state (
    key TEXT PRIMARY KEY,
    active INTEGER NOT NULL DEFAULT 0,
    since REAL,
    last_sent REAL,
    detail TEXT
);
CREATE TABLE IF NOT EXISTS chat_history (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL,
    role TEXT NOT NULL,
    content TEXT NOT NULL,
    ts REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_chat_user ON chat_history(user_id, id);
CREATE TABLE IF NOT EXISTS uptime_history (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts REAL NOT NULL,
    target TEXT NOT NULL,
    ok INTEGER NOT NULL,
    status_code INTEGER,
    response_ms REAL,
    ssl_days INTEGER
);
CREATE INDEX IF NOT EXISTS idx_uptime_ts ON uptime_history(ts);
"""


@dataclass(frozen=True)
class Schedule:
    id: int
    chat_id: int
    user_id: int
    name: str
    cron_expr: str
    command: str
    enabled: bool
    last_run_at: float | None
    created_at: float
    once_at: float | None = None


@dataclass(frozen=True)
class AlertState:
    key: str
    active: bool
    since: float | None
    last_sent: float | None
    detail: str


class Database:
    """Akses SQLite async. Satu koneksi dipakai bersama (autocommit)."""

    def __init__(self, path: Path | str) -> None:
        self.path = Path(path)
        self._conn: aiosqlite.Connection | None = None

    @property
    def conn(self) -> aiosqlite.Connection:
        if self._conn is None:
            raise RuntimeError("Database belum terhubung; panggil connect() dulu")
        return self._conn

    async def connect(self, defaults: Mapping[str, str] | None = None) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = await aiosqlite.connect(self.path, isolation_level=None)
        self._conn.row_factory = aiosqlite.Row
        await self._conn.execute("PRAGMA journal_mode=WAL")
        await self._conn.execute("PRAGMA synchronous=NORMAL")
        await self._conn.executescript(SCHEMA)
        await self._migrate()
        if defaults:
            await self._conn.executemany(
                "INSERT OR IGNORE INTO settings (key, value) VALUES (?, ?)",
                [(key, str(value)) for key, value in defaults.items()],
            )

    async def _migrate(self) -> None:
        """Tambahkan kolom baru pada database lama tanpa menghapus data."""
        async with self._conn.execute("PRAGMA table_info(schedules)") as cur:
            columns = {row[1] for row in await cur.fetchall()}
        if "once_at" not in columns:
            await self._conn.execute("ALTER TABLE schedules ADD COLUMN once_at REAL")

    async def close(self) -> None:
        if self._conn is not None:
            await self._conn.close()
            self._conn = None

    # ---------- settings ----------

    async def get_setting(self, key: str, default: str | None = None) -> str | None:
        async with self.conn.execute("SELECT value FROM settings WHERE key = ?", (key,)) as cur:
            row = await cur.fetchone()
        return row["value"] if row is not None else default

    async def set_setting(self, key: str, value: str) -> None:
        await self.conn.execute(
            "INSERT INTO settings (key, value) VALUES (?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (key, str(value)),
        )

    async def get_all_settings(self) -> dict[str, str]:
        async with self.conn.execute("SELECT key, value FROM settings") as cur:
            rows = await cur.fetchall()
        return {row["key"]: row["value"] for row in rows}

    async def get_int(self, key: str, default: int) -> int:
        raw = await self.get_setting(key)
        try:
            return int(str(raw).strip()) if raw is not None else default
        except (TypeError, ValueError):
            return default

    async def get_float(self, key: str, default: float) -> float:
        raw = await self.get_setting(key)
        try:
            return float(str(raw).strip()) if raw is not None else default
        except (TypeError, ValueError):
            return default

    async def get_bool(self, key: str, default: bool) -> bool:
        raw = await self.get_setting(key)
        if raw is None:
            return default
        return str(raw).strip().lower() in {"1", "true", "yes", "ya", "on"}

    # ---------- metrik ----------

    async def insert_metric(
        self,
        *,
        ts: float,
        cpu: float,
        ram: float,
        swap: float,
        disk: float,
        load1: float,
        temp: float | None,
        net_up: float,
        net_down: float,
    ) -> None:
        await self.conn.execute(
            "INSERT INTO metrics (ts, cpu, ram, swap, disk, load1, temp, net_up, net_down) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (ts, cpu, ram, swap, disk, load1, temp, net_up, net_down),
        )

    async def get_metrics_since(self, since_ts: float) -> list[dict[str, Any]]:
        async with self.conn.execute(
            "SELECT ts, cpu, ram, swap, disk, load1, temp, net_up, net_down "
            "FROM metrics WHERE ts >= ? ORDER BY ts ASC",
            (since_ts,),
        ) as cur:
            return [dict(row) for row in await cur.fetchall()]

    async def get_metric_summary(self, since_ts: float) -> dict[str, Any]:
        async with self.conn.execute(
            "SELECT COUNT(*) AS n, AVG(cpu) AS avg_cpu, MAX(cpu) AS max_cpu, "
            "AVG(ram) AS avg_ram, MAX(ram) AS max_ram, MAX(disk) AS max_disk, "
            "MAX(temp) AS max_temp, AVG(load1) AS avg_load1, MAX(load1) AS max_load1 "
            "FROM metrics WHERE ts >= ?",
            (since_ts,),
        ) as cur:
            row = await cur.fetchone()
        result: dict[str, Any] = {
            "count": int(row["n"] or 0),
            "avg_cpu": float(row["avg_cpu"] or 0.0),
            "max_cpu": float(row["max_cpu"] or 0.0),
            "avg_ram": float(row["avg_ram"] or 0.0),
            "max_ram": float(row["max_ram"] or 0.0),
            "max_disk": float(row["max_disk"] or 0.0),
            "max_temp": float(row["max_temp"]) if row["max_temp"] is not None else None,
            "avg_load1": float(row["avg_load1"] or 0.0),
            "max_load1": float(row["max_load1"] or 0.0),
        }
        return result

    async def delete_metrics_before(self, cutoff_ts: float) -> int:
        cur = await self.conn.execute("DELETE FROM metrics WHERE ts < ?", (cutoff_ts,))
        await self.conn.execute("DELETE FROM uptime_history WHERE ts < ?", (cutoff_ts,))
        return cur.rowcount if cur.rowcount is not None else 0

    # ---------- jadwal custom ----------

    @staticmethod
    def _row_to_schedule(row: aiosqlite.Row) -> Schedule:
        return Schedule(
            id=int(row["id"]),
            chat_id=int(row["chat_id"]),
            user_id=int(row["user_id"]),
            name=str(row["name"]),
            cron_expr=str(row["cron_expr"]),
            command=str(row["command"]),
            enabled=bool(row["enabled"]),
            last_run_at=float(row["last_run_at"]) if row["last_run_at"] is not None else None,
            created_at=float(row["created_at"]),
            once_at=float(row["once_at"]) if row["once_at"] is not None else None,
        )

    async def add_schedule(
        self,
        *,
        chat_id: int,
        user_id: int,
        name: str,
        cron_expr: str,
        command: str,
        once_at: float | None = None,
    ) -> int:
        cur = await self.conn.execute(
            "INSERT INTO schedules (chat_id, user_id, name, cron_expr, command, enabled, created_at, once_at) "
            "VALUES (?, ?, ?, ?, ?, 1, ?, ?)",
            (chat_id, user_id, name, cron_expr, command, time.time(), once_at),
        )
        return int(cur.lastrowid or 0)

    async def get_schedule(self, schedule_id: int) -> Schedule | None:
        async with self.conn.execute("SELECT * FROM schedules WHERE id = ?", (schedule_id,)) as cur:
            row = await cur.fetchone()
        return self._row_to_schedule(row) if row is not None else None

    async def list_schedules(self) -> list[Schedule]:
        async with self.conn.execute("SELECT * FROM schedules ORDER BY id ASC") as cur:
            rows = await cur.fetchall()
        return [self._row_to_schedule(row) for row in rows]

    async def delete_schedule(self, schedule_id: int) -> bool:
        cur = await self.conn.execute("DELETE FROM schedules WHERE id = ?", (schedule_id,))
        return bool(cur.rowcount)

    async def update_schedule_last_run(self, schedule_id: int, ts: float) -> None:
        await self.conn.execute("UPDATE schedules SET last_run_at = ? WHERE id = ?", (ts, schedule_id))

    # ---------- audit log ----------

    async def add_audit(
        self,
        *,
        user_id: int,
        username: str,
        action: str,
        target: str = "",
        detail: str = "",
        status: str = "ok",
        ts: float | None = None,
    ) -> None:
        await self.conn.execute(
            "INSERT INTO audit_log (ts, user_id, username, action, target, detail, status) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            (time.time() if ts is None else ts, user_id, username, action, target, detail, status),
        )

    async def list_audit(self, limit: int = 20) -> list[dict[str, Any]]:
        async with self.conn.execute(
            "SELECT ts, user_id, username, action, target, detail, status "
            "FROM audit_log ORDER BY id DESC LIMIT ?",
            (limit,),
        ) as cur:
            return [dict(row) for row in await cur.fetchall()]

    # ---------- state alert (anti-spam) ----------

    async def get_alert_state(self, key: str) -> AlertState | None:
        async with self.conn.execute("SELECT * FROM alert_state WHERE key = ?", (key,)) as cur:
            row = await cur.fetchone()
        if row is None:
            return None
        return AlertState(
            key=str(row["key"]),
            active=bool(row["active"]),
            since=float(row["since"]) if row["since"] is not None else None,
            last_sent=float(row["last_sent"]) if row["last_sent"] is not None else None,
            detail=str(row["detail"] or ""),
        )

    async def set_alert_state(
        self, key: str, *, active: bool, since: float | None, last_sent: float | None, detail: str = ""
    ) -> None:
        await self.conn.execute(
            "INSERT INTO alert_state (key, active, since, last_sent, detail) VALUES (?, ?, ?, ?, ?) "
            "ON CONFLICT(key) DO UPDATE SET active = excluded.active, since = excluded.since, "
            "last_sent = excluded.last_sent, detail = excluded.detail",
            (key, 1 if active else 0, since, last_sent, detail),
        )

    async def delete_alert_state(self, key: str) -> None:
        await self.conn.execute("DELETE FROM alert_state WHERE key = ?", (key,))

    # ---------- riwayat chat AI ----------

    async def add_chat_message(self, user_id: int, role: str, content: str, ts: float | None = None) -> None:
        await self.conn.execute(
            "INSERT INTO chat_history (user_id, role, content, ts) VALUES (?, ?, ?, ?)",
            (user_id, role, content, time.time() if ts is None else ts),
        )

    async def get_chat_history(self, user_id: int, limit: int = 10) -> list[dict[str, str]]:
        if limit <= 0:
            return []
        async with self.conn.execute(
            "SELECT role, content FROM ("
            "  SELECT id, role, content FROM chat_history WHERE user_id = ? ORDER BY id DESC LIMIT ?"
            ") ORDER BY id ASC",
            (user_id, limit),
        ) as cur:
            rows = await cur.fetchall()
        return [{"role": str(r["role"]), "content": str(r["content"])} for r in rows]

    async def clear_chat_history(self, user_id: int) -> None:
        await self.conn.execute("DELETE FROM chat_history WHERE user_id = ?", (user_id,))

    async def trim_chat_history(self, user_id: int, keep: int = 40) -> None:
        await self.conn.execute(
            "DELETE FROM chat_history WHERE user_id = ? AND id NOT IN ("
            "  SELECT id FROM chat_history WHERE user_id = ? ORDER BY id DESC LIMIT ?"
            ")",
            (user_id, user_id, keep),
        )

    # ---------- uptime ----------

    async def insert_uptime(
        self,
        *,
        ts: float,
        target: str,
        ok: bool,
        status_code: int | None,
        response_ms: float | None,
        ssl_days: int | None,
    ) -> None:
        await self.conn.execute(
            "INSERT INTO uptime_history (ts, target, ok, status_code, response_ms, ssl_days) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (ts, target, 1 if ok else 0, status_code, response_ms, ssl_days),
        )

    async def get_uptime_summary(self, since_ts: float) -> list[dict[str, Any]]:
        async with self.conn.execute(
            "SELECT target, COUNT(*) AS total, SUM(ok) AS ok_count, "
            "AVG(CASE WHEN ok = 1 THEN response_ms END) AS avg_ms "
            "FROM uptime_history WHERE ts >= ? GROUP BY target ORDER BY target ASC",
            (since_ts,),
        ) as cur:
            rows = await cur.fetchall()
        return [
            {
                "target": str(r["target"]),
                "total": int(r["total"] or 0),
                "ok_count": int(r["ok_count"] or 0),
                "avg_ms": float(r["avg_ms"]) if r["avg_ms"] is not None else None,
            }
            for r in rows
        ]

    async def get_latest_uptime(self) -> list[dict[str, Any]]:
        async with self.conn.execute(
            "SELECT u.target, u.ts, u.ok, u.status_code, u.response_ms, u.ssl_days "
            "FROM uptime_history u JOIN ("
            "  SELECT target, MAX(id) AS max_id FROM uptime_history GROUP BY target"
            ") latest ON u.id = latest.max_id ORDER BY u.target ASC"
        ) as cur:
            rows = await cur.fetchall()
        return [dict(r) for r in rows]
