"""Per-account throttling of consecutive failed sign-ins (off by default in development, always on
in a production-like environment).

Why: the gateway limits sign-in requests per client IP, which does not slow a
distributed guessing or credential-stuffing run against one account. OWASP's
Authentication Cheat Sheet ("Login Throttling") asks for counting failures per
account, and NIST SP 800-63B-4 (3.2.2) for limiting consecutive failures.

How:
- the key is the same one-way digest of the normalised username that the
  sign-in audit events already use, so unknown usernames are throttled exactly
  like existing ones and the response reveals nothing about accounts;
- after ``max_failures`` consecutive failures inside ``window_seconds`` each
  further failure blocks the key for ``base_delay_seconds`` doubled per extra
  failure, capped at ``max_delay_seconds``; there is no permanent lockout, so an
  attacker can delay a victim for at most the cap, not lock them out;
- a successful sign-in clears the record;
- records expire by themselves (``expiresAt`` TTL index, created on first use
  only when the feature is enabled).

When the store (MongoDB) cannot be read or written, the failure is never silent:
it is counted and logged at CRITICAL level (at most once a minute), and the
deployment chooses what sign-in does meanwhile
(IDENTITY_LOGIN_THROTTLE_STORE_FAILURE_MODE):
- ``memory`` (default): keep counting in this process's memory, so throttling
  goes on per instance while the store is away; a block from that time is still
  honoured after the store is back;
- ``closed``: refuse sign-in with 503 and Retry-After until the store answers.
Neither mode locks anyone out permanently, and the gateway's per-IP limit
applies in both.

The store keeps no IP address, user agent or password material.
"""

from __future__ import annotations

import hashlib
import logging
import math
import os
import threading
import time
from collections import OrderedDict
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from pymongo import ASCENDING, IndexModel, ReturnDocument
from pymongo.errors import DuplicateKeyError, PyMongoError

from app.config.environment_policy import is_production_like
from app.domain.exceptions import LoginThrottleUnavailableError

_LOGGER = logging.getLogger(__name__)

LOGIN_THROTTLE_COLLECTION = "login_throttle"
STORE_FAILURE_MODES = ("memory", "closed")
_TTL_INDEX = IndexModel([("expiresAt", ASCENDING)], expireAfterSeconds=0, name="login_throttle_ttl")
_ttl_index_ensured = False
_CLOSED_RETRY_AFTER_SECONDS = 30
_FALLBACK_MAX_KEYS = 50_000
_ALERT_INTERVAL_SECONDS = 60.0

# Process-wide fallback used while the store is unavailable (``memory`` mode).
_fallback: OrderedDict[str, dict[str, Any]] = OrderedDict()
_fallback_lock = threading.Lock()
_store_failures = 0
_last_alert = 0.0


@dataclass(frozen=True)
class LoginThrottleSettings:
    enabled: bool = False
    max_failures: int = 10
    window_seconds: int = 900
    base_delay_seconds: int = 30
    max_delay_seconds: int = 900
    store_failure_mode: str = "memory"


def load_login_throttle_settings(environ: Mapping[str, str] | None = None) -> LoginThrottleSettings:
    values = os.environ if environ is None else environ

    def number(name: str, default: int, low: int, high: int) -> int:
        raw = values.get(name, "").strip()
        if not raw:
            return default
        value = int(raw)
        if not low <= value <= high:
            raise ValueError(f"{name} must be between {low} and {high}.")
        return value

    raw_enabled = values.get("IDENTITY_LOGIN_THROTTLE_ENABLED", "").strip().casefold()
    if is_production_like(values.get("IDENTITY_ENVIRONMENT", "development")):
        # SEC-03: a production-like deployment always throttles per account; an explicit
        # "false" stops the service from starting rather than being ignored silently.
        if raw_enabled not in ("", "true"):
            raise ValueError("IDENTITY_LOGIN_THROTTLE_ENABLED cannot be turned off in a production-like environment.")
        enabled = True
    else:
        enabled = raw_enabled == "true"  # development keeps its default (off)
    mode = values.get("IDENTITY_LOGIN_THROTTLE_STORE_FAILURE_MODE", "memory").strip().casefold() or "memory"
    if mode not in STORE_FAILURE_MODES:
        raise ValueError("IDENTITY_LOGIN_THROTTLE_STORE_FAILURE_MODE must be memory or closed.")
    base = number("IDENTITY_LOGIN_THROTTLE_BASE_DELAY_SECONDS", 30, 1, 3600)
    return LoginThrottleSettings(
        enabled=enabled,
        max_failures=number("IDENTITY_LOGIN_THROTTLE_MAX_FAILURES", 10, 3, 100),
        window_seconds=number("IDENTITY_LOGIN_THROTTLE_WINDOW_SECONDS", 900, 60, 86400),
        base_delay_seconds=base,
        max_delay_seconds=max(base, number("IDENTITY_LOGIN_THROTTLE_MAX_DELAY_SECONDS", 900, 1, 86400)),
        store_failure_mode=mode,
    )


