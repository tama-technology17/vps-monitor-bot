"""Test konfigurasi jadwal via AI: parser rencana, multi-perintah, preset, handler fallback."""

from __future__ import annotations

import time
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest

from bot.ai.client import AIResult
from bot.config import parse_settings
from bot.database import Database, Schedule
from bot.handlers import schedule, schedule_ai
from bot.scheduler import jobs, reports
from bot.scheduler.ai_plan import PlanValidationError, build_planner_prompt, parse_plan
from bot.utils.auth import RateLimiter
from bot.utils.keyboards import CRON_PRESETS

JKT = ZoneInfo("Asia/Jakarta")


# ---------- parse_commands / commands_label ----------


def test_parse_commands_orders_and_dedupes():
    assert reports.parse_commands("ram, /cpu, ram") == ["ram", "cpu"]
    assert reports.parse_commands(["/CPU", "disk", "cpu"]) == ["cpu", "disk"]
    assert reports.parse_commands("status") == ["status"]


@pytest.mark.parametrize("raw", ["", "   ", ["", "  "], [], "cpu, shell", "/rm -rf", None])
def test_parse_commands_rejects_empty_or_invalid(raw):
    assert reports.parse_commands(raw) is None


def test_commands_label():
    assert reports.commands_label("cpu,ram") == "/cpu, /ram"
    assert reports.commands_label("/CPU") == "/cpu"
    assert reports.commands_label("") == "-"
    assert reports.commands_label("bogus") == "/bogus"


def test_parse_commands_accepts_natural_aliases():
    assert reports.parse_commands("web, fan, top") == ["uptime", "suhu", "proses"]
    assert reports.parse_commands(["website", "kipas", "process", "memory"]) == [
        "uptime", "suhu", "proses", "ram",
    ]
    assert reports.commands_label("web, fan") == "/uptime, /suhu"


# ---------- render_commands ----------


class _FakeState:
    def __init__(self, tz=JKT):
        self._tz = tz

    async def tz(self):
        return self._tz


@pytest.mark.asyncio
async def test_render_commands_single_unchanged(monkeypatch):
    calls: list[str] = []

    async def fake_render(state, command):
        calls.append(command)
        return f"<b>{command.upper()}</b>\n\n<i>🕒 Diperbarui: 18-12-2026 12:00:00</i>"

    monkeypatch.setattr(reports, "render_command", fake_render)
    out = await reports.render_commands(_FakeState(), "cpu")
    assert calls == ["cpu"]
    assert out == "<b>CPU</b>\n\n<i>🕒 Diperbarui: 18-12-2026 12:00:00</i>"


@pytest.mark.asyncio
async def test_render_commands_combines_multi_with_single_footer(monkeypatch):
    calls: list[str] = []

    async def fake_render(state, command):
        calls.append(command)
        # Footer timestamp sengaja berbeda per laporan untuk memastikan footer lama dibuang.
        return f"<b>{command.upper()}</b>\nisi {command}\n\n<i>🕒 Diperbarui: 18-12-2026 12:0{len(calls)}:00</i>"

    monkeypatch.setattr(reports, "render_command", fake_render)
    out = await reports.render_commands(_FakeState(), "cpu, ram")

    assert calls == ["cpu", "ram"]
    assert out.count("🕒") == 1
    assert "Diperbarui" in out
    assert "<b>CPU</b>" in out and "isi cpu" in out
    assert "<b>RAM</b>" in out and "isi ram" in out
    assert out.index("<b>CPU</b>") < out.index("<b>RAM</b>")
    assert "────" in out
    assert "<code>/cpu</code>" in out and "<code>/ram</code>" in out


# ---------- ai_plan: prompt & parser ----------


def test_build_planner_prompt_contains_context_and_rules():
    from datetime import datetime

    now = datetime(2026, 12, 18, 12, 30, tzinfo=JKT)
    prompt = build_planner_prompt(now, JKT)
    assert "18-12-2026" in prompt
    assert "12:30" in prompt
    assert "Asia/Jakarta" in prompt
    assert "need_info" in prompt and "ready" in prompt and "unsupported" in prompt
    assert "mon" in prompt and "sun" in prompt
    assert "cpu" in prompt and "ram" in prompt
    assert "JSON" in prompt
    for term in ("uptime", "suhu", "proses", "fan", "web", "once_at", "sekali jalan"):
        assert term in prompt.lower()


