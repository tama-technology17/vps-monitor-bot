"""Test validasi cron jadwal custom & util terkait."""

from __future__ import annotations

from zoneinfo import ZoneInfo

import pytest

from bot.scheduler import jobs
from bot.scheduler.jobs import MIN_CRON_GAP_SECONDS, next_run_time, validate_cron
from bot.scheduler.reports import COMMAND_KEYS, normalize_command

JKT = ZoneInfo("Asia/Jakarta")


@pytest.mark.parametrize(
    "expr",
    ["0 8 * * *", "*/15 * * * *", "0 9 * * 1", "30 3 1 * *", " 0   20  *  *  * ", "*/5 * * * *"],
)
def test_validate_cron_accepts(expr):
    ok, message = validate_cron(expr, JKT)
    assert ok, message
    assert "Jadwal berikutnya" in message


@pytest.mark.parametrize(
    "expr",
    [
        "",
        "   ",
        "* * * * *",          # tiap menit → terlalu sering
        "*/2 * * * *",
        "0 8 * *",            # cuma 4 field
        "0 8 * * * *",        # 6 field
        "60 8 * * *",         # menit tidak valid
        "0 25 * * *",         # jam tidak valid
        "0 8 * * 9",          # hari tidak valid
        "tidak valid",
        "0 8 * *",
        "x" * 120,
    ],
)
def test_validate_cron_rejects(expr):
    ok, message = validate_cron(expr, JKT)
    assert not ok
    assert message


def test_min_gap_constant():
    assert MIN_CRON_GAP_SECONDS == 300


def test_next_run_time():
    from datetime import datetime

    now = datetime(2026, 1, 1, 7, 0, tzinfo=JKT)
    nxt = next_run_time("0 8 * * *", JKT, after=now)
    assert nxt is not None
    assert (nxt.year, nxt.month, nxt.day, nxt.hour, nxt.minute) == (2026, 1, 1, 8, 0)
    assert next_run_time("invalid", JKT) is None


def test_normalize_command():
    assert normalize_command("/STATUS") == "status"
    assert normalize_command("status@MyBot") == "status"
    assert normalize_command(" /cpu ") == "cpu"
    assert normalize_command("/unknown") is None
    assert set(COMMAND_KEYS) == {
        "status", "cpu", "ram", "disk", "network", "services",
        "docker", "security", "uptime", "suhu", "proses",
    }


def test_normalize_command_aliases():
    assert normalize_command("web") == "uptime"
    assert normalize_command("website") == "uptime"
    assert normalize_command("/SSL") == "uptime"
    assert normalize_command("fan") == "suhu"
    assert normalize_command("kipas") == "suhu"
    assert normalize_command("temp") == "suhu"
    assert normalize_command("top") == "proses"
    assert normalize_command("process") == "proses"
    assert normalize_command("memory") == "ram"
    assert normalize_command("service") == "services"
    assert normalize_command("keamanan") == "security"
    assert normalize_command("docker") == "docker"


@pytest.mark.asyncio
async def test_add_cron_job_once_uses_date_trigger():
    from datetime import datetime, timedelta
    from apscheduler.triggers.date import DateTrigger
    from bot.database import Schedule

    class FakeScheduler:
        def __init__(self):
            self.jobs: list[dict] = []

        def add_job(self, func, **kwargs):
            self.jobs.append({"func": func, **kwargs})

    class FakeState:
        cron_scheduler = FakeScheduler()

        async def tz(self):
            return JKT

    run_at = datetime.now(JKT) + timedelta(hours=1)
    sched = Schedule(
        id=5,
        chat_id=9,
        user_id=1,
        name="Sekali",
        cron_expr="",
        command="cpu,ram",
        enabled=True,
        last_run_at=None,
        created_at=1.0,
        once_at=run_at.timestamp(),
    )
    state = FakeState()
    await jobs.add_cron_job(state, sched)
    job = state.cron_scheduler.jobs[0]
    assert isinstance(job["trigger"], DateTrigger)
    assert job["trigger"].run_date.timestamp() == pytest.approx(run_at.timestamp(), abs=1.0)
    assert job["id"] == "custom:5"
    assert job["args"] == [state, 5]


@pytest.mark.asyncio
async def test_run_scheduled_command_once_deletes_after_send(monkeypatch):
    from datetime import datetime, timedelta
    from bot.database import Schedule

    run_at = datetime.now(JKT) + timedelta(minutes=5)
    sched = Schedule(
        id=8,
        chat_id=77,
        user_id=1,
        name="Sekali",
        cron_expr="",
        command="uptime,suhu",
        enabled=True,
        last_run_at=None,
        created_at=1.0,
        once_at=run_at.timestamp(),
    )
    updated: list[tuple[int, float]] = []
    deleted: list[int] = []
    sent: list[dict] = []

    class FakeDB:
        async def get_schedule(self, schedule_id):
            return sched if schedule_id == 8 else None

        async def update_schedule_last_run(self, schedule_id, ts):
            updated.append((schedule_id, ts))

        async def delete_schedule(self, schedule_id):
            deleted.append(schedule_id)
            return True

    class FakeState:
        db = FakeDB()
        bot = object()

    async def fake_render_commands(state, command):
        return "LAPORAN SEKALI"

    async def fake_send_long(bot, chat_id, text, **kwargs):
        sent.append({"chat_id": chat_id, "text": text, **kwargs})

    monkeypatch.setattr(jobs.reports, "render_commands", fake_render_commands)
    monkeypatch.setattr(jobs, "send_long", fake_send_long)

    await jobs.run_scheduled_command(FakeState(), 8)
    assert updated and updated[0][0] == 8
    assert deleted == [8]
    assert len(sent) == 1 and sent[0]["text"] == "LAPORAN SEKALI"
    assert sent[0]["file_name"] == "jadwal-uptime-suhu.txt"


@pytest.mark.asyncio
async def test_load_custom_schedules_deletes_past_once(monkeypatch):
    import time
    from bot.database import Schedule

    past = Schedule(1, 9, 1, "Lama", "", "cpu", True, None, 1.0, once_at=time.time() - 600)
    future = Schedule(2, 9, 1, "Nanti", "", "ram", True, None, 1.0, once_at=time.time() + 600)
    recurring = Schedule(3, 9, 1, "Harian", "0 8 * * *", "disk", True, None, 1.0)
    deleted: list[int] = []
    registered: list[int] = []

    class FakeDB:
        async def list_schedules(self):
            return [past, future, recurring]

        async def delete_schedule(self, schedule_id):
            deleted.append(schedule_id)
            return True

    class FakeState:
        db = FakeDB()
        cron_scheduler = object()

    async def fake_add(state, sched):
        registered.append(sched.id)

    monkeypatch.setattr(jobs, "add_cron_job", fake_add)
    await jobs.load_custom_schedules(FakeState())
    assert deleted == [1]
    assert registered == [2, 3]