def login_key(username: str) -> str:
    """The one-way key used for throttling and sign-in audit events (never the plain username)."""
    return "login:" + hashlib.sha256(username.strip().casefold().encode()).hexdigest()


def store_failure_count() -> int:
    """Store errors seen by this process since start (for health checks and tests)."""
    return _store_failures


def _aware(value: datetime) -> datetime:
    return value if value.tzinfo else value.replace(tzinfo=UTC)


class LoginThrottle:
    """Counts consecutive failures per key. ``collection`` None keeps state in memory."""

    def __init__(
        self,
        settings: LoginThrottleSettings,
        *,
        collection: Any | None = None,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self._settings = settings
        self._collection = collection
        self._clock = clock
        self._memory: dict[str, dict[str, Any]] = {}
        self._lock = threading.Lock()

    @property
    def enabled(self) -> bool:
        return self._settings.enabled

    def retry_after(self, key: str) -> int | None:
        """Seconds until the key may try again, or None when it is not blocked."""
        if not self.enabled:
            return None
        now = self._clock()
        remaining = 0.0
        for record in (self._read(key), _fallback_get(key) if self._collection is not None else None):
            if record and record.get("blockedUntil"):
                remaining = max(remaining, (_aware(record["blockedUntil"]) - now).total_seconds())
        return math.ceil(remaining) if remaining > 0 else None

    def record_failure(self, key: str) -> int | None:
        """Count one failure. Returns the new block length in seconds when this failure blocks the key.

        The count is atomic (SEC-03): parallel failed sign-ins for one account cannot all read the
        same count and each write it back plus one, which would let a burst of guesses through
        without ever reaching the threshold. In MongoDB every step is one conditional write; the
        in-process paths count under a lock.
        """
        if not self.enabled:
            return None
        now = self._clock()
        if self._collection is None:
            with self._lock:
                record, delay = self._advance(self._memory.get(key), now)
                self._memory[key] = record
            return delay
        try:
            stored = self._count_in_store(key, now)
        except PyMongoError as error:
            self._on_store_error(error)  # raises in ``closed`` mode
            with _fallback_lock:
                record, delay = self._advance(_fallback.get(key), now)
                _fallback[key] = record
                _fallback.move_to_end(key)
                while len(_fallback) > _FALLBACK_MAX_KEYS:
                    _fallback.popitem(last=False)
            return delay
        delay, blocked_until = self._block(int(stored.get("failures", 0)), now)
        if blocked_until is not None:
            try:
                # Only ever lengthen a block: a slower parallel request cannot shorten it.
                self._collection.update_one(
                    {"_id": key, "$or": [{"blockedUntil": None}, {"blockedUntil": {"$lt": blocked_until}}]},
                    {"$set": {"blockedUntil": blocked_until,
                              "expiresAt": blocked_until + timedelta(days=1)}},
                )
            except PyMongoError as error:
                self._on_store_error(error)
                _fallback_put(key, {**stored, "blockedUntil": blocked_until})
        return delay

    def _count_in_store(self, key: str, now: datetime) -> dict[str, Any]:
        """Add one failure atomically and return the record after it.

        (1) $inc inside the current window; (2) otherwise restart the window, but only over an
        expired or reset one; (3) or create the record (unique _id). A request that loses the race
        for (2) or (3) goes back to (1).
        """
        global _ttl_index_ensured
        if not _ttl_index_ensured:
            self._collection.create_indexes([_TTL_INDEX])
            _ttl_index_ensured = True
        window = timedelta(seconds=self._settings.window_seconds)
        floor = now - window
        expires_at = now + window + timedelta(days=1)
        fresh = {"failures": 1, "windowStart": now, "blockedUntil": None,
                 "updatedAt": now, "expiresAt": expires_at}
        increment = {"$inc": {"failures": 1}, "$set": {"updatedAt": now, "expiresAt": expires_at}}
        for _ in range(2):
            record = self._collection.find_one_and_update(
                {"_id": key, "windowStart": {"$gt": floor}}, increment, return_document=ReturnDocument.AFTER,
            )
            if record is not None:
                return record
            record = self._collection.find_one_and_update(
                {"_id": key, "$or": [{"windowStart": None}, {"windowStart": {"$lte": floor}}]},
                {"$set": fresh},
                return_document=ReturnDocument.AFTER,
            )
            if record is not None:
                return record
            try:
                self._collection.insert_one({"_id": key, **fresh})
                return dict(fresh)
            except DuplicateKeyError:
                continue
        record = self._collection.find_one_and_update({"_id": key}, increment, return_document=ReturnDocument.AFTER)
        return record or dict(fresh)

    def _advance(self, record: dict[str, Any] | None, now: datetime) -> tuple[dict[str, Any], int | None]:
        """The in-process version of one counted failure (caller holds the lock)."""
        record = record or {}
        window_start = record.get("windowStart")
        failures = int(record.get("failures", 0))
        if window_start is None or now - _aware(window_start) > timedelta(seconds=self._settings.window_seconds):
            window_start, failures = now, 0
        failures += 1
        delay, blocked_until = self._block(failures, now)
        horizon = max(
            _aware(window_start) + timedelta(seconds=self._settings.window_seconds),
            blocked_until or now,
        )
        return {
            "failures": failures,
            "windowStart": _aware(window_start),
            "blockedUntil": blocked_until,
            "updatedAt": now,
            "expiresAt": horizon + timedelta(days=1),
        }, delay

    def _block(self, failures: int, now: datetime) -> tuple[int | None, datetime | None]:
        if failures < self._settings.max_failures:
            return None, None
        extra = failures - self._settings.max_failures
        delay = min(self._settings.base_delay_seconds * (2 ** min(extra, 20)), self._settings.max_delay_seconds)
        return delay, now + timedelta(seconds=delay)

    def record_success(self, key: str) -> None:
        if not self.enabled:
            return
        if self._collection is None:
            with self._lock:
                self._memory.pop(key, None)
            return
        _fallback_pop(key)
        now = self._clock()
        try:
            # Reset rather than delete; the TTL index removes the record a day later.
            self._collection.update_one({"_id": key}, {"$set": {
                "failures": 0,
                "windowStart": None,
                "blockedUntil": None,
                "updatedAt": now,
                "expiresAt": now + timedelta(days=1),
            }})
        except PyMongoError as error:
            # The sign-in already succeeded; a stale count only delays the next block decision.
            _store_failed(error, self._settings.store_failure_mode)

    def _read(self, key: str) -> dict[str, Any] | None:
        if self._collection is None:
            with self._lock:
                value = self._memory.get(key)
                return dict(value) if value else None
        try:
            return self._collection.find_one({"_id": key})
        except PyMongoError as error:
            self._on_store_error(error)
            return _fallback_get(key)

    def _on_store_error(self, error: PyMongoError) -> None:
        _store_failed(error, self._settings.store_failure_mode)
        if self._settings.store_failure_mode == "closed":
            raise LoginThrottleUnavailableError(retry_after=_CLOSED_RETRY_AFTER_SECONDS) from error


def _store_failed(error: Exception, mode: str) -> None:
    global _store_failures, _last_alert
    _store_failures += 1
    now = time.monotonic()
    if now - _last_alert >= _ALERT_INTERVAL_SECONDS:
        _last_alert = now
        _LOGGER.critical(
            "Login throttle store unavailable (%s, %d errors so far); %s",
            type(error).__name__,
            _store_failures,
            "counting failed sign-ins in process memory" if mode == "memory"
            else "refusing sign-in with 503 until the store answers",
        )


def _fallback_get(key: str) -> dict[str, Any] | None:
    with _fallback_lock:
        value = _fallback.get(key)
        return dict(value) if value else None


def _fallback_put(key: str, document: dict[str, Any]) -> None:
    with _fallback_lock:
        _fallback[key] = dict(document)
        _fallback.move_to_end(key)
        while len(_fallback) > _FALLBACK_MAX_KEYS:
            _fallback.popitem(last=False)


def _fallback_pop(key: str) -> None:
    with _fallback_lock:
        _fallback.pop(key, None)