def test_parse_plan_ready_with_code_fence():
    raw = """```json
    {
      "status": "ready",
      "message": "",
      "name": "  Info CPU dan RAM siang  ",
      "cron_expr": "40  12 * * *",
      "commands": ["/cpu", "RAM", "cpu"],
      "schedule_desc": "Setiap hari pukul 12:40"
    }
    ```"""
    plan = parse_plan(raw, JKT)
    assert plan.status == "ready"
    assert plan.name == "Info CPU dan RAM siang"
    assert plan.cron_expr == "40 12 * * *"
    assert plan.commands == ("cpu", "ram")
    assert plan.schedule_desc == "Setiap hari pukul 12:40"


def test_parse_plan_ready_accepts_comma_command_string():
    raw = (
        '{"status":"ready","name":"Malam","cron_expr":"0 20 * * *",'
        '"commands":"disk, network","schedule_desc":"Tiap hari 20:00"}'
    )
    plan = parse_plan(raw, JKT)
    assert plan.commands == ("disk", "network")


def test_parse_plan_need_info():
    raw = (
        '{"status":"need_info","message":"Jadwal jam 12:40 ini setiap hari atau hanya hari tertentu?",'
        '"name":"","cron_expr":"","commands":[],"schedule_desc":""}'
    )
    plan = parse_plan(raw, JKT)
    assert plan.status == "need_info"
    assert "setiap hari" in plan.message


def test_parse_plan_unsupported():
    raw = '{"status":"unsupported","message":"Interval minimal 5 menit, jadi tiap menit tidak didukung."}'
    plan = parse_plan(raw, JKT)
    assert plan.status == "unsupported"
    assert "5 menit" in plan.message


@pytest.mark.parametrize(
    "raw",
    [
        "",
        "bukan json",
        "[]",
        '{"status":"unknown","message":"x"}',
        '{"status":"need_info"}',
        '{"status":"need_info","message":"   "}',
        '{"status":"unsupported"}',
        '{"status":"ready","name":"","cron_expr":"0 8 * * *","commands":["cpu"]}',
        '{"status":"ready","name":"' + "x" * 41 + '","cron_expr":"0 8 * * *","commands":["cpu"]}',
        '{"status":"ready","name":"Pagi","cron_expr":"0 8 * *","commands":["cpu"]}',
        '{"status":"ready","name":"Pagi","cron_expr":"* * * * *","commands":["cpu"]}',
        '{"status":"ready","name":"Pagi","cron_expr":"0 8 * * *","commands":["cpu","shell"]}',
        '{"status":"ready","name":"Pagi","cron_expr":"0 8 * * *","commands":[]}',
        '{"status":"ready","name":"Pagi","cron_expr":"0 8 * * *"}',
    ],
)
def test_parse_plan_rejects_invalid(raw):
    with pytest.raises(PlanValidationError) as excinfo:
        parse_plan(raw, JKT)
    assert str(excinfo.value)


def test_parse_plan_ready_once_at():
    from datetime import datetime

    now = datetime(2026, 12, 18, 13, 0, tzinfo=JKT)
    raw = (
        '{"status":"ready","message":"","name":"Cek fan & web","cron_expr":"","once_at":"2026-12-18T13:05:00+07:00",'
        '"commands":["fan","uptime","web"],"schedule_desc":"Sekali jalan pukul 13:05"}'
    )
    plan = parse_plan(raw, JKT, now=now)
    assert plan.status == "ready"
    assert plan.once_at == "2026-12-18T13:05:00+07:00"
    assert plan.cron_expr == ""
    assert plan.commands == ("suhu", "uptime")


def test_parse_plan_once_at_naive_gets_timezone():
    from datetime import datetime

    now = datetime(2026, 12, 18, 13, 0, tzinfo=JKT)
    raw = (
        '{"status":"ready","name":"Sekali","once_at":"2026-12-18T14:00:00",'
        '"commands":["cpu"],"schedule_desc":"Sekali"}'
    )
    plan = parse_plan(raw, JKT, now=now)
    assert plan.once_at == "2026-12-18T14:00:00+07:00"


@pytest.mark.parametrize(
    "once_at",
    ["2026-12-18T12:59:00+07:00", "bukan-waktu", "2028-01-01T00:00:00+07:00"],
)
def test_parse_plan_rejects_invalid_or_past_once_at(once_at):
    from datetime import datetime

    now = datetime(2026, 12, 18, 13, 0, tzinfo=JKT)
    raw = (
        '{"status":"ready","name":"Sekali","once_at":"' + once_at + '",'
        '"commands":["cpu"],"schedule_desc":"Sekali"}'
    )
    with pytest.raises(PlanValidationError):
        parse_plan(raw, JKT, now=now)


