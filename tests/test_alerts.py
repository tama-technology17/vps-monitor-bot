"""Test state machine alert: threshold + hysteresis, cooldown, pulih, service, container, uptime."""

from __future__ import annotations

import time
from types import SimpleNamespace

import pytest

from bot.ai.client import AIClient
from bot.config import parse_settings
from bot.database import Database
from bot.monitors.disk import DiskInfo, PartitionInfo
from bot.monitors.docker import ContainerInfo
from bot.monitors.services import ServiceStatus
from bot.monitors.uptime import UptimeResult
from bot.scheduler import alerts
from bot.state import AppState
from bot.utils.actions import PendingActions
from bot.utils.auth import RateLimiter


class FakeBot:
    def __init__(self) -> None:
        self.sent: list[tuple[int, str]] = []

    async def send_message(self, chat_id, text, **kwargs):
        self.sent.append((int(chat_id), str(text)))
        return SimpleNamespace(chat_id=chat_id, message_id=len(self.sent))

    def texts(self) -> list[str]:
        return [text for _, text in self.sent]


def low_disk() -> DiskInfo:
    return DiskInfo(
        partitions=[PartitionInfo("/dev/vda1", "/", "ext4", 1000, 400, 600, 40.0)],
        io_supported=False,
    )


async def make_state(tmp_path, **env) -> AppState:
    settings = parse_settings(
        {"BOT_TOKEN": "t", "ADMIN_IDS": "42", **env}
    )
    db = Database(tmp_path / "bot.sqlite3")
    await db.connect(settings.default_settings())
    state = AppState(
        settings=settings,
        db=db,
        limiter=RateLimiter({}),
        pending=PendingActions(),
        ai=AIClient([]),
        bot=FakeBot(),  # type: ignore[arg-type]
    )
    return state


@pytest.fixture
def patched(monkeypatch):
    """Default condition sehat; tiap test menimpa yang perlu."""

    async def healthy_cpu():
        return 10.0, 50.0

    async def healthy_mem():
        return 40.0, 0.0, 1

    async def healthy_disk():
        return low_disk()

    async def no_services(names):
        return []

    async def no_containers(names, host=None):
        return []

    monkeypatch.setattr(alerts.cpu_mon, "quick_sample", healthy_cpu)
    monkeypatch.setattr(alerts.memory_mon, "quick_sample", healthy_mem)
    monkeypatch.setattr(alerts.disk_mon, "collect_disk", healthy_disk)
    monkeypatch.setattr(alerts.svc_mon, "list_services", no_services)
    monkeypatch.setattr(alerts.docker_mon, "list_containers", no_containers)
    return monkeypatch


@pytest.mark.asyncio
async def test_cpu_alert_cooldown_reminder_and_recovery(tmp_path, patched):
    state = await make_state(tmp_path)
    db = state.db
    bot: FakeBot = state.bot  # type: ignore[assignment]
    try:
        # 1) CPU tinggi → alert baru
        patched.setattr(alerts.cpu_mon, "quick_sample", lambda: _coro((95.0, 60.0)))
        await alerts.evaluate_alerts(state)
        st = await db.get_alert_state("cpu")
        assert st is not None and st.active is True
        assert len(bot.sent) == 1 and bot.sent[0][0] == 42
        assert "Peringatan: Penggunaan CPU tinggi" in bot.texts()[0]
        assert "95.0%" in bot.texts()[0]
        first_sent = st.last_sent

        # 2) Masih tinggi dalam jendela cooldown → tidak ada pesan baru
        patched.setattr(alerts.cpu_mon, "quick_sample", lambda: _coro((96.0, 60.0)))
        await alerts.evaluate_alerts(state)
        assert len(bot.sent) == 1
        assert (await db.get_alert_state("cpu")).last_sent == first_sent

        # 3) Lewat cooldown → pengingat "Masih berlangsung"
        await db.set_alert_state("cpu", active=True, since=first_sent, last_sent=time.time() - 31 * 60, detail="x")
        await alerts.evaluate_alerts(state)
        assert len(bot.sent) == 2
        assert "Masih berlangsung: Penggunaan CPU tinggi" in bot.texts()[1]

        # 4) Turun tapi belum melewati hysteresis (80%) → belum pulih
        patched.setattr(alerts.cpu_mon, "quick_sample", lambda: _coro((82.0, 60.0)))
        await alerts.evaluate_alerts(state)
        assert len(bot.sent) == 2
        assert (await db.get_alert_state("cpu")).active is True

        # 5) Turun di bawah ambang - hysteresis → notifikasi pulih
        patched.setattr(alerts.cpu_mon, "quick_sample", lambda: _coro((70.0, 60.0)))
        await alerts.evaluate_alerts(state)
        assert len(bot.sent) == 3
        assert "Pulih: Penggunaan CPU kembali normal" in bot.texts()[2]
        assert await db.get_alert_state("cpu") is None
    finally:
        await db.close()


