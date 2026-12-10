"""SEC-03: the per-account sign-in throttle must count every failure, also under parallel guesses.

Before, record_failure read the record and wrote it back with one more failure, two separate steps.
Parallel failed sign-ins for one account all read the same count, so a burst of guesses never
reached the threshold and no block started. ``SlowReads`` widens the gap between a plain read and
the write after it, the way a busy database does; atomic conditional writes are not affected.
"""

from __future__ import annotations

import threading
import time
from datetime import UTC, datetime, timedelta

from app.infrastructure.auth.login_throttle import LoginThrottle, LoginThrottleSettings
from app.infrastructure.persistence.memory_db import MemoryCollection

NOW = datetime(2026, 12, 8, 12, 0, tzinfo=UTC)


class Clock:
    def __init__(self) -> None:
        self.now = NOW

    def __call__(self) -> datetime:
        return self.now


class SlowReads:
    def __init__(self, inner: MemoryCollection) -> None:
        self.inner = inner

    def find_one(self, *args, **kwargs):
        found = self.inner.find_one(*args, **kwargs)
        time.sleep(0.02)
        return found

    def __getattr__(self, name):
        return getattr(self.inner, name)


def limiter(collection, clock: Clock) -> LoginThrottle:
    settings = LoginThrottleSettings(enabled=True, max_failures=5, window_seconds=900,
                                     base_delay_seconds=30, max_delay_seconds=900)
    return LoginThrottle(settings, collection=collection, clock=clock)


def burst(throttle: LoginThrottle, key: str, n: int) -> list[int | None]:
    barrier = threading.Barrier(n, timeout=5)
    delays: list[int | None] = []

    def run() -> None:
        barrier.wait()
        delays.append(throttle.record_failure(key))

    threads = [threading.Thread(target=run) for _ in range(n)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(10)
    return delays


def test_parallel_failures_are_all_counted_and_the_account_is_blocked() -> None:
    store, clock = MemoryCollection(), Clock()
    throttle = limiter(SlowReads(store), clock)
    delays = burst(throttle, "login:victim", 20)
    assert store.find_one({"_id": "login:victim"})["failures"] == 20
    assert sum(d is not None for d in delays) == 16  # failures 5..20 each start or lengthen a block
    assert throttle.retry_after("login:victim") == 900  # the longest block wins, capped


def test_parallel_failures_in_memory_mode_are_all_counted() -> None:
    throttle = limiter(None, Clock())
    burst(throttle, "login:victim", 20)
    assert throttle.retry_after("login:victim") == 900


def test_a_new_window_starts_once_after_the_old_one_ends() -> None:
    store, clock = MemoryCollection(), Clock()
    throttle = limiter(SlowReads(store), clock)
    for _ in range(3):
        throttle.record_failure("login:k")
    clock.now += timedelta(seconds=901)
    burst(throttle, "login:k", 4)
    record = store.find_one({"_id": "login:k"})
    assert record["failures"] == 4 and record["windowStart"] == clock.now
    assert throttle.retry_after("login:k") is None  # 4 < 5, no block


def test_a_block_is_never_shortened_by_a_slower_parallel_request() -> None:
    store, clock = MemoryCollection(), Clock()
    throttle = limiter(store, clock)
    for _ in range(7):
        throttle.record_failure("login:k")  # failures 5, 6, 7 -> 30 s, 60 s, 120 s
    store.update_one({"_id": "login:k"}, {"$set": {"failures": 4}})  # a late writer with an older count
    throttle.record_failure("login:k")  # failure "5" again: 30 s would be shorter
    assert throttle.retry_after("login:k") == 120


def test_success_resets_the_atomic_counter() -> None:
    store, clock = MemoryCollection(), Clock()
    throttle = limiter(store, clock)
    for _ in range(4):
        throttle.record_failure("login:k")
    throttle.record_success("login:k")
    assert throttle.record_failure("login:k") is None
    assert store.find_one({"_id": "login:k"})["failures"] == 1


def test_no_permanent_lockout_blocks_end() -> None:
    store, clock = MemoryCollection(), Clock()
    throttle = limiter(store, clock)
    burst(throttle, "login:k", 30)
    clock.now += timedelta(seconds=901)
    assert throttle.retry_after("login:k") is None


# --- production-like environments always throttle ------------------------------------------

import pytest  # noqa: E402

from app.infrastructure.auth.login_throttle import load_login_throttle_settings  # noqa: E402


@pytest.mark.parametrize("environment", ["production", "staging", "prd", ""])
def test_production_like_environments_throttle_by_default(environment: str) -> None:
    assert load_login_throttle_settings({"IDENTITY_ENVIRONMENT": environment}).enabled is True


@pytest.mark.parametrize("value", ["false", "0", "off", "no"])
def test_production_like_environments_refuse_to_start_with_the_throttle_off(value: str) -> None:
    with pytest.raises(ValueError, match="cannot be turned off"):
        load_login_throttle_settings({"IDENTITY_ENVIRONMENT": "production", "IDENTITY_LOGIN_THROTTLE_ENABLED": value})


def test_development_keeps_its_default_and_can_opt_in() -> None:
    assert load_login_throttle_settings({"IDENTITY_ENVIRONMENT": "development"}).enabled is False
    assert load_login_throttle_settings({}).enabled is False
    assert load_login_throttle_settings(
        {"IDENTITY_ENVIRONMENT": "development", "IDENTITY_LOGIN_THROTTLE_ENABLED": "true"}).enabled is True
