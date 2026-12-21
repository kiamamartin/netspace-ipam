"""Login rate limiter: in-process window, shared Redis window, degraded mode.

The Redis cases run when ``NETSPACE_TEST_REDIS_URL`` points at a disposable
Redis (its ``netspace:ratelimit:test-*`` keys are cleared); otherwise skipped.
"""

from __future__ import annotations

import os
import time
import uuid

import pytest

from app.core.rate_limit import InMemoryRateLimiter, RedisRateLimiter, build_rate_limiter

REDIS_URL = os.environ.get("NETSPACE_TEST_REDIS_URL", "").strip()
needs_redis = pytest.mark.skipif(not REDIS_URL, reason="NETSPACE_TEST_REDIS_URL not set")


def test_in_memory_limits_per_key_and_recovers_after_window() -> None:
    limiter = InMemoryRateLimiter(max_attempts=3, window_seconds=0.3)
    assert [limiter.hit("a") for _ in range(4)] == [True, True, True, False]
    assert limiter.hit("b") is True  # keys are independent
    time.sleep(0.35)
    assert limiter.hit("a") is True


def test_empty_url_selects_in_memory_limiter() -> None:
    assert isinstance(build_rate_limiter("", "login", 5, 60), InMemoryRateLimiter)
    assert isinstance(build_rate_limiter("redis://127.0.0.1:1/0", "login", 5, 60), RedisRateLimiter)


def test_unreachable_redis_degrades_to_per_process_limits() -> None:
    limiter = RedisRateLimiter("redis://127.0.0.1:1/0", "test-down", max_attempts=2, window_seconds=60)
    # never raises, and still limits
    assert [limiter.hit("ip") for _ in range(3)] == [True, True, False]


@needs_redis
def test_redis_limit_is_shared_between_workers() -> None:
    namespace = f"test-{uuid.uuid4().hex[:8]}"
    worker_a = RedisRateLimiter(REDIS_URL, namespace, max_attempts=5, window_seconds=60)
    worker_b = RedisRateLimiter(REDIS_URL, namespace, max_attempts=5, window_seconds=60)
    try:
        results = [(worker_a if i % 2 else worker_b).hit("10.0.0.1") for i in range(7)]
        assert results == [True] * 5 + [False] * 2
        assert worker_a.hit("10.0.0.2") is True  # other clients unaffected
    finally:
        worker_a.reset()
    assert worker_b.hit("10.0.0.1") is True  # reset clears the shared window


@needs_redis
def test_redis_window_expires() -> None:
    limiter = RedisRateLimiter(REDIS_URL, f"test-{uuid.uuid4().hex[:8]}", max_attempts=2, window_seconds=0.3)
    try:
        assert [limiter.hit("ip") for _ in range(3)] == [True, True, False]
        time.sleep(0.4)
        assert limiter.hit("ip") is True
    finally:
        limiter.reset()