@pytest.mark.parametrize(
    ("command", "expected_term"),
    [("uptime", "Uptime"), ("web", "Uptime"), ("suhu", "Suhu"), ("fan", "Fan"), ("proses", "Top Proses")],
)
@pytest.mark.asyncio
async def test_render_command_new_features(monkeypatch, command, expected_term):
    from bot.monitors.cpu import CpuInfo, ProcInfo
    from bot.monitors.memory import MemoryInfo
    from bot.monitors.sensors import FanReading, SensorInfo, TempReading
    from bot.monitors.uptime import UptimeResult

    settings = parse_settings(
        {
            "BOT_TOKEN": "t",
            "ADMIN_IDS": "1",
            "UPTIME_TARGETS": "https://example.com",
        }
    )
    state = SimpleNamespace(settings=settings)
    state.tz = _make_state(_FakeAI()).tz

    async def fake_check_targets(urls, timeout=10.0):
        return [UptimeResult(url=u, ok=True, status_code=200, response_ms=123.0, ssl_days=45) for u in urls]

    async def fake_collect_sensors():
        return SensorInfo(
            temps=[TempReading(chip="coretemp", label="Package id 0", current_c=64.0)],
            fans=[FanReading(chip="it87", label="fan1", rpm=1500)],
        )

    procs = [ProcInfo(pid=7, name="nginx", user="www-data", cpu=12.0, mem=2.0, rss=1024 * 1024)]

    async def fake_collect_cpu(top_n=5):
        return CpuInfo(percent=20.0, load=(0.5, 0.4, 0.3), procs=procs, cores=2)

    async def fake_collect_memory(top_n=5):
        return MemoryInfo(1000, 400, 600, 100, 200, 100, 60.0, top_procs=procs)

    monkeypatch.setattr(reports.uptime_mon, "check_targets", fake_check_targets)
    monkeypatch.setattr(reports.sensors_mon, "collect_sensors", fake_collect_sensors)
    monkeypatch.setattr(reports.cpu_mon, "collect_cpu", fake_collect_cpu)
    monkeypatch.setattr(reports.memory_mon, "collect_memory", fake_collect_memory)

    out = await reports.render_command(state, command)
    assert expected_term in out
    assert "Diperbarui" in out
    if command in ("uptime", "web"):
        assert "https://example.com" in out and "HTTP 200" in out
    if command in ("suhu", "fan"):
        assert "64.0°C" in out and "1500 RPM" in out
    if command == "proses":
        assert "nginx" in out


@pytest.mark.asyncio
async def test_render_command_uptime_without_targets(monkeypatch):
    settings = parse_settings({"BOT_TOKEN": "t", "ADMIN_IDS": "1"})
    state = SimpleNamespace(settings=settings)
    state.tz = _make_state(_FakeAI()).tz
    out = await reports.render_command(state, "uptime")
    assert "UPTIME_TARGETS" in out


def test_parse_plan_weekday_name_lands_on_monday():
    raw = (
        '{"status":"ready","name":"Senin pagi","cron_expr":"0 9 * * mon",'
        '"commands":["status"],"schedule_desc":"Setiap Senin 09:00"}'
    )
    plan = parse_plan(raw, JKT)
    nxt = jobs.next_run_time(plan.cron_expr, JKT)
    assert nxt is not None
    assert nxt.weekday() == 0  # Senin
    assert (nxt.hour, nxt.minute) == (9, 0)


def test_parse_plan_weekday_range_mon_fri_lands_on_weekday():
    raw = (
        '{"status":"ready","name":"Hari kerja","cron_expr":"0 8 * * mon-fri",'
        '"commands":["disk","network"],"schedule_desc":"Senin–Jumat 08:00"}'
    )
    plan = parse_plan(raw, JKT)
    nxt = jobs.next_run_time(plan.cron_expr, JKT)
    assert nxt is not None
    assert nxt.weekday() in (0, 1, 2, 3, 4)
    assert (nxt.hour, nxt.minute) == (8, 0)


# ---------- preset cron & jobs ----------


