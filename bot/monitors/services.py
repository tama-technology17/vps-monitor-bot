"""Monitor & kontrol service systemd (hanya unit yang ada di whitelist .env)."""

from __future__ import annotations

import asyncio
import re
import subprocess
from dataclasses import dataclass
from typing import Sequence

from bot.utils.cmd import CommandError, run_command
from bot.utils.formatting import redact

_UNIT_RE = re.compile(r"^[A-Za-z0-9_.@\-]+$")
ALLOWED_OPS = ("start", "stop", "restart")
_SHOW_PROPS = (
    "Id,LoadState,ActiveState,SubState,UnitFileState,MainPID,MemoryCurrent,"
    "ExecMainStartTimestamp,Description"
)


class ServiceError(RuntimeError):
    """systemd / journalctl tidak tersedia atau gagal."""


@dataclass(frozen=True)
class ServiceStatus:
    name: str
    active: str = "unknown"
    sub: str = ""
    load_state: str = ""
    unit_file_state: str = ""
    main_pid: int | None = None
    memory: int | None = None
    since: str | None = None
    description: str = ""

    @property
    def is_active(self) -> bool:
        return self.active == "active"

    @property
    def found(self) -> bool:
        return self.load_state != "not-found"


def _validate_name(name: str) -> None:
    if not name or not _UNIT_RE.match(name) or name.startswith("-"):
        raise ServiceError(f"Nama service tidak valid: {name!r}")


def _show_sync(name: str) -> ServiceStatus:
    _validate_name(name)
    try:
        proc = subprocess.run(
            ["systemctl", "show", name, f"--property={_SHOW_PROPS}", "--no-pager"],
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
    except (FileNotFoundError, PermissionError) as exc:
        raise ServiceError(f"systemctl tidak tersedia: {exc}") from exc
    except subprocess.TimeoutExpired as exc:
        raise ServiceError(f"systemctl show {name} timeout") from exc
    stdout = proc.stdout or ""
    stderr = proc.stderr or ""
    if proc.returncode != 0 and not stdout.strip():
        raise ServiceError(redact(stderr.strip() or f"systemctl show gagal (kode {proc.returncode})"))
    props: dict[str, str] = {}
    for line in stdout.splitlines():
        if "=" in line:
            key, value = line.split("=", 1)
            props[key.strip()] = value.strip()

    def _int_or_none(raw: str | None) -> int | None:
        if raw is None:
            return None
        raw = raw.strip()
        if not raw or not raw.isdigit():
            return None
        value = int(raw)
        if value <= 0 or value >= 2**63:
            return None
        return value

    return ServiceStatus(
        name=props.get("Id") or name,
        active=props.get("ActiveState") or "unknown",
        sub=props.get("SubState") or "",
        load_state=props.get("LoadState") or "",
        unit_file_state=props.get("UnitFileState") or "",
        main_pid=_int_or_none(props.get("MainPID")),
        memory=_int_or_none(props.get("MemoryCurrent")),
        since=props.get("ExecMainStartTimestamp") or None,
        description=props.get("Description") or "",
    )


async def get_service_status(name: str) -> ServiceStatus:
    return await asyncio.to_thread(_show_sync, name)


async def list_services(names: Sequence[str]) -> list[ServiceStatus]:
    if not names:
        return []
    results = await asyncio.gather(*(get_service_status(name) for name in names), return_exceptions=True)
    statuses: list[ServiceStatus] = []
    for name, result in zip(names, results):
        if isinstance(result, ServiceStatus):
            statuses.append(result)
        else:
            statuses.append(ServiceStatus(name=name, active="unknown", sub=str(result)[:120], load_state="error"))
    return statuses


async def get_service_logs(name: str, lines: int = 30) -> str:
    _validate_name(name)
    safe_lines = max(1, min(int(lines), 300))
    try:
        result = await run_command(
            ["journalctl", "-u", name, "-n", str(safe_lines), "--no-pager", "-o", "short-iso"],
            timeout=15,
        )
    except CommandError as exc:
        raise ServiceError(str(exc)) from exc
    output = (result.stdout or "").strip()
    if not output and result.stderr.strip():
        raise ServiceError(redact(result.stderr.strip())[:300])
    if result.returncode != 0 and not output:
        raise ServiceError(f"journalctl gagal (kode {result.returncode})")
    return redact(output)


async def control_service(name: str, op: str) -> tuple[bool, str]:
    _validate_name(name)
    if op not in ALLOWED_OPS:
        raise ServiceError(f"Operasi tidak diizinkan: {op}")
    try:
        result = await run_command(["systemctl", op, name], timeout=45)
    except CommandError as exc:
        return False, str(exc)
    combined = "\n".join(part for part in (result.stdout.strip(), result.stderr.strip()) if part)
    return result.returncode == 0, redact(combined)[:500]
