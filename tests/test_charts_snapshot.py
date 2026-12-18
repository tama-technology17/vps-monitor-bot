"""Test grafik PNG, snapshot konteks AI, dan eksekusi tool read-only."""

from __future__ import annotations

import time
from zoneinfo import ZoneInfo

import pytest

from bot.ai.client import AIClient
from bot.ai.tools import ToolExecutor, build_snapshot_context, build_tool_schemas
from bot.config import parse_settings
from bot.database import Database
from bot.state import AppState
from bot.utils.actions import PendingActions
from bot.utils.auth import RateLimiter
from bot.utils.charts import render_history_chart

TZ = ZoneInfo("Asia/Jakarta")
PNG_MAGIC = b"\x89PNG\r\n\x1a\n"


def _rows(n=30):
    now = time.time()
    return [
        {"ts": now - (n - i) * 60, "cpu": 20.0 + i, "ram": 40.0 + (i % 5)}
        for i in range(n)
    ]


def test_render_history_chart_png():
    for kind in ("cpu", "mem"):
        png = render_history_chart(_rows(), kind, f"Tren {kind}", TZ, 0.5)
        assert png.startswith(PNG_MAGIC)
        assert len(png) > 1000
    # data kosong tetap menghasilkan gambar valid
    empty = render_history_chart([], "cpu", "Kosong", TZ)
    assert empty.startswith(PNG_MAGIC)
    # banyak titik di-downsample tanpa error
    many = render_history_chart(_rows(1500), "cpu", "Banyak", TZ)
    assert many.startswith(PNG_MAGIC)


def test_build_tool_schemas_counts_and_names():
    s0 = parse_settings({"BOT_TOKEN": "t", "ADMIN_IDS": "1"})
    names0 = [t["function"]["name"] for t in build_tool_schemas(s0)]
    assert len(names0) == 9
    assert len(set(names0)) == 9
    assert "get_service_logs" not in names0
    assert "get_docker_containers" not in names0
    assert "get_container_logs" not in names0

    s1 = parse_settings(
        {
            "BOT_TOKEN": "t",
            "ADMIN_IDS": "1",
            "MONITORED_SERVICES": "nginx",
            "MONITORED_CONTAINERS": "web",
            "AI_LOG_MAX_LINES": "50",
        }
    )
    tools = build_tool_schemas(s1)
    names1 = [t["function"]["name"] for t in tools]
    assert len(names1) == 12
    assert {"get_service_logs", "get_docker_containers", "get_container_logs"} <= set(names1)
    for tool in tools:
        fn = tool["function"]
        assert tool["type"] == "function"
        assert fn["description"]
        assert fn["parameters"]["type"] == "object"
    service_logs = next(t for t in tools if t["function"]["name"] == "get_service_logs")
    assert service_logs["function"]["parameters"]["properties"]["name"]["enum"] == ["nginx"]
    assert service_logs["function"]["parameters"]["properties"]["lines"]["maximum"] == 50


@pytest.mark.asyncio
async def test_snapshot_and_tool_executor(tmp_path):
    settings = parse_settings(
        {
            "BOT_TOKEN": "t",
            "ADMIN_IDS": "1",
            "MONITORED_SERVICES": "ssh",
            "UPTIME_TARGETS": "https://example.invalid",
        }
    )
    db = Database(tmp_path / "bot.sqlite3")
    await db.connect(settings.default_settings())
    try:
        state = AppState(
            settings=settings,
            db=db,
            limiter=RateLimiter({}),
            pending=PendingActions(),
            ai=AIClient([]),
        )
        ctx_text = await build_snapshot_context(state)
        assert "Host:" in ctx_text
        assert "CPU:" in ctx_text
        assert "RAM:" in ctx_text
        assert "Disk:" in ctx_text
        assert "Service:" in ctx_text
        assert "Uptime: belum ada hasil" in ctx_text
        assert "Waktu:" in ctx_text

        executor = ToolExecutor(state)
        assert "Tool tidak dikenal" in await executor.execute("tidak_ada", {})
        assert "Tool tidak dikenal" in await executor.execute("_tool_get_vps_status", {})
        status_text = await executor.execute("get_vps_status", {})
        assert "Host:" in status_text and "Uptime:" in status_text
        metric_text = await executor.execute("get_metric_history", {"hours": 1, "metric": "cpu"})
        assert "Belum ada riwayat" in metric_text
        await db.insert_metric(
            ts=time.time() - 60, cpu=50.0, ram=60.0, swap=0.0, disk=70.0, load1=1.0, temp=65.0, net_up=0.0, net_down=0.0
        )
        metric_text2 = await executor.execute("get_metric_history", {"hours": 1, "metric": "cpu"})
        assert "Riwayat 1 jam terakhir" in metric_text2
        assert "puncak 50.0%" in metric_text2
        assert "Suhu maksimum: 65.0°C" in metric_text2
        bad_service = await executor.execute("get_service_logs", {"name": "tidak-dipantau"})
        assert "tidak ada di daftar pantauan" in bad_service
        security_text = await executor.execute("get_security_info", {})
        assert "Login terakhir" in security_text
        uptime_text = await executor.execute("get_uptime_status", {})
        assert "example.invalid" in uptime_text
    finally:
        await db.close()
