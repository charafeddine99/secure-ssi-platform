"""Password-spraying guard for sign-in (off by default: GATEWAY_LOGIN_SPRAY_GUARD_ENABLED).

What it adds to the two limits that already exist:
- the per-IP request limit (RateLimiterMiddleware: 30 sign-in requests a minute) counts requests, not
  accounts, so a slow spray of one password over many accounts from one address stays under it;
- the per-account throttle (identity-service) counts failures per account, so one or two tries per account
  never reach it.

This guard counts, per client address, how many DIFFERENT accounts failed to sign in inside a short window
and did not then sign in successfully from that address. A typing mistake followed by a successful sign-in
does not count, so a busy shared address (campus NAT, mobile carrier, VPN) where people sign in normally stays
far below the threshold; many accounts used from one address is not, by itself, treated as an attack.

Past the threshold the address's sign-in attempts are paused for a cool-down (429 + Retry-After), doubling on
repeated offences up to a cap. It is never permanent and only sign-in is paused. During a pause, an account
that signed in successfully from the same address in the last 24 hours may still sign in, so the people
sharing a NAT with an attacker keep working.

Privacy: usernames are kept only as a keyed hash (HMAC), only for the window; nothing goes to logs.

Replicas (COND-A): with GATEWAY_RATE_LIMIT_STORE=redis the counts, pauses and known-good sign-ins live in
the shared Redis (hashed client address, HMAC username, keys expire with their window), so a spray spread
over several gateway replicas is counted once. The HMAC key must then be the same on every replica
(GATEWAY_LOGIN_SPRAY_KEY_BASE64); without it the guard refuses to start in shared mode. If Redis cannot be
reached, sign-in is refused briefly (503) rather than counted per replica. In memory mode each replica keeps
its own counts with a random per-process key, as before.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import logging
import math
import os
import secrets
import time
from collections import OrderedDict
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field

from app.core.shared_state import SharedState, load_spray_key, shared_state

logger = logging.getLogger(__name__)

KNOWN_GOOD_SECONDS = 24 * 3600
_MAX_ACCOUNTS_PER_SOURCE = 1_000


@dataclass(frozen=True)
class SprayGuardSettings:
    enabled: bool = False
    distinct_accounts: int = 20
    window_seconds: int = 600
    cooldown_seconds: int = 300
    max_cooldown_seconds: int = 900


def load_spray_guard_settings(environ: Mapping[str, str] | None = None) -> SprayGuardSettings:
    values = os.environ if environ is None else environ

    def number(name: str, default: int, low: int, high: int) -> int:
        raw = values.get(name, "").strip()
        if not raw:
            return default
        value = int(raw)
        if not low <= value <= high:
            raise RuntimeError(f"{name} must be between {low} and {high}.")
        return value

    raw_enabled = values.get("GATEWAY_LOGIN_SPRAY_GUARD_ENABLED", "false").strip().casefold()
    if raw_enabled not in {"true", "false"}:
        raise RuntimeError("GATEWAY_LOGIN_SPRAY_GUARD_ENABLED must be true or false.")
    cooldown = number("GATEWAY_LOGIN_SPRAY_COOLDOWN_SECONDS", 300, 30, 3600)
    return SprayGuardSettings(
        enabled=raw_enabled == "true",
        distinct_accounts=number("GATEWAY_LOGIN_SPRAY_DISTINCT_ACCOUNTS", 20, 5, 1000),
        window_seconds=number("GATEWAY_LOGIN_SPRAY_WINDOW_SECONDS", 600, 60, 86400),
        cooldown_seconds=cooldown,
        max_cooldown_seconds=max(cooldown, number("GATEWAY_LOGIN_SPRAY_MAX_COOLDOWN_SECONDS", 900, 30, 86400)),
    )


@dataclass
class _Source:
    failures: OrderedDict[str, float] = field(default_factory=OrderedDict)
    known_good: OrderedDict[str, float] = field(default_factory=OrderedDict)
    paused_until: float = 0.0
    last_pause_end: float = 0.0
    level: int = 0


class LoginSprayGuard:
    def __init__(
        self,
        settings: SprayGuardSettings,
        *,
        clock: Callable[[], float] = time.monotonic,
        max_sources: int = 10_000,
        key: bytes | None = None,
        shared: SharedState | None = None,
    ) -> None:
        if settings.enabled and shared is not None and key is None:
            raise RuntimeError("A shared spray guard needs GATEWAY_LOGIN_SPRAY_KEY_BASE64 on every replica.")
        self._shared = shared
        self.settings = settings
        self._clock = clock
        self._max_sources = max_sources
        self._key = key or secrets.token_bytes(32)
        self._sources: OrderedDict[str, _Source] = OrderedDict()

    @property
    def enabled(self) -> bool:
        return self.settings.enabled

    def account_ref(self, body: bytes) -> str | None:
        """Keyed hash of the submitted username; None when the body names no username."""
        try:
            username = json.loads(body.decode("utf-8")).get("username")
        except (ValueError, UnicodeDecodeError, AttributeError):
            return None
        if not isinstance(username, str) or not username.strip():
            return None
        return hmac.new(self._key, username.strip().casefold().encode(), hashlib.sha256).hexdigest()[:32]

    def retry_after(self, source: str, account: str | None) -> int | None:
        """Seconds until this source may try to sign in again, or None to let the attempt through."""
        if not self.enabled:
            return None
        state = self._sources.get(source)
        if state is None:
            return None
        now = self._clock()
        if state.paused_until <= now:
            return None
        seen = state.known_good.get(account) if account else None
        if seen is not None and now - seen < KNOWN_GOOD_SECONDS:
            return None
        return max(1, math.ceil(state.paused_until - now))

    def record(self, source: str, account: str | None, status_code: int) -> None:
        """Learn from the identity service's answer to one sign-in attempt."""
        if not self.enabled or account is None:
            return
        now = self._clock()
        state = self._state(source)
        if status_code == 200:
            state.failures.pop(account, None)  # a mistake the owner then corrected does not count
            state.known_good[account] = now
            state.known_good.move_to_end(account)
            while len(state.known_good) > _MAX_ACCOUNTS_PER_SOURCE:
                state.known_good.popitem(last=False)
            return
        if status_code != 401:
            return
        state.failures[account] = now
        state.failures.move_to_end(account)
        horizon = now - self.settings.window_seconds
        while state.failures and next(iter(state.failures.values())) < horizon:
            state.failures.popitem(last=False)
        while len(state.failures) > _MAX_ACCOUNTS_PER_SOURCE:
            state.failures.popitem(last=False)
        if len(state.failures) >= self.settings.distinct_accounts and state.paused_until <= now:
            if now - state.last_pause_end > self.settings.window_seconds:
                state.level = 0
            cooldown = min(self.settings.cooldown_seconds * (2 ** min(state.level, 16)),
                           self.settings.max_cooldown_seconds)
            state.paused_until = now + cooldown
            state.last_pause_end = state.paused_until
            state.level += 1
            state.failures.clear()
            logger.warning(
                "Sign-in paused for one client address after %d different accounts failed (cool-down %d s)",
                self.settings.distinct_accounts, cooldown,
            )

    async def wait_seconds(self, source: str, account: str | None) -> int | None:
        """retry_after, from the shared store when there is one (raises SharedStateUnavailable)."""
        if not self.enabled:
            return None
        if self._shared is None:
            return self.retry_after(source, account)
        return await self._shared.spray_wait(source, account, known_good_seconds=KNOWN_GOOD_SECONDS)

    async def observe(self, source: str, account: str | None, status_code: int) -> None:
        """record, into the shared store when there is one (raises SharedStateUnavailable)."""
        if not self.enabled or account is None:
            return
        if self._shared is None:
            self.record(source, account, status_code)
            return
        cooldown = await self._shared.spray_record(
            source, account, status_code,
            window_seconds=self.settings.window_seconds,
            threshold=self.settings.distinct_accounts,
            cooldown_seconds=self.settings.cooldown_seconds,
            max_cooldown_seconds=self.settings.max_cooldown_seconds,
            known_good_seconds=KNOWN_GOOD_SECONDS,
            cap=_MAX_ACCOUNTS_PER_SOURCE,
        )
        if cooldown:
            logger.warning(
                "Sign-in paused for one client address after %d different accounts failed (cool-down %d s)",
                self.settings.distinct_accounts, cooldown,
            )

    def _state(self, source: str) -> _Source:
        state = self._sources.get(source)
        if state is None:
            if len(self._sources) >= self._max_sources:
                self._sources.popitem(last=False)
            state = _Source()
            self._sources[source] = state
        self._sources.move_to_end(source)
        return state


def build_spray_guard() -> LoginSprayGuard:
    settings = load_spray_guard_settings()
    shared = shared_state() if settings.enabled else None
    return LoginSprayGuard(settings, key=load_spray_key(), shared=shared)


SPRAY_GUARD = build_spray_guard()