def test_cron_preset_monday_uses_name_and_lands_on_monday():
    senin = [(label, expr) for label, expr in CRON_PRESETS if "Senin" in label]
    assert senin, "preset Senin harus ada"
    label, expr = senin[0]
    assert expr.endswith(" mon")
    nxt = jobs.next_run_time(expr, JKT)
    assert nxt is not None and nxt.weekday() == 0


@pytest.mark.asyncio
async def test_run_scheduled_command_renders_multi_commands(monkeypatch):
    sched = Schedule(
        id=7,
        chat_id=99,
        user_id=1,
        name="Siang",
        cron_expr="40 12 * * *",
        command="cpu,ram",
        enabled=True,
        last_run_at=None,
        created_at=1.0,
    )
    updated: list[tuple[int, float]] = []
    rendered: list[tuple[object, str]] = []
    sent: list[dict] = []

    class FakeDB:
        async def get_schedule(self, schedule_id: int):
            return sched if schedule_id == 7 else None

        async def update_schedule_last_run(self, schedule_id: int, ts: float):
            updated.append((schedule_id, ts))

    class FakeState:
        db = FakeDB()
        bot = object()

    async def fake_render_commands(state, command):
        rendered.append((state, command))
        return "LAPORAN GABUNGAN"

    async def fake_send_long(bot, chat_id, text, **kwargs):
        sent.append({"bot": bot, "chat_id": chat_id, "text": text, **kwargs})

    monkeypatch.setattr(jobs.reports, "render_commands", fake_render_commands)
    monkeypatch.setattr(jobs, "send_long", fake_send_long)

    state = FakeState()
    await jobs.run_scheduled_command(state, 7)

    assert rendered == [(state, "cpu,ram")]
    assert len(sent) == 1
    assert sent[0]["chat_id"] == 99
    assert sent[0]["text"] == "LAPORAN GABUNGAN"
    assert sent[0]["file_name"] == "jadwal-cpu-ram.txt"
    assert updated and updated[0][0] == 7


# ---------- register_schedule ----------


class _RegState:
    def __init__(self, db, tz=JKT):
        self.db = db
        self.settings = parse_settings({"BOT_TOKEN": "t", "ADMIN_IDS": "1"})
        self._tz = tz

    async def tz(self):
        return self._tz


@pytest.mark.asyncio
async def test_register_schedule_persists_multi_commands_and_audits(tmp_path, monkeypatch):
    db = Database(tmp_path / "bot.sqlite3")
    await db.connect()
    registered: list[Schedule] = []

    async def fake_add_cron_job(state, sched):
        registered.append(sched)

    monkeypatch.setattr(schedule, "add_cron_job", fake_add_cron_job)
    state = _RegState(db)
    try:
        schedule_id, error = await schedule.register_schedule(
            state,
            chat_id=99,
            user_id=1,
            username="admin",
            name="Siang",
            cron_expr="40 12 * * *",
            command="cpu,ram",
            via_ai=True,
        )
        assert error == ""
        assert schedule_id is not None and schedule_id > 0
        saved = await db.get_schedule(schedule_id)
        assert saved is not None
        assert saved.command == "cpu,ram"
        assert saved.cron_expr == "40 12 * * *"
        assert len(registered) == 1 and registered[0].id == schedule_id
        audits = await db.list_audit(5)
        assert audits[0]["action"] == "schedule_add"
        assert "cpu,ram" in audits[0]["detail"]
        assert "AI" in audits[0]["detail"]

        # Validasi ulang oleh server: cron invalid ditolak, tidak ada baris baru.
        bad_id, bad_error = await schedule.register_schedule(
            state,
            chat_id=99,
            user_id=1,
            username="admin",
            name="Bad",
            cron_expr="* * * * *",
            command="cpu",
        )
        assert bad_id is None and bad_error
        assert len(await db.list_schedules()) == 1
    finally:
        await db.close()


@pytest.mark.asyncio
async def test_register_schedule_rolls_back_when_scheduler_fails(tmp_path, monkeypatch):
    db = Database(tmp_path / "bot.sqlite3")
    await db.connect()

    async def boom(state, sched):
        raise RuntimeError("scheduler mati")

    monkeypatch.setattr(schedule, "add_cron_job", boom)
    state = _RegState(db)
    try:
        schedule_id, error = await schedule.register_schedule(
            state,
            chat_id=99,
            user_id=1,
            username="admin",
            name="Siang",
            cron_expr="40 12 * * *",
            command="cpu,ram",
        )
        assert schedule_id is None
        assert "scheduler" in error.lower()
        assert await db.list_schedules() == []
    finally:
        await db.close()


