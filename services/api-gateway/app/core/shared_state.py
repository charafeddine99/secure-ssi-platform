"""Rate-limit and spray-guard state shared by every gateway replica (COND-A).

Before, each replica counted requests in its own memory, so N replicas allowed N times the limit
and a restart forgot every count. With ``GATEWAY_RATE_LIMIT_STORE=redis`` the counts live in the
platform's Redis:

- one Lua script per decision, so checking and counting are a single atomic step even when the
  replicas receive requests at the same moment; the script reads Redis's own clock (``TIME``), so
  clock skew between replicas does not move the window;
- every key has a TTL no longer than its window (or 24 h for known-good sign-ins), so nothing piles up;
- keys are namespaced (``GATEWAY_SHARED_STATE_PREFIX``) and client addresses and usernames are
  stored only as hashes;
- short socket timeouts; after a failure the store is not asked again for a few seconds.

What happens while Redis cannot be reached is decided by the caller (see RateLimiterMiddleware):
the strict tier (sign-in, second factor, token, credential, nonce, reset) is refused with 503 and a
short Retry-After; ordinary requests keep a per-replica limit. Neither is unlimited, and neither
locks anyone out beyond a few seconds after Redis is back.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import logging
import os
import secrets
import time
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import urlsplit

from app.core.environment_policy import is_production_like

logger = logging.getLogger(__name__)

STORE_RETRY_SECONDS = 2.0
UNAVAILABLE_RETRY_AFTER = 5


class SharedStateUnavailable(Exception):
    """Redis could not answer; the caller applies its failure policy."""


@dataclass(frozen=True)
class SharedStateSettings:
    store: str = "memory"
    redis_url: str = field(default="", repr=False)
    prefix: str = "ssi:gateway"
    timeout_seconds: float = 0.3

    @property
    def shared(self) -> bool:
        return self.store == "redis"


def load_shared_state_settings(environ: Mapping[str, str] | None = None) -> SharedStateSettings:
    values = os.environ if environ is None else environ
    store = values.get("GATEWAY_RATE_LIMIT_STORE", "memory").strip().casefold() or "memory"
    if store not in {"memory", "redis"}:
        raise RuntimeError("GATEWAY_RATE_LIMIT_STORE must be memory or redis.")
    url = values.get("GATEWAY_REDIS_URL", "").strip()
    prefix = values.get("GATEWAY_SHARED_STATE_PREFIX", "ssi:gateway").strip() or "ssi:gateway"
    if store == "redis" and not url.startswith(("redis://", "rediss://")):
        raise RuntimeError("GATEWAY_RATE_LIMIT_STORE=redis needs GATEWAY_REDIS_URL (redis:// or rediss://).")
    if store == "redis" and is_production_like(values.get("GATEWAY_ENVIRONMENT", "development")):
        # A production-like gateway never talks to an unauthenticated Redis: anyone who can reach it
        # could then reset or inflate every rate-limit and spray-guard count.
        try:
            password = urlsplit(url).password
        except ValueError:
            password = None
        if not password:
            raise RuntimeError(
                "GATEWAY_REDIS_URL must carry the Redis password in a production-like GATEWAY_ENVIRONMENT."
            )
    return SharedStateSettings(store=store, redis_url=url, prefix=prefix)


def hashed(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()[:32]


_WINDOW_SCRIPT = """
local limit = tonumber(ARGV[1])
local window_ms = tonumber(ARGV[2])
local t = redis.call('TIME')
local now = tonumber(t[1]) * 1000 + math.floor(tonumber(t[2]) / 1000)
redis.call('ZREMRANGEBYSCORE', KEYS[1], '-inf', now - window_ms)
local count = redis.call('ZCARD', KEYS[1])
local first = now
local oldest = redis.call('ZRANGE', KEYS[1], 0, 0, 'WITHSCORES')
if oldest[2] then first = tonumber(oldest[2]) end
if count >= limit then
  return {0, count, first, now}
end
redis.call('ZADD', KEYS[1], now, ARGV[3])
redis.call('PEXPIRE', KEYS[1], window_ms)
return {1, count + 1, first, now}
"""

# Spray guard: KEYS = failures zset, known-good zset, pause hash. Times in ms from Redis TIME.
_SPRAY_RECORD_SCRIPT = """
local account, status = ARGV[1], tonumber(ARGV[2])
local window_ms, threshold = tonumber(ARGV[3]), tonumber(ARGV[4])
local base_ms, max_ms, known_ms, cap = tonumber(ARGV[5]), tonumber(ARGV[6]), tonumber(ARGV[7]), tonumber(ARGV[8])
local t = redis.call('TIME')
local now = tonumber(t[1]) * 1000 + math.floor(tonumber(t[2]) / 1000)
if status == 200 then
  redis.call('ZREM', KEYS[1], account)
  redis.call('ZADD', KEYS[2], now, account)
  redis.call('ZREMRANGEBYSCORE', KEYS[2], '-inf', now - known_ms)
  redis.call('ZREMRANGEBYRANK', KEYS[2], 0, -(cap + 1))
  redis.call('PEXPIRE', KEYS[2], known_ms)
  return 0
