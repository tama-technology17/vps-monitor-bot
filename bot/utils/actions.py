"""Penyimpanan aksi berbahaya yang menunggu konfirmasi tombol Ya / Batal."""

from __future__ import annotations

import secrets
import time
from dataclasses import dataclass

MAX_PENDING = 300
DEFAULT_TTL = 60.0


@dataclass(frozen=True)
class PendingAction:
    token: str
    user_id: int
    chat_id: int
    kind: str  # "service" | "container" | "schedule_delete"
    op: str  # "start" | "stop" | "restart" | "delete"
    target: str
    description: str
    back_cb: str | None
    expires_at: float


class PendingActions:
    """Token konfirmasi sekali pakai dengan masa berlaku; disimpan di memori."""

    def __init__(self, ttl: float = DEFAULT_TTL) -> None:
        self._ttl = ttl
        self._items: dict[str, PendingAction] = {}

    def create(
        self,
        *,
        user_id: int,
        chat_id: int,
        kind: str,
        op: str,
        target: str,
        description: str,
        back_cb: str | None = None,
        now: float | None = None,
    ) -> PendingAction:
        current = time.time() if now is None else now
        self._purge(current)
        if len(self._items) >= MAX_PENDING:
            oldest = min(self._items.values(), key=lambda a: a.expires_at)
            self._items.pop(oldest.token, None)
        token = secrets.token_hex(4)
        while token in self._items:
            token = secrets.token_hex(4)
        action = PendingAction(
            token=token,
            user_id=user_id,
            chat_id=chat_id,
            kind=kind,
            op=op,
            target=target,
            description=description,
            back_cb=back_cb,
            expires_at=current + self._ttl,
        )
        self._items[token] = action
        return action

    def get(self, token: str) -> PendingAction | None:
        return self._items.get(token)

    def _purge(self, now: float) -> None:
        expired = [t for t, a in self._items.items() if a.expires_at <= now]
        for token in expired:
            self._items.pop(token, None)

    def take(self, token: str, user_id: int, now: float | None = None) -> tuple[PendingAction | None, str]:
        """Ambil aksi untuk dieksekusi. Kode error: '', 'invalid', 'forbidden', 'expired'."""
        current = time.time() if now is None else now
        self._purge(current)
        action = self._items.get(token)
        if action is None:
            return None, "invalid"
        if action.user_id != user_id:
            return None, "forbidden"
        self._items.pop(token, None)
        return action, ""

    def cancel(self, token: str, user_id: int, now: float | None = None) -> tuple[PendingAction | None, str]:
        """Batalkan aksi milik user. Aksi kedaluwarsa tetap dihapus."""
        current = time.time() if now is None else now
        action = self._items.get(token)
        if action is None:
            self._purge(current)
            return None, "invalid"
        if action.user_id != user_id:
            return None, "forbidden"
        self._items.pop(token, None)
        if action.expires_at <= current:
            return None, "expired"
        return action, ""

    def purge(self) -> None:
        self._purge(time.time())

    def __len__(self) -> int:
        self.purge()
        return len(self._items)