# ---------- handler schedule_ai ----------


class _FakeBot:
    def __init__(self):
        self.sent: list[dict] = []
        self.edited: list[dict] = []
        self._next_id = 100

    async def send_message(self, **kwargs):
        self.sent.append(kwargs)
        msg = SimpleNamespace(chat_id=kwargs["chat_id"], message_id=self._next_id)
        self._next_id += 1
        return msg

    async def edit_message_text(self, **kwargs):
        self.edited.append(kwargs)


class _FakeMessage:
    def __init__(self, chat_id=1):
        self.chat_id = chat_id
        self.replies: list[dict] = []

    async def reply_text(self, text, **kwargs):
        self.replies.append({"text": text, **kwargs})


class _FakeAI:
    def __init__(self, result: AIResult | None = None, *, providers=True):
        self.providers = [object()] if providers else []
        self.result = result or AIResult(error="provider down")
        self.calls: list[dict] = []

    async def ask(self, **kwargs):
        self.calls.append(kwargs)
        return self.result


class _Ctx:
    def __init__(self, state):
        self.application = SimpleNamespace(bot_data={"state": state})
        self.user_data: dict = {}
        self.bot = _FakeBot()


def _state(ai: _FakeAI):
    settings = parse_settings(
        {
            "BOT_TOKEN": "t",
            "ADMIN_IDS": "1",
            "NVIDIA_API_KEY": "test-key",
            "AI_MAX_OUTPUT_TOKENS": "1024",
        }
    )
    return SimpleNamespace(
        settings=settings,
        ai=ai,
        limiter=RateLimiter({"ai": (5, 60.0), "action": (5, 60.0)}),
        async_tz=JKT,
    )


def _make_state(ai: _FakeAI):
    state = _state(ai)

    async def tz():
        return JKT

    state.tz = tz
    return state


def _update(chat_id=1):
    return SimpleNamespace(
        effective_message=_FakeMessage(chat_id),
        effective_user=SimpleNamespace(id=1, username="admin"),
        effective_chat=SimpleNamespace(id=chat_id),
        callback_query=None,
    )


@pytest.mark.asyncio
async def test_handle_ai_input_falls_back_to_manual_on_ai_error():
    state = _make_state(_FakeAI(AIResult(error="provider down")))
    ctx = _Ctx(state)
    awaiting = {"kind": "schedule_ai", "history": [], "turns": 0, "ts": time.time()}
    ctx.user_data["awaiting"] = awaiting
    update = _update()

    await schedule_ai.handle_ai_input(update, ctx, awaiting, "Jam 12:40, info cpu, ram")

    pending = ctx.user_data.get("awaiting")
    assert isinstance(pending, dict)
    assert pending.get("kind") == "schedule"
    assert pending.get("step") == "name"
    assert "schedule_ai_plan" not in ctx.user_data
    # Loading message diedit menjadi pemberitahuan + langkah 1/3 wizard manual.
    assert ctx.bot.edited
    edited_text = ctx.bot.edited[-1]["text"]
    assert "langkah 1/3" in edited_text
    assert "manual" in edited_text.lower()


@pytest.mark.asyncio
async def test_handle_ai_input_need_info_keeps_session():
    answer = AIResult(
        text='{"status":"need_info","message":"Jadwal jam 12:40 ini setiap hari atau hanya hari tertentu?"}',
        provider="nvidia",
    )
    ai = _FakeAI(answer)
    state = _make_state(ai)
    ctx = _Ctx(state)
    awaiting = {"kind": "schedule_ai", "history": [], "turns": 0, "ts": time.time()}
    ctx.user_data["awaiting"] = awaiting
    update = _update()

    await schedule_ai.handle_ai_input(update, ctx, awaiting, "Jam 12:40, info cpu, ram")

    pending = ctx.user_data.get("awaiting")
    assert pending["kind"] == "schedule_ai"
    assert pending["turns"] == 1
    assert len(pending["history"]) == 2
    assert pending["history"][0]["role"] == "user"
    assert "setiap hari" in pending["history"][1]["content"]
    assert ctx.bot.edited
    assert "setiap hari" in ctx.bot.edited[-1]["text"]
    # AI dipanggil dengan budget reasoning minimum & tanpa tools, bukan 1024 dari .env.
    call = ai.calls[0]
    assert call["allow_tools"] is False
    assert call["max_tokens"] >= 4096


