"""Phase 1.2 — distributed sliding-window rate limiting."""
from __future__ import annotations

import pytest

from osint_core.ratelimit import (
    InMemoryRateLimiter,
    RedisRateLimiter,
    get_rate_limiter,
    limit_per_minute,
    reset_shared_limiter,
    shared_limiter,
)


def test_in_memory_limiter_enforces_window():
    limiter = InMemoryRateLimiter(limit=3, window_seconds=60)
    key = "10.0.0.1"
    assert all(limiter.hit(key) for _ in range(3))
    assert limiter.hit(key) is False
    assert limiter.remaining(key) == 0
    assert limiter.hit("other-key") is True  # independent buckets
    limiter.reset()
    assert limiter.hit(key) is True


def test_in_memory_limiter_window_expiry(monkeypatch):
    limiter = InMemoryRateLimiter(limit=2, window_seconds=10)
    clock = {"now": 1000.0}
    monkeypatch.setattr("osint_core.ratelimit.time.monotonic", lambda: clock["now"])
    assert limiter.hit("k") and limiter.hit("k")
    assert limiter.hit("k") is False
    clock["now"] += 11  # window elapsed
    assert limiter.hit("k") is True


class _FakePipeline:
    def __init__(self, store):
        self.store = store
        self.ops = []

    def zremrangebyscore(self, key, min_score, max_score):
        self.ops.append(("zremrangebyscore", key, min_score, max_score))

    def zadd(self, key, mapping):
        self.ops.append(("zadd", key, mapping))

    def zcard(self, key):
        self.ops.append(("zcard", key))

    def pexpire(self, key, ttl):
        self.ops.append(("pexpire", key, ttl))

    def execute(self):
        results = []
        for op in self.ops:
            name = op[0]
            if name == "zremrangebyscore":
                _, key, _, cutoff = op
                entries = self.store.setdefault(key, {})
                for k in [k for k, v in entries.items() if v <= cutoff]:
                    del entries[k]
                results.append(len(entries))
            elif name == "zadd":
                _, key, mapping = op
                self.store.setdefault(key, {}).update(mapping)
                results.append(len(mapping))
            elif name == "zcard":
                results.append(len(self.store.get(op[1], {})))
            elif name == "pexpire":
                results.append(True)
        self.ops = []
        return results


class _FakeRedis:
    def __init__(self):
        self.store: dict[str, dict] = {}

    def pipeline(self, transaction=True):
        return _FakePipeline(self.store)

    def zcard(self, key):
        return len(self.store.get(key, {}))


class _BrokenRedis:
    def pipeline(self, transaction=True):
        raise ConnectionError("redis unavailable")


def test_redis_limiter_sliding_window():
    limiter = RedisRateLimiter("redis://unused", limit=2, window_seconds=60, client=_FakeRedis())
    assert limiter.hit("ip") is True
    assert limiter.hit("ip") is True
    assert limiter.hit("ip") is False
    assert limiter.remaining("ip") == 0
    assert limiter.hit("other") is True
    limiter.reset()


def test_redis_limiter_degrades_to_memory_on_failure():
    limiter = RedisRateLimiter("redis://unused", limit=1, window_seconds=60, client=_BrokenRedis())
    assert limiter.hit("ip") is True
    assert limiter.hit("ip") is False  # in-memory fallback verdict
    assert limiter.remaining("ip") == 0
    assert limiter.name == "redis"


def test_get_rate_limiter_selects_backend(monkeypatch):
    monkeypatch.setenv("NEXUS_USE_CELERY", "false")
    assert isinstance(get_rate_limiter(), InMemoryRateLimiter)
    monkeypatch.setenv("NEXUS_USE_CELERY", "true")
    limiter = get_rate_limiter()
    assert isinstance(limiter, RedisRateLimiter)
    assert limiter.redis_url


def test_shared_limiter_singleton(monkeypatch):
    monkeypatch.setenv("NEXUS_USE_CELERY", "false")
    reset_shared_limiter()
    first = shared_limiter()
    assert shared_limiter() is first
    reset_shared_limiter()
    assert shared_limiter() is not first
    reset_shared_limiter()


def test_limit_per_minute_clamps_and_survives_bad_env(monkeypatch):
    monkeypatch.setenv("NEXUS_RATE_LIMIT_PER_MINUTE", "5")
    assert limit_per_minute() == 5
    monkeypatch.setenv("NEXUS_RATE_LIMIT_PER_MINUTE", "999999999")
    assert limit_per_minute() == 100_000
    monkeypatch.setenv("NEXUS_RATE_LIMIT_PER_MINUTE", "not-a-number")
    assert limit_per_minute() == 120
    monkeypatch.setenv("NEXUS_RATE_LIMIT_PER_MINUTE", "0")
    assert limit_per_minute() == 1


def test_http_middleware_returns_429_when_budget_spent():
    """End-to-end: the HTTP middleware answers 429 after the budget is spent."""
    import os
    import uuid

    from fastapi.testclient import TestClient

    from osint_core.auth import create_user, issue_session

    user = create_user("rl_" + uuid.uuid4().hex[:8], "Ratelimit-password-123", "viewer")
    headers = {"Authorization": f"Bearer {issue_session(user)}"}

    import main

    # Tighten the budget for this test only, then restore it.
    previous_env = os.environ.get("NEXUS_RATE_LIMIT_PER_MINUTE")
    os.environ["NEXUS_RATE_LIMIT_PER_MINUTE"] = "2"
    reset_shared_limiter()
    try:
        with TestClient(main.app, raise_server_exceptions=False) as client:
            assert client.get("/api/v1/cases/", headers=headers).status_code == 200
            assert client.get("/api/v1/cases/", headers=headers).status_code == 200
            resp = client.get("/api/v1/cases/", headers=headers)
            assert resp.status_code == 429
            assert resp.json()["detail"] == "rate limit exceeded"
    finally:
        if previous_env is None:
            os.environ.pop("NEXUS_RATE_LIMIT_PER_MINUTE", None)
        else:
            os.environ["NEXUS_RATE_LIMIT_PER_MINUTE"] = previous_env
        reset_shared_limiter()
