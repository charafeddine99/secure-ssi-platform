"""COND-A: rate-limit and spray-guard state shared by gateway replicas.

Two middleware / guard objects with their own Redis clients stand for two gateway replicas. The
Redis tests need a real server (GATEWAY_TEST_REDIS_URL, a throwaway instance) because the counting
is a Lua script; they are skipped without one. The failure-policy tests need no Redis.
"""

from __future__ import annotations

import asyncio
import os
import time

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from httpx import ASGITransport, AsyncClient

from app.core.middleware import RateLimiterMiddleware
from app.core.shared_state import (
    SharedState,
    SharedStateSettings,
    SharedStateUnavailable,
    load_shared_state_settings,
    load_spray_key,
)
from app.core.spray_guard import LoginSprayGuard, SprayGuardSettings

REDIS_URL = os.environ.get("GATEWAY_TEST_REDIS_URL", "")
needs_redis = pytest.mark.skipif(not REDIS_URL, reason="GATEWAY_TEST_REDIS_URL not set")


def upstream() -> FastAPI:
    app = FastAPI()

    @app.post("/api/v1/identity/auth/token")
    async def sign_in():
        return {"ok": True}

    @app.get("/api/v1/identity/auth/me")
    async def me():
        return {"ok": True}

    return app


def replica(prefix: str, *, sensitive: int = 5, standard: int = 8, window: int = 60, shared=None) -> RateLimiterMiddleware:
    store = shared if shared is not None else SharedState(SharedStateSettings(store="redis", redis_url=REDIS_URL, prefix=prefix))
    return RateLimiterMiddleware(upstream(), max_requests=standard, sensitive_requests=sensitive,
                                 window_seconds=window, shared=store)


async def call(app, path: str = "/api/v1/identity/auth/token", ip: str = "198.51.100.7") -> int:
    async with AsyncClient(transport=ASGITransport(app=app, client=(ip, 5000)), base_url="http://gw") as client:
        response = await (client.post(path, json={}) if path.endswith("token") else client.get(path))
        return response.status_code


def fresh_prefix() -> str:
    return f"test:{time.time_ns()}"


# ------------------------------------------------------------------ shared counting (real Redis)
@needs_redis
def test_two_replicas_share_one_limit() -> None:
    prefix = fresh_prefix()
    a, b = replica(prefix), replica(prefix)

    async def run() -> list[int]:
        return [await call(a if i % 2 else b) for i in range(8)]

    codes = asyncio.run(run())
    assert codes[:5] == [200] * 5 and codes[5:] == [429] * 3


@needs_redis
def test_parallel_requests_on_two_replicas_cannot_exceed_the_limit() -> None:
    prefix = fresh_prefix()
    a, b = replica(prefix, sensitive=10), replica(prefix, sensitive=10)

    async def run() -> list[int]:
        return await asyncio.gather(*(call(a if i % 2 else b) for i in range(60)))

    codes = asyncio.run(run())
    assert codes.count(200) == 10 and codes.count(429) == 50


@needs_redis
def test_a_restarted_replica_keeps_the_count_of_the_others() -> None:
    prefix = fresh_prefix()
    a = replica(prefix)

    async def run() -> tuple[list[int], int]:
        first = [await call(a) for _ in range(5)]
        restarted = replica(prefix)  # new process: new client, empty memory
        return first, await call(restarted)

    first, after_restart = asyncio.run(run())
    assert first == [200] * 5 and after_restart == 429


@needs_redis
def test_addresses_and_tiers_are_counted_apart() -> None:
    prefix = fresh_prefix()
    a, b = replica(prefix, sensitive=2), replica(prefix, sensitive=2)

    async def run() -> list[int]:
        out = [await call(a, ip="203.0.113.1") for _ in range(3)]
        out.append(await call(b, ip="203.0.113.2"))  # another address: own budget
        out.append(await call(b, "/api/v1/identity/auth/me", ip="203.0.113.1"))  # standard tier: own budget
        return out

    assert asyncio.run(run()) == [200, 200, 429, 200, 200]


@needs_redis
def test_the_window_ends_and_keys_expire() -> None:
    prefix = fresh_prefix()
    store = SharedState(SharedStateSettings(store="redis", redis_url=REDIS_URL, prefix=prefix))
    a = replica(prefix, sensitive=1, window=2, shared=store)

    async def run() -> tuple[int, int, int, list[str], int]:
        first, second = await call(a), await call(a)
        keys = [key async for key in store._redis().scan_iter(f"{prefix}:*")]
        ttl = max([await store._redis().pttl(key) for key in keys] or [0])
        await asyncio.sleep(2.2)
        return first, second, await call(a), keys, ttl

    first, second, after_window, keys, ttl = asyncio.run(run())
    assert (first, second, after_window) == (200, 429, 200)
    assert 0 < ttl <= 2000  # nothing outlives its window
    assert all("198.51.100.7" not in key for key in keys)  # addresses are hashed


# ------------------------------------------------------------------ store outage (no Redis needed)
class Down:
    def __init__(self) -> None:
        self.calls = 0

    async def eval(self, *args, **kwargs):
        self.calls += 1
        raise ConnectionError("redis unreachable")