@pytest.mark.asyncio
class _FakeQuery:
    def __init__(self, data: str, chat_id: int = 1):
        self.data = data
        self.message = SimpleNamespace(chat_id=chat_id)
        self.edited: list[dict] = []
        self.answers: list[tuple[str | None, bool]] = []

    async def answer(self, text=None, show_alert: bool = False):
        self.answers.append((text, show_alert))

    async def edit_message_text(self, **kwargs):
        self.edited.append(kwargs)


@pytest.mark.asyncio
async def test_cb_schedule_ai_save_persists_schedule_via_ai(tmp_path, monkeypatch):
    db = Database(tmp_path / "bot.sqlite3")
    await db.connect()
    registered: list[Schedule] = []

    async def fake_add_cron_job(state, sched):
        registered.append(sched)

    monkeypatch.setattr(schedule, "add_cron_job", fake_add_cron_job)

    state = _RegState(db)
    state.ai = _FakeAI()
    state.limiter = RateLimiter({"ai": (5, 60.0), "action": (5, 60.0)})
    ctx = _Ctx(state)
    query = _FakeQuery("sch:ai:save")
    update = SimpleNamespace(
        effective_message=None,
        effective_user=SimpleNamespace(id=1, username="admin"),
        effective_chat=SimpleNamespace(id=1),
        callback_query=query,
    )
    ctx.user_data["schedule_ai_plan"] = {
        "name": "Info CPU dan RAM siang",
        "cron_expr": "40 12 * * *",
        "commands": ["cpu", "ram"],
        "schedule_desc": "Setiap hari pukul 12:40",
        "history": [],
        "turns": 1,
        "chat_id": 1,
        "user_id": 1,
        "ts": time.time(),
    }
    try:
        await schedule_ai.cb_schedule_ai(update, ctx)
        schedules = await db.list_schedules()
        assert len(schedules) == 1
        assert schedules[0].command == "cpu,ram"
        assert schedules[0].cron_expr == "40 12 * * *"
        assert len(registered) == 1
        assert "schedule_ai_plan" not in ctx.user_data
        assert ("Jadwal disimpan", False) in query.answers
        assert query.edited
        assert "Jadwal Custom Disimpan" in query.edited[-1]["text"]
        audits = await db.list_audit(5)
        assert audits[0]["action"] == "schedule_add"
        assert "via AI" in audits[0]["detail"]
    finally:
        await db.close()


@pytest.mark.asyncio
async def test_cb_schedule_ai_save_rejects_expired_plan():
    state = _make_state(_FakeAI())
    ctx = _Ctx(state)
    query = _FakeQuery("sch:ai:save")
    update = SimpleNamespace(
        effective_message=None,
        effective_user=SimpleNamespace(id=1, username="admin"),
        effective_chat=SimpleNamespace(id=1),
        callback_query=query,
    )
    ctx.user_data["schedule_ai_plan"] = {
        "name": "Kedaluwarsa",
        "cron_expr": "40 12 * * *",
        "commands": ["cpu"],
        "schedule_desc": "",
        "history": [],
        "turns": 1,
        "chat_id": 1,
        "user_id": 1,
        "ts": time.time() - 9999,
    }
    # Database minimal agar show_schedule_menu bisa membaca daftar jadwal.
    import tempfile
    from pathlib import Path

    with tempfile.TemporaryDirectory() as tmp:
        db = Database(Path(tmp) / "bot.sqlite3")
        await db.connect()
        state.db = db
        try:
            await schedule_ai.cb_schedule_ai(update, ctx)
            assert "schedule_ai_plan" not in ctx.user_data
            assert any(show for _text, show in query.answers)
            assert await db.list_schedules() == []
        finally:
            await db.close()


