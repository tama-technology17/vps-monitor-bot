"""Monitor keamanan: login SSH terakhir, percobaan login gagal, user yang sedang login."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field

from bot.utils.cmd import CmdResult, CommandError, run_command
from bot.utils.formatting import redact, truncate

MAX_LINE = 220


@dataclass(frozen=True)
class SecurityInfo:
    last_logins: list[str] = field(default_factory=list)
    failed_logins: list[str] = field(default_factory=list)
    current_users: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    failed_source: str = ""


def _clean_lines(text: str, limit: int = 10) -> list[str]:
    lines: list[str] = []
    for raw in text.splitlines():
        line = raw.rstrip()
        if not line.strip():
            continue
        lines.append(truncate(redact(line), MAX_LINE))
        if len(lines) >= limit:
            break
    return lines


async def _safe_run(argv: list[str], timeout: float = 10.0) -> CmdResult | None:
    try:
        return await run_command(argv, timeout=timeout)
    except CommandError:
        return None


async def collect_security() -> SecurityInfo:
    last_res, lastb_res, who_res = await asyncio.gather(
        _safe_run(["last", "-n", "10", "-F", "-w"]),
        _safe_run(["lastb", "-n", "10", "-F", "-w"]),
        _safe_run(["who"]),
    )
    notes: list[str] = []

    last_logins: list[str] = []
    if last_res is None:
        notes.append("Perintah 'last' tidak tersedia.")
    else:
        last_logins = _clean_lines(last_res.stdout, 10)
        if not last_logins:
            notes.append("Belum ada riwayat login yang tercatat.")

    failed: list[str] = []
    failed_source = ""
    if lastb_res is not None and lastb_res.stdout.strip():
        failed = _clean_lines(lastb_res.stdout, 10)
        failed_source = "lastb"
    if not failed:
        journal = await _safe_run(
            ["journalctl", "-u", "ssh", "-u", "sshd", "--no-pager", "-n", "400", "-o", "short-iso"],
            timeout=15,
        )
        if journal is not None and journal.stdout:
            hits = [
                line
                for line in journal.stdout.splitlines()
                if any(
                    marker in line
                    for marker in ("Failed password", "Invalid user", "authentication failure", "Failed publickey")
                )
            ]
            failed = _clean_lines("\n".join(hits[-10:]), 10)
            if failed:
                failed_source = "journalctl"
        if not failed:
            notes.append("Tidak ada percobaan login gagal yang tercatat (atau log tidak dapat dibaca).")

    current: list[str] = []
    if who_res is None:
        notes.append("Perintah 'who' tidak tersedia.")
    else:
        current = _clean_lines(who_res.stdout, 10)

    return SecurityInfo(
        last_logins=last_logins,
        failed_logins=failed,
        current_users=current,
        notes=notes,
        failed_source=failed_source,
    )