def down_store() -> tuple[SharedState, Down]:
    client = Down()
    return SharedState(SharedStateSettings(store="redis", redis_url="redis://x", prefix="t"), client=client), client


def test_strict_tier_is_refused_briefly_when_the_store_is_down() -> None:
    store, client = down_store()
    response = TestClient(replica("t", shared=store)).post("/api/v1/identity/auth/token", json={})
    assert response.status_code == 503
    assert response.json()["error"]["code"] == "RATE_LIMIT_STORE_UNAVAILABLE"
    assert response.headers["Retry-After"] == "5"
    assert "redis" not in response.text.casefold()


def test_ordinary_requests_keep_a_per_replica_limit_when_the_store_is_down() -> None:
    store, _ = down_store()
    client = TestClient(replica("t", standard=3, shared=store))
    codes = [client.get("/api/v1/identity/auth/me").status_code for _ in range(5)]
    assert codes == [200, 200, 200, 429, 429]  # limited, never unlimited


def test_after_a_failure_the_store_is_not_asked_again_for_a_moment() -> None:
    store, client = down_store()
    app = TestClient(replica("t", shared=store))
    for _ in range(5):
        app.post("/api/v1/identity/auth/token", json={})
    assert client.calls == 1


def test_settings_refuse_a_redis_store_without_a_url_and_unknown_stores() -> None:
    assert not load_shared_state_settings({}).shared
    with pytest.raises(RuntimeError):
        load_shared_state_settings({"GATEWAY_RATE_LIMIT_STORE": "redis"})
    with pytest.raises(RuntimeError):
        load_shared_state_settings({"GATEWAY_RATE_LIMIT_STORE": "memcached"})
    assert load_shared_state_settings({"GATEWAY_RATE_LIMIT_STORE": "redis", "GATEWAY_REDIS_URL": "redis://:p@redis:6379/0"}).shared
    assert "p@redis" not in repr(load_shared_state_settings(
        {"GATEWAY_RATE_LIMIT_STORE": "redis", "GATEWAY_REDIS_URL": "redis://:p@redis:6379/0"}))


# ------------------------------------------------------------------ spray guard
SPRAY = SprayGuardSettings(enabled=True, distinct_accounts=5, window_seconds=60, cooldown_seconds=30, max_cooldown_seconds=60)
KEY = b"k" * 32


def guard(store: SharedState) -> LoginSprayGuard:
    return LoginSprayGuard(SPRAY, key=KEY, shared=store)


def test_a_shared_guard_needs_the_common_key() -> None:
    store, _ = down_store()
    with pytest.raises(RuntimeError):
        LoginSprayGuard(SPRAY, shared=store)
    assert load_spray_key({}) is None
    with pytest.raises(RuntimeError):
        load_spray_key({"GATEWAY_LOGIN_SPRAY_KEY_BASE64": "c2hvcnQ="})  # 5 bytes


@needs_redis
def test_a_spray_spread_over_two_replicas_is_counted_once() -> None:
    prefix = fresh_prefix()
    store_a = SharedState(SharedStateSettings(store="redis", redis_url=REDIS_URL, prefix=prefix))
    store_b = SharedState(SharedStateSettings(store="redis", redis_url=REDIS_URL, prefix=prefix))
    a, b = guard(store_a), guard(store_b)
    source = "192.0.2.50"
    regular = a.account_ref(b'{"username": "regular@example.test"}')

    async def run():
        await b.observe(source, regular, 200)  # signed in from this address before
        for n in range(5):  # five different accounts fail, alternating replicas
            target = a if n % 2 else b
            await target.observe(source, target.account_ref(f'{{"username": "victim{n}@example.test"}}'.encode()), 401)
        stranger = a.account_ref(b'{"username": "new@example.test"}')
        return (await a.wait_seconds(source, stranger), await b.wait_seconds(source, stranger),
                await b.wait_seconds(source, regular), await a.wait_seconds("192.0.2.51", stranger))

    paused_a, paused_b, known_good, other_address = asyncio.run(run())
    assert paused_a and paused_b and paused_a <= 30 and paused_b <= 30  # both replicas see one temporary pause
    assert known_good is None  # someone who signed in here before is not locked out (shared NAT)
    assert other_address is None


def test_one_replica_alone_would_not_have_reached_the_threshold() -> None:
    """The same five failures counted per replica (memory mode) stay under the threshold on each."""
    a, b = LoginSprayGuard(SPRAY, key=KEY), LoginSprayGuard(SPRAY, key=KEY)
    for n in range(5):
        target = a if n % 2 else b
        target.record("192.0.2.60", target.account_ref(f'{{"username": "v{n}@example.test"}}'.encode()), 401)
    assert a.retry_after("192.0.2.60", None) is None and b.retry_after("192.0.2.60", None) is None


def test_the_spray_guard_raises_rather_than_allowing_when_the_store_is_down() -> None:
    store, _ = down_store()
    with pytest.raises(SharedStateUnavailable):
        asyncio.run(guard(store).wait_seconds("192.0.2.1", None))