@pytest.mark.asyncio
async def test_cb_schedule_ai_save_once_persists_once_at(tmp_path, monkeypatch):
    from datetime import datetime, timedelta

    db = Database(tmp_path / "bot.sqlite3")
    await db.connect()
    registered: list[Schedule] = []

    async def fake_add_cron_job(state, sched):
        registered.append(sched)

    monkeypatch.setattr(schedule, "add_cron_job", fake_add_cron_job)
    state = _RegState(db)
    state.ai = _FakeAI()
    state.limiter = RateLimiter({"ai": (5, 60.0), "action": (5, 60.0)})
    ctx = _Ctx(state)
    query = _FakeQuery("sch:ai:save")
    update = SimpleNamespace(
        effective_message=None,
        effective_user=SimpleNamespace(id=1, username="admin"),
        effective_chat=SimpleNamespace(id=1),
        callback_query=query,
    )
    once_ts = (datetime.now(JKT) + timedelta(hours=2)).timestamp()
    ctx.user_data["schedule_ai_plan"] = {
        "name": "Cek fan & web sekali",
        "cron_expr": "",
        "once_at": once_ts,
        "commands": ["suhu", "uptime"],
        "schedule_desc": "Sekali jalan",
        "history": [],
        "turns": 1,
        "chat_id": 1,
        "user_id": 1,
        "ts": time.time(),
    }
    try:
        await schedule_ai.cb_schedule_ai(update, ctx)
        schedules = await db.list_schedules()
        assert len(schedules) == 1
        assert schedules[0].once_at == pytest.approx(once_ts, abs=1.0)
        assert schedules[0].cron_expr == ""
        assert schedules[0].command == "suhu,uptime"
        audits = await db.list_audit(5)
        assert "sekali" in audits[0]["detail"].lower()
        assert "via AI" in audits[0]["detail"]
        assert query.edited and "Sekali jalan" in query.edited[-1]["text"]
    finally:
        await db.close()


@pytest.mark.asyncio
async def test_handle_ai_input_ready_once_shows_once_summary():
    from datetime import datetime, timedelta

    once_dt = datetime.now(JKT) + timedelta(hours=2)
    raw = (
        '{"status":"ready","name":"Cek web sekali","cron_expr":"",'
        '"once_at":"' + once_dt.isoformat(timespec="seconds") + '",'
        '"commands":["web","fan"],"schedule_desc":"Sekali jalan"}'
    )
    ai = _FakeAI(AIResult(text=raw, provider="nvidia"))
    state = _make_state(ai)
    ctx = _Ctx(state)
    awaiting = {"kind": "schedule_ai", "history": [], "turns": 0, "ts": time.time()}
    ctx.user_data["awaiting"] = awaiting
    update = _update()

    await schedule_ai.handle_ai_input(update, ctx, awaiting, "Sekali saja nanti sore cek web dan fan")

    plan = ctx.user_data.get("schedule_ai_plan")
    assert plan is not None
    assert plan["once_at"] == pytest.approx(once_dt.timestamp(), abs=1.0)
    assert plan["cron_expr"] == ""
    assert plan["commands"] == ["uptime", "suhu"]
    text = ctx.bot.edited[-1]["text"]
    assert "Sekali jalan" in text
    assert "/uptime" in text and "/suhu" in text


@pytest.mark.asyncio
async def test_handle_ai_input_ready_shows_summary_with_save_button():
    answer = AIResult(
        text=(
            '{"status":"ready","name":"Info CPU dan RAM siang","cron_expr":"40 12 * * *",'
            '"commands":["cpu","ram"],"schedule_desc":"Setiap hari pukul 12:40","message":""}'
        ),
        provider="nvidia",
    )
    ai = _FakeAI(answer)
    state = _make_state(ai)
    ctx = _Ctx(state)
    awaiting = {"kind": "schedule_ai", "history": [], "turns": 0, "ts": time.time()}
    ctx.user_data["awaiting"] = awaiting
    update = _update()

    await schedule_ai.handle_ai_input(update, ctx, awaiting, "Setiap hari jam 12:40 info cpu dan ram")

    assert "awaiting" not in ctx.user_data
    plan = ctx.user_data.get("schedule_ai_plan")
    assert plan is not None
    assert plan["cron_expr"] == "40 12 * * *"
    assert plan["commands"] == ["cpu", "ram"]
    assert plan["chat_id"] == 1 and plan["user_id"] == 1
    assert plan["history"] and plan["history"][-1]["role"] == "assistant"

    edited = ctx.bot.edited[-1]
    text = edited["text"]
    assert "Usulan Jadwal" in text or "Usulan Jadwal dari AI" in text
    assert "Info CPU dan RAM siang" in text
    assert "/cpu" in text and "/ram" in text
    assert "40 12 * * *" in text
    # Ada tombol Simpan di keyboard.
    markup = edited.get("reply_markup")
    assert markup is not None
    callbacks = [btn.callback_data for row in markup.inline_keyboard for btn in row]
    assert "sch:ai:save" in callbacks