@pytest.mark.asyncio
async def test_ram_disk_temp_alerts(tmp_path, patched):
    state = await make_state(tmp_path)
    db = state.db
    bot: FakeBot = state.bot  # type: ignore[assignment]
    try:
        patched.setattr(alerts.memory_mon, "quick_sample", lambda: _coro((90.0, 10.0, 1)))
        hot_disk = DiskInfo(partitions=[PartitionInfo("/dev/vda1", "/", "ext4", 1000, 950, 50, 95.0)])
        patched.setattr(alerts.disk_mon, "collect_disk", lambda: _coro(hot_disk))
        patched.setattr(alerts.cpu_mon, "quick_sample", lambda: _coro((20.0, 88.0)))
        await alerts.evaluate_alerts(state)
        text = bot.texts()[0]
        assert "Penggunaan RAM tinggi" in text
        # Karena dijalankan berurutan, alert RAM dikirim lebih dulu lalu disk & suhu.
        all_text = "\n".join(bot.texts())
        assert "Penggunaan RAM tinggi" in all_text
        assert "Pemakaian disk tinggi" in all_text
        assert "Suhu CPU tinggi" in all_text
        assert (await db.get_alert_state("ram")).active
        assert (await db.get_alert_state("disk")).active
        assert (await db.get_alert_state("temp")).active

        # Matikan alert → tidak ada evaluasi/notifikasi baru
        await db.set_setting("alerts_enabled", "0")
        before = len(bot.sent)
        await alerts.evaluate_alerts(state)
        assert len(bot.sent) == before
    finally:
        await db.close()


@pytest.mark.asyncio
async def test_service_and_container_alert_and_recovery(tmp_path, patched):
    state = await make_state(
        tmp_path, MONITORED_SERVICES="nginx,ssh", MONITORED_CONTAINERS="web"
    )
    db = state.db
    bot: FakeBot = state.bot  # type: ignore[assignment]
    try:
        services = [
            {"name": "nginx", "active": "active", "sub": "running", "load_state": "loaded"},
            {"name": "ssh", "active": "failed", "sub": "failed", "load_state": "loaded"},
        ]

        async def fake_services(names):
            return [
                ServiceStatus(
                    name=s["name"], active=s["active"], sub=s["sub"], load_state=s["load_state"],
                    unit_file_state="enabled",
                )
                for s in services
            ]

        async def fake_containers(names, host=None):
            return [ContainerInfo(name="web", state="exited", status="exited")]

        patched.setattr(alerts.svc_mon, "list_services", fake_services)
        patched.setattr(alerts.docker_mon, "list_containers", fake_containers)
        await alerts.evaluate_alerts(state)
        all_text = "\n".join(bot.texts())
        assert "Service ssh tidak aktif" in all_text
        assert "Container web tidak berjalan" in all_text
        assert await db.get_alert_state("service:ssh") is not None
        assert await db.get_alert_state("service:nginx") is None
        assert await db.get_alert_state("container:web") is not None

        # Semua pulih
        services[1] = {"name": "ssh", "active": "active", "sub": "running", "load_state": "loaded"}

        async def fake_containers_ok(names, host=None):
            return [ContainerInfo(name="web", state="running", status="running")]

        patched.setattr(alerts.docker_mon, "list_containers", fake_containers_ok)
        before = len(bot.sent)
        await alerts.evaluate_alerts(state)
        new_text = "\n".join(bot.texts()[before:])
        assert "Service ssh kembali aktif" in new_text
        assert "Container web kembali berjalan" in new_text
        assert await db.get_alert_state("service:ssh") is None
        assert await db.get_alert_state("container:web") is None
    finally:
        await db.close()


@pytest.mark.asyncio
async def test_uptime_down_and_recover_alert(tmp_path, patched):
    state = await make_state(tmp_path, UPTIME_TARGETS="https://site.test")
    db = state.db
    bot: FakeBot = state.bot  # type: ignore[assignment]
    try:
        results = [UptimeResult(url="https://site.test", ok=False, error="timeout", response_ms=None)]

        async def fake_check(targets, timeout=10.0):
            return list(results)

        patched.setattr(alerts.uptime_mon, "check_targets", fake_check)
        await alerts.check_uptime_and_alert(state)
        assert await db.get_alert_state("uptime:https://site.test") is not None
        assert "Website tidak dapat diakses: https://site.test" in "\n".join(bot.texts())
        history = await db.get_uptime_summary(0.0)
        assert history[0]["total"] == 1 and history[0]["ok_count"] == 0

        results[:] = [UptimeResult(url="https://site.test", ok=True, status_code=200, response_ms=120.0, ssl_days=30)]
        before = len(bot.sent)
        await alerts.check_uptime_and_alert(state)
        new_text = "\n".join(bot.texts()[before:])
        assert "Website kembali normal: https://site.test" in new_text
        assert await db.get_alert_state("uptime:https://site.test") is None
        history = await db.get_uptime_summary(0.0)
        assert history[0]["total"] == 2 and history[0]["ok_count"] == 1
    finally:
        await db.close()


def _coro(value):
    async def inner():
        return value

    return inner()
