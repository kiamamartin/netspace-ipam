"""Sliding-window rate limiting shared across workers (M5-AC-007).

With ``NETSPACE_REDIS_URL`` set, attempts are counted in Redis, so the limit
holds across uvicorn workers, replicas and restarts. Without it (local dev,
tests) an in-process limiter keeps the original single-worker behaviour.

If Redis becomes unreachable the limiter degrades to the in-process window and
logs a warning: requests keep being limited per worker rather than failing open
or locking every user out.
"""

from __future__ import annotations

import logging
import time
from collections import defaultdict, deque
from threading import Lock

logger = logging.getLogger("netspace.rate_limit")

# KEYS[1] = window key; ARGV = window_ms, max_attempts, member suffix.
# Uses the Redis clock, so all workers agree on the window regardless of
# their own clocks. An attempt is recorded only when it is allowed.
_SLIDING_WINDOW = """
local t = redis.call('TIME')
local now = tonumber(t[1]) * 1000 + math.floor(tonumber(t[2]) / 1000)
local window = tonumber(ARGV[1])
redis.call('ZREMRANGEBYSCORE', KEYS[1], 0, now - window)
if redis.call('ZCARD', KEYS[1]) >= tonumber(ARGV[2]) then
  return 0
end
redis.call('ZADD', KEYS[1], now, now .. '-' .. ARGV[3])
redis.call('PEXPIRE', KEYS[1], window)
return 1
"""


class InMemoryRateLimiter:
    def __init__(self, max_attempts: int, window_seconds: float) -> None:
        self.max_attempts = max_attempts
        self.window_seconds = window_seconds
        self._attempts: dict[str, deque[float]] = defaultdict(deque)
        self._lock = Lock()

    def hit(self, key: str) -> bool:
        now = time.monotonic()
        with self._lock:
            attempts = self._attempts[key]
            while attempts and now - attempts[0] > self.window_seconds:
                attempts.popleft()
            if len(attempts) >= self.max_attempts:
                return False
            attempts.append(now)
            return True

    def reset(self) -> None:
        with self._lock:
            self._attempts.clear()


class RedisRateLimiter:
    def __init__(self, url: str, namespace: str, max_attempts: int, window_seconds: float) -> None:
        import redis

        self.namespace = namespace
        self.max_attempts = max_attempts
        self.window_ms = int(window_seconds * 1000)
        self._client = redis.Redis.from_url(url, socket_timeout=0.5, socket_connect_timeout=0.5)
        self._script = self._client.register_script(_SLIDING_WINDOW)
        self._fallback = InMemoryRateLimiter(max_attempts, window_seconds)
        self._degraded = False
        self._seq = 0
        self._seq_lock = Lock()

    def _key(self, key: str) -> str:
        return f"netspace:ratelimit:{self.namespace}:{key}"

    def hit(self, key: str) -> bool:
        import redis

        with self._seq_lock:
            self._seq += 1
            member = f"{id(self)}-{self._seq}"
        try:
            allowed = bool(self._script(keys=[self._key(key)], args=[self.window_ms, self.max_attempts, member]))
        except redis.RedisError as exc:
            if not self._degraded:
                logger.warning("rate limiter: Redis unavailable (%s); using per-process limits", type(exc).__name__)
                self._degraded = True
            return self._fallback.hit(key)
        if self._degraded:
            logger.info("rate limiter: Redis reachable again; shared limits restored")
            self._degraded = False
        return allowed

    def reset(self) -> None:
        """Drop all counters in this namespace (tests and operator recovery)."""
        self._fallback.reset()
        keys = list(self._client.scan_iter(match=self._key("*")))
        if keys:
            self._client.delete(*keys)


def build_rate_limiter(
    redis_url: str, namespace: str, max_attempts: int, window_seconds: float
) -> InMemoryRateLimiter | RedisRateLimiter:
    if redis_url.strip():
        return RedisRateLimiter(redis_url.strip(), namespace, max_attempts, window_seconds)
    return InMemoryRateLimiter(max_attempts, window_seconds)
