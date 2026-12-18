"""Wrapper subprocess tanpa shell (argv tetap), dengan timeout dan decoding aman."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from typing import Sequence


class CommandError(RuntimeError):
    """Perintah gagal dijalankan (tidak ditemukan / timeout)."""


@dataclass(frozen=True)
class CmdResult:
    returncode: int
    stdout: str
    stderr: str


async def run_command(argv: Sequence[str], timeout: float = 15.0) -> CmdResult:
    """Jalankan perintah tanpa shell. Melempar CommandError bila biner tidak ada atau timeout."""
    if not argv:
        raise CommandError("argv kosong")
    try:
        proc = await asyncio.create_subprocess_exec(
            *argv,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
    except (FileNotFoundError, PermissionError, NotADirectoryError) as exc:
        raise CommandError(f"Perintah tidak dapat dijalankan: {argv[0]} ({exc})") from exc
    try:
        out, err = await asyncio.wait_for(proc.communicate(), timeout=timeout)
    except asyncio.TimeoutError as exc:
        proc.kill()
        try:
            await proc.communicate()
        except Exception:  # pragma: no cover
            pass
        raise CommandError(f"Perintah {argv[0]} melebihi batas waktu {timeout:.0f} detik") from exc
    return CmdResult(
        returncode=proc.returncode if proc.returncode is not None else -1,
        stdout=out.decode("utf-8", "replace"),
        stderr=err.decode("utf-8", "replace"),
    )
