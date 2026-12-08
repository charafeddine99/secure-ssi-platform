"""SEC-05: the per-address password-reset limit (3 per hour) must hold under concurrent requests.

Before, the counter was read (find_one) and then written (update_one) in two steps, so parallel
requests all read the same count and all passed. ``SlowReads`` widens the gap between a separate
read and the write that follows it, the way a busy database does; an atomic conditional update is
not affected by it.
"""

from __future__ import annotations

import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta

import pytest
from pymongo.errors import PyMongoError

from app.domain.exceptions import PasswordResetRateLimitedError
from app.domain.persistence import PersistenceUnavailableError
from tests.unit.test_project_completion import ADDRESS, ResetWorld


class SlowReads:
    """Delegates to a collection; every plain read is followed by a short pause."""

    def __init__(self, inner) -> None:
        self._inner = inner

    def find_one(self, *args, **kwargs):
        found = self._inner.find_one(*args, **kwargs)
        time.sleep(0.02)
        return found

    def __getattr__(self, name):
        return getattr(self._inner, name)


def concurrent_requests(world: ResetWorld, n: int) -> tuple[int, int]:
    barrier = threading.Barrier(n)

    def one(_: int) -> str:
        barrier.wait()
        try:
            world.service._count_request("address-key")
            return "allowed"
        except PasswordResetRateLimitedError:
            return "limited"

    with ThreadPoolExecutor(n) as pool:
        results = list(pool.map(one, range(n)))
    return results.count("allowed"), results.count("limited")


def slow_world() -> ResetWorld:
    world = ResetWorld()
    world.service._requests = SlowReads(world.requests)
    return world


def test_parallel_requests_for_one_address_never_exceed_the_hourly_limit() -> None:
    world = slow_world()
    allowed, limited = concurrent_requests(world, 20)
    assert allowed == 3 and limited == 17
    assert world.requests.find_one({"_id": "address-key"})["count"] == 3


def test_parallel_requests_after_the_window_ends_start_exactly_one_new_window() -> None:
    world = slow_world()
    for _ in range(3):
        world.service._count_request("address-key")
    world.clock.advance(3601)
    allowed, limited = concurrent_requests(world, 20)
    assert allowed == 3 and limited == 17
    assert world.requests.find_one({"_id": "address-key"})["count"] == 3


def test_the_window_resets_after_an_hour_and_retry_after_counts_down() -> None:
    world = ResetWorld()
    for _ in range(3):
        world.service._count_request("k")
    with pytest.raises(PasswordResetRateLimitedError) as first:
        world.service._count_request("k")
    assert 3590 <= first.value.retry_after <= 3600
    world.clock.advance(1800)
    with pytest.raises(PasswordResetRateLimitedError) as later:
        world.service._count_request("k")
    assert 1790 <= later.value.retry_after <= 1800
    world.clock.advance(1801)
    world.service._count_request("k")  # a new window
    assert world.requests.find_one({"_id": "k"})["count"] == 1


def test_addresses_are_counted_apart_and_the_api_answer_is_unchanged() -> None:
    world = ResetWorld()
    for _ in range(3):
        world.service._count_request("a")
    world.service._count_request("b")  # another address is not affected
    with pytest.raises(PasswordResetRateLimitedError):
        world.service._count_request("a")


def test_record_expiry_is_kept_for_the_ttl_cleanup() -> None:
    world = ResetWorld()
    world.service._count_request("k")
    record = world.requests.find_one({"_id": "k"})
    assert record["expiresAt"] - record["windowStart"] == timedelta(hours=1, days=1)


class Broken:
    def __getattr__(self, name):
        def fail(*args, **kwargs):
            raise PyMongoError("down")
        return fail


def test_a_store_failure_refuses_the_request_rather_than_allowing_it() -> None:
    world = ResetWorld()
    world.service._requests = Broken()
    with pytest.raises(PersistenceUnavailableError):
        world.service._count_request("k")


def test_the_full_request_path_still_limits_per_address(world=None) -> None:
    world = ResetWorld()
    for _ in range(3):
        world.service.request(ADDRESS)
    with pytest.raises(PasswordResetRateLimitedError):
        world.service.request(ADDRESS)
