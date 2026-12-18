"""Perencana jadwal via AI: prompt konteks + parser/validator JSON ketat (server-side)."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from bot.ai.prompts import SCHEDULE_PLANNER_PROMPT
from bot.scheduler.jobs import validate_cron
from bot.scheduler.reports import COMMAND_KEYS, COMMAND_LABELS, parse_commands

MAX_NAME_LEN = 40
MAX_MESSAGE_LEN = 1000
MAX_DESC_LEN = 120
MAX_ONCE_DAYS = 366

_WEEKDAYS_ID = ("Senin", "Selasa", "Rabu", "Kamis", "Jumat", "Sabtu", "Minggu")
_TAG_RE = re.compile(r"<[^>]+>")


class PlanValidationError(ValueError):
    """Balasan AI bukan JSON valid atau rencananya melanggar aturan."""


@dataclass(frozen=True)
class SchedulePlan:
    status: str  # "need_info" | "ready" | "unsupported"
    message: str = ""
    name: str = ""
    cron_expr: str = ""
    commands: tuple[str, ...] = ()
    schedule_desc: str = ""
    once_at: str = ""

    def as_payload(self) -> dict:
        payload = {
            "status": self.status,
            "message": self.message,
            "name": self.name,
            "cron_expr": self.cron_expr,
            "once_at": self.once_at,
            "commands": list(self.commands),
            "schedule_desc": self.schedule_desc,
        }
        return payload


def build_planner_prompt(now: datetime, tz: ZoneInfo) -> str:
    """Susun system_extra untuk AI perencana jadwal dengan konteks waktu & perintah preset."""
    weekday = _WEEKDAYS_ID[now.weekday()]
    tz_name = getattr(tz, "key", None) or now.tzname() or "UTC"
    now_text = f"{weekday}, {now.strftime('%d-%m-%Y %H:%M')} ({tz_name})"
    command_lines = [f"- {COMMAND_LABELS.get(key, key)}" for key in COMMAND_KEYS]
    now_iso = now.isoformat(timespec="seconds")
    return SCHEDULE_PLANNER_PROMPT.substitute(
        now_text=now_text,
        now_iso=now_iso,
        tz_name=tz_name,
        commands="\n".join(command_lines),
    )


def _extract_json(raw: str) -> dict:
    text = (raw or "").strip()
    if not text:
        raise PlanValidationError("Balasan AI kosong")
    fence = re.search(r"```(?:json)?\s*(.*?)```", text, re.DOTALL | re.IGNORECASE)
    candidate = fence.group(1).strip() if fence else None
    if not candidate:
        start = text.find("{")
        end = text.rfind("}")
        if start == -1 or end == -1 or end <= start:
            raise PlanValidationError("Balasan AI bukan JSON valid")
        candidate = text[start : end + 1]
    try:
        data = json.loads(candidate)
    except (ValueError, TypeError) as exc:
        raise PlanValidationError("Balasan AI bukan JSON valid") from exc
    if not isinstance(data, dict):
        raise PlanValidationError("Balasan AI bukan objek JSON")
    return data


def _clean_message(data: dict) -> str:
    raw = data.get("message", data.get("question", ""))
    message = " ".join(str(raw or "").split())
    if not message:
        raise PlanValidationError("AI tidak memberikan pesan")
    return message[:MAX_MESSAGE_LEN]


def _parse_once_at(raw_value: object, now: datetime, tz: ZoneInfo) -> datetime:
    text = str(raw_value or "").strip()
    if not text:
        raise PlanValidationError("Waktu sekali jalan (once_at) kosong")
    try:
        dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError as exc:
        raise PlanValidationError("Format waktu once_at tidak valid") from exc
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=tz)
    else:
        dt = dt.astimezone(tz)
    if dt <= now:
        raise PlanValidationError("Waktu sekali jalan sudah lewat; pilih waktu di masa depan")
    if dt > now + timedelta(days=MAX_ONCE_DAYS):
        raise PlanValidationError("Waktu sekali jalan terlalu jauh (maksimal 1 tahun)")
    return dt.replace(microsecond=0)


def parse_plan(raw: str, tz: ZoneInfo, now: datetime | None = None) -> SchedulePlan:
    """Parse & validasi balasan JSON AI menjadi SchedulePlan. Melempar PlanValidationError bila tidak valid."""
    data = _extract_json(raw)
    status = str(data.get("status") or "").strip().lower()
    if status == "need_info":
        return SchedulePlan(status="need_info", message=_clean_message(data))
    if status == "unsupported":
        return SchedulePlan(status="unsupported", message=_clean_message(data))
    if status != "ready":
        raise PlanValidationError("Status balasan AI tidak dikenal")

    name = " ".join(str(data.get("name") or "").split())
    if not name:
        raise PlanValidationError("Nama jadwal dari AI kosong")
    if len(name) > MAX_NAME_LEN:
        raise PlanValidationError(f"Nama jadwal dari AI lebih dari {MAX_NAME_LEN} karakter")

    raw_once = data.get("once_at")
    cron_text = str(data.get("cron_expr", data.get("cron", "")) or "").strip()
    once_iso = ""
    cron_expr = ""
    if raw_once not in (None, ""):
        base_now = now or datetime.now(tz)
        dt = _parse_once_at(raw_once, base_now, tz)
        once_iso = dt.isoformat(timespec="seconds")
    else:
        cron_expr = " ".join(cron_text.split())
        ok, detail = validate_cron(cron_expr, tz)
        if not ok:
            raise PlanValidationError(_TAG_RE.sub("", detail))

    raw_commands = data.get("commands", data.get("command"))
    commands = parse_commands(raw_commands)
    if not commands:
        raise PlanValidationError("Perintah dari AI tidak valid atau di luar preset")

    desc = " ".join(str(data.get("schedule_desc") or "").split())[:MAX_DESC_LEN]
    return SchedulePlan(
        status="ready",
        name=name,
        cron_expr=cron_expr,
        commands=tuple(commands),
        schedule_desc=desc,
        once_at=once_iso,
    )
