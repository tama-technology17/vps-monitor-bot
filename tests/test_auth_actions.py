"""Test RateLimiter dan PendingActions (konfirmasi aksi)."""

from __future__ import annotations

import time

from bot.utils.actions import PendingActions
from bot.utils.auth import RateLimiter


def test_rate_limiter_window():
    limiter = RateLimiter({"action": (2, 10.0), "ai": (1, 60.0)})
    assert limiter.allow(1, "action", now=100.0) == (True, 0.0)
    assert limiter.allow(1, "action", now=101.0) == (True, 0.0)
    allowed, retry = limiter.allow(1, "action", now=102.0)
    assert allowed is False
    assert retry == 8.0
    # user lain tidak terpengaruh
    assert limiter.allow(2, "action", now=102.0)[0] is True
    # bucket lain tidak terpengaruh
    assert limiter.allow(1, "ai", now=102.0)[0] is True
    # setelah jendela lewat, boleh lagi
    assert limiter.allow(1, "action", now=110.5)[0] is True


def test_rate_limiter_reset_and_prune():
    limiter = RateLimiter({"action": (1, 5.0)})
    for user in range(1, 20):
        assert limiter.allow(user, "action", now=100.0)[0] is True
    limiter.reset(1)
    assert limiter.allow(1, "action", now=101.0)[0] is True
    limiter.reset()
    assert limiter.allow(2, "action", now=101.0)[0] is True


def test_rate_limiter_unknown_bucket_uses_default():
    limiter = RateLimiter({})
    assert limiter.allow(1, "unknown", now=0.0)[0] is True


def test_pending_actions_happy_path():
    pending = PendingActions(ttl=60)
    base = time.time()
    action = pending.create(
        user_id=10, chat_id=20, kind="service", op="restart", target="nginx",
        description="restart nginx", back_cb="svc:d:0", now=base,
    )
    assert action.expires_at == base + 60.0
    assert len(pending) == 1
    # user lain tidak boleh mengambil
    taken, err = pending.take(action.token, user_id=99, now=base + 1.0)
    assert taken is None and err == "forbidden"
    # pemilik berhasil, token sekali pakai
    taken, err = pending.take(action.token, user_id=10, now=base + 2.0)
    assert err == "" and taken is not None and taken.target == "nginx"
    taken2, err2 = pending.take(action.token, user_id=10, now=base + 3.0)
    assert taken2 is None and err2 == "invalid"


def test_pending_actions_cancel_and_expiry():
    pending = PendingActions(ttl=60)
    base = time.time()
    a1 = pending.create(user_id=1, chat_id=2, kind="container", op="stop", target="web", description="x", now=base)
    cancelled, err = pending.cancel(a1.token, user_id=1, now=base + 10.0)
    assert err == "" and cancelled is not None
    assert pending.take(a1.token, user_id=1, now=base + 11.0)[1] == "invalid"

    a2 = pending.create(user_id=1, chat_id=2, kind="container", op="stop", target="web", description="x", now=base)
    expired, err = pending.cancel(a2.token, user_id=1, now=base + 100.0)
    assert expired is None and err == "expired"

    a3 = pending.create(user_id=1, chat_id=2, kind="container", op="stop", target="web", description="x", now=base)
    taken, err = pending.take(a3.token, user_id=1, now=base + 400.0)
    assert taken is None and err == "invalid"

    a4 = pending.create(user_id=5, chat_id=2, kind="schedule_delete", op="delete", target="3", description="x", now=base)
    assert pending.cancel(a4.token, user_id=6, now=base + 1.0) == (None, "forbidden")
    assert pending.take(a4.token, user_id=5, now=base + 1.0)[1] == ""