end
if status ~= 401 then return 0 end
redis.call('ZADD', KEYS[1], now, account)
redis.call('ZREMRANGEBYSCORE', KEYS[1], '-inf', now - window_ms)
redis.call('ZREMRANGEBYRANK', KEYS[1], 0, -(cap + 1))
redis.call('PEXPIRE', KEYS[1], window_ms)
local paused_until = tonumber(redis.call('HGET', KEYS[3], 'until') or '0')
if redis.call('ZCARD', KEYS[1]) >= threshold and paused_until <= now then
  local level = tonumber(redis.call('HGET', KEYS[3], 'level') or '0')
  local last_end = tonumber(redis.call('HGET', KEYS[3], 'last_end') or '0')
  if now - last_end > window_ms then level = 0 end
  local cooldown = math.min(base_ms * (2 ^ math.min(level, 16)), max_ms)
  redis.call('HSET', KEYS[3], 'until', now + cooldown, 'last_end', now + cooldown, 'level', level + 1)
  redis.call('PEXPIRE', KEYS[3], cooldown + window_ms)
  redis.call('DEL', KEYS[1])
  return cooldown
end
return 0
"""

_SPRAY_WAIT_SCRIPT = """
local t = redis.call('TIME')
local now = tonumber(t[1]) * 1000 + math.floor(tonumber(t[2]) / 1000)
local paused_until = tonumber(redis.call('HGET', KEYS[1], 'until') or '0')
if paused_until <= now then return -1 end
if ARGV[1] ~= '' then
  local seen = redis.call('ZSCORE', KEYS[2], ARGV[1])
  if seen and now - tonumber(seen) < tonumber(ARGV[2]) then return -1 end
end
return paused_until - now
"""


@dataclass(frozen=True)
class WindowDecision:
    allowed: bool
    count: int
    reset_epoch: int
    retry_after: int


class SharedState:
    """Thin async Redis client for the gateway's shared counters."""

    def __init__(self, settings: SharedStateSettings, *, client: Any | None = None) -> None:
        self.settings = settings
        self._client = client
        self._down_until = 0.0
        self._failures = 0
        self._last_alert = 0.0

    def _redis(self) -> Any:
        if self._client is None:
            import redis.asyncio as redis_asyncio

            self._client = redis_asyncio.from_url(
                self.settings.redis_url,
                socket_timeout=self.settings.timeout_seconds,
                socket_connect_timeout=self.settings.timeout_seconds,
                health_check_interval=30,
                decode_responses=True,
            )
        return self._client

    def key(self, *parts: str) -> str:
        return ":".join((self.settings.prefix, *parts))

    @property
    def failures(self) -> int:
        return self._failures

    async def _eval(self, script: str, keys: list[str], args: list[Any]) -> Any:
        now = time.monotonic()
        if now < self._down_until:
            raise SharedStateUnavailable("shared state store recently unreachable")
        try:
            return await self._redis().eval(script, len(keys), *keys, *args)
        except Exception as error:  # any client or connection error: never silently allow
            self._failures += 1
            self._down_until = now + STORE_RETRY_SECONDS
            if now - self._last_alert >= 60:
                self._last_alert = now
                # The URL holds the password: only the error type is logged.
                logger.critical(
                    "Gateway shared state store unavailable (%s, %d errors so far); failure policy applies",
                    type(error).__name__, self._failures,
                )
            raise SharedStateUnavailable(type(error).__name__) from error

    async def window(self, key: str, *, limit: int, window_seconds: int) -> WindowDecision:
        member = f"{time.time_ns()}-{secrets.token_hex(4)}"
        allowed, count, first, now = await self._eval(
            _WINDOW_SCRIPT, [key], [limit, window_seconds * 1000, member])
        reset_epoch = int((int(first) + window_seconds * 1000) / 1000)
        retry_after = max(1, int((int(first) + window_seconds * 1000 - int(now) + 999) / 1000))
        return WindowDecision(bool(int(allowed)), int(count), reset_epoch, retry_after)

    async def spray_record(self, source: str, account: str, status_code: int, *, window_seconds: int,
                           threshold: int, cooldown_seconds: int, max_cooldown_seconds: int,
                           known_good_seconds: int, cap: int) -> int:
        src = hashed(source)
        cooldown_ms = await self._eval(
            _SPRAY_RECORD_SCRIPT,
            [self.key("spray", "f", src), self.key("spray", "k", src), self.key("spray", "p", src)],
            [account, status_code, window_seconds * 1000, threshold, cooldown_seconds * 1000,
             max_cooldown_seconds * 1000, known_good_seconds * 1000, cap],
        )
        return int(int(cooldown_ms) / 1000)

    async def spray_wait(self, source: str, account: str | None, *, known_good_seconds: int) -> int | None:
        src = hashed(source)
        remaining_ms = int(await self._eval(
            _SPRAY_WAIT_SCRIPT,
            [self.key("spray", "p", src), self.key("spray", "k", src)],
            [account or "", known_good_seconds * 1000],
        ))
        return None if remaining_ms < 0 else max(1, -(-remaining_ms // 1000))


def load_spray_key(environ: Mapping[str, str] | None = None) -> bytes | None:
    """The HMAC key for usernames, shared by replicas (GATEWAY_LOGIN_SPRAY_KEY_BASE64, >= 32 bytes)."""
    values = os.environ if environ is None else environ
    encoded = values.get("GATEWAY_LOGIN_SPRAY_KEY_BASE64", "").strip()
    if not encoded:
        return None
    try:
        key = base64.b64decode(encoded, validate=True)
    except (binascii.Error, ValueError) as error:
        raise RuntimeError("GATEWAY_LOGIN_SPRAY_KEY_BASE64 is not valid base64.") from error
    if len(key) < 32:
        raise RuntimeError("GATEWAY_LOGIN_SPRAY_KEY_BASE64 must decode to at least 32 bytes.")
    return key


SHARED_STATE: SharedState | None = None


def shared_state() -> SharedState | None:
    """The process-wide shared store, or None in memory mode."""
    global SHARED_STATE
    if SHARED_STATE is None:
        settings = load_shared_state_settings()
        if settings.shared:
            SHARED_STATE = SharedState(settings)
    return SHARED_STATE
