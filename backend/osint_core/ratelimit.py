"""Distributed sliding-window rate limiting.

Production deployments (``NEXUS_USE_CELERY=true``) share counters across all
backend replicas through Redis so a burst cannot bypass the limit by rotating
processes. Development keeps a dependency-free in-memory fallback, and the
Redis limiter transparently degrades to the in-memory implementation whenever
Redis is unreachable so the API never fails closed on a cache outage.
"""
from __future__ import annotations

import os
import threading
import time
from collections import defaultdict, deque

import structlog

logger = structlog.get_logger(__name__)

DEFAULT_LIMIT_PER_MINUTE = 120
DEFAULT_WINDOW_SECONDS = 60


def limit_per_minute() -> int:
    """Configured requests-per-minute budget (clamped to sane bounds)."""
    try:
        raw = int(os.getenv("NEXUS_RATE_LIMIT_PER_MINUTE", str(DEFAULT_LIMIT_PER_MINUTE)))
    except (TypeError, ValueError):
        return DEFAULT_LIMIT_PER_MINUTE
    return max(1, min(raw, 100_000))


class InMemoryRateLimiter:
    """Sliding-window limiter backed by a process-local deque map."""

    name = "in-memory"

    def __init__(self, limit: int | None = None, window_seconds: int = DEFAULT_WINDOW_SECONDS):
        self.limit = limit if limit is not None else limit_per_minute()
        self.window_seconds = window_seconds
        self._hits: dict[str, deque[float]] = defaultdict(deque)
        self._lock = threading.Lock()

    def hit(self, key: str) -> bool:
        """Record a hit for ``key``; return False when the budget is spent."""
        now = time.monotonic()
        with self._lock:
            bucket = self._hits[key]
            cutoff = now - self.window_seconds
            while bucket and bucket[0] <= cutoff:
                bucket.popleft()
            if len(bucket) >= self.limit:
                return False
            bucket.append(now)
            return True

    def remaining(self, key: str) -> int:
        now = time.monotonic()
        with self._lock:
            bucket = self._hits[key]
            cutoff = now - self.window_seconds
            while bucket and bucket[0] <= cutoff:
                bucket.popleft()
            return max(0, self.limit - len(bucket))

    def reset(self) -> None:
        with self._lock:
            self._hits.clear()


class RedisRateLimiter:
    """Sliding-window limiter using a Redis sorted set per key.

    The window is enforced atomically inside a pipeline (Lua-free so it works
    with any Redis deployment): expired entries are pruned, the caller's hit is
    added, and the cardinality decides whether the request is allowed.
    """

    name = "redis"

    def __init__(self, redis_url: str, limit: int | None = None,
                 window_seconds: int = DEFAULT_WINDOW_SECONDS, client=None):
        self.redis_url = redis_url
        self.limit = limit if limit is not None else limit_per_minute()
        self.window_seconds = window_seconds
        self._client = client
        self._lock = threading.Lock()
        self._fallback: InMemoryRateLimiter | None = None
        self._degraded = False

    def _get_client(self):
        with self._lock:
            if self._client is None:
                import redis  # imported lazily so dev installs without redis-py still work
                self._client = redis.Redis.from_url(
                    self.redis_url, socket_connect_timeout=1.0, socket_timeout=1.0,
                    decode_responses=True,
                )
            return self._client

    def _in_memory(self) -> InMemoryRateLimiter:
        with self._lock:
            if self._fallback is None:
                self._fallback = InMemoryRateLimiter(self.limit, self.window_seconds)
            return self._fallback

    def hit(self, key: str) -> bool:
        now_ms = int(time.time() * 1000)
        cutoff = now_ms - self.window_seconds * 1000
        try:
            client = self._get_client()
            pipe = client.pipeline(transaction=True)
            zset = f"nexus:ratelimit:{key}"
            pipe.zremrangebyscore(zset, 0, cutoff)
            pipe.zadd(zset, {f"{now_ms}:{os.urandom(4).hex()}": now_ms})
            pipe.zcard(zset)
            pipe.pexpire(zset, self.window_seconds * 1000)
            results = pipe.execute()
            count = int(results[2])
            return count <= self.limit
        except Exception as exc:  # noqa: BLE001 - any Redis failure must degrade, not 500
            if not self._degraded:
                self._degraded = True
                logger.warning("ratelimit.degraded_to_memory", error=str(exc))
            return self._in_memory().hit(key)

    def remaining(self, key: str) -> int:
        try:
            client = self._get_client()
            count = int(client.zcard(f"nexus:ratelimit:{key}"))
            return max(0, self.limit - count)
        except Exception:  # noqa: BLE001
            return self._in_memory().remaining(key)

    def reset(self) -> None:
        self._in_memory().reset()


def get_rate_limiter():
    """Build the configured limiter once per process.

    Redis is used whenever Celery/Redis is enabled for the deployment
    (``NEXUS_USE_CELERY=true``); otherwise the in-memory fallback keeps
    single-process development zero-dependency.
    """
    use_redis = os.getenv("NEXUS_USE_CELERY", "false").strip().lower() == "true"
    if use_redis:
        redis_url = os.getenv("REDIS_URL", "redis://localhost:6379/0")
        return RedisRateLimiter(redis_url)
    return InMemoryRateLimiter()


_rate_limiter = None
_rate_lock = threading.Lock()


def shared_limiter():
    """Process-wide limiter singleton (created lazily so env can be set in tests)."""
    global _rate_limiter
    with _rate_lock:
        if _rate_limiter is None:
            _rate_limiter = get_rate_limiter()
        return _rate_limiter


def reset_shared_limiter() -> None:
    """Drop the singleton so tests can re-evaluate environment configuration."""
    global _rate_limiter
    with _rate_lock:
        _rate_limiter = None
