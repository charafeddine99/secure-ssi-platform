"""Self-service password reset by e-mail, built on the existing user store, hasher and session revocation.

Request:
- the answer is the same whether or not the address belongs to an account, and the e-mail is sent off the
  request path, so neither the response nor its timing tells an account exists;
- requests are limited per address (IDENTITY_PASSWORD_RESET_MAX_REQUESTS_PER_HOUR) under a digest of the
  address, so existing and unknown addresses are limited alike; the gateway also limits each client address;
- the token is 256 bits from ``secrets``; only its SHA-256 digest is stored; an account has at most one open
  token, so a new request invalidates the previous link; a TTL index removes records after expiry.

Confirm:
- the password policy is checked first, so a weak choice does not burn the link; then the token is claimed
  with one conditional update, so it works once even under concurrent use;
- the password hash is replaced and every session of the account ends;
- security keys, the authenticator app, Guardians and recovery time locks are left exactly as they were: an
  e-mail inbox alone must not be able to change every factor. For a while after a reset, adding a new
  security key or authenticator app needs proof with one the account already has (AccountSecurityState).
"""

import hashlib
import re
import secrets
from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from typing import Any

from pymongo.errors import DuplicateKeyError, PyMongoError

from app.config.email_settings import EMAIL_ADDRESS
from app.config.password_reset_settings import PasswordResetSettings
from app.domain.exceptions import (
    PasswordPolicyError,
    PasswordResetRateLimitedError,
    PasswordResetTokenInvalidError,
    PasswordResetUnavailableError,
)
from app.domain.password_policy import password_problem
from app.domain.persistence import PersistedUser, PersistenceUnavailableError

PASSWORD_RESET_TOKENS_COLLECTION = "password_reset_tokens"
PASSWORD_RESET_REQUESTS_COLLECTION = "password_reset_requests"
ACCOUNT_SECURITY_STATE_COLLECTION = "account_security_state"
_TOKEN = re.compile(r"^[A-Za-z0-9_-]{32,128}$")
_WINDOW = timedelta(hours=1)


def token_digest(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def address_key(address: str) -> str:
    return "reset:" + hashlib.sha256(address.strip().casefold().encode()).hexdigest()


def _aware(value: datetime) -> datetime:
    return value if value.tzinfo else value.replace(tzinfo=UTC)


@dataclass(frozen=True)
class PendingResetEmail:
    user_id: str
    link: str

    def __repr__(self) -> str:
        return f"PendingResetEmail(user_id={self.user_id!r}, link=<redacted>)"


class AccountSecurityState:
    """Per-account flags that outlive a session. Today: when the password was last reset by e-mail."""

    def __init__(self, collection: Any, *, clock: Callable[[], datetime], hold: timedelta) -> None:
        self._collection = collection
        self._clock = clock
        self._hold = hold

    def mark_password_reset(self, user_id: str, at: datetime) -> None:
        try:
            self._collection.update_one(
                {"_id": user_id},
                {"$set": {"passwordResetAt": at, "expiresAt": at + self._hold}},
                upsert=True,
            )
        except PyMongoError as error:
            raise PersistenceUnavailableError("Account security state is unavailable.") from error

    def factor_change_held(self, user_id: str) -> bool:
        try:
            document = self._collection.find_one({"_id": user_id})
        except PyMongoError as error:
            raise PersistenceUnavailableError("Account security state is unavailable.") from error
        if not document or not document.get("passwordResetAt"):
            return False
        return _aware(document["passwordResetAt"]) + self._hold > self._clock().astimezone(UTC)


class PasswordResetService:
    def __init__(
        self,
        *,
        settings: PasswordResetSettings,
        email_available: bool,
        tokens: Any,
        requests: Any,
        state: AccountSecurityState,
        users: Any,
        hasher: Any,
        clock: Callable[[], datetime],
    ) -> None:
        self._settings = settings
        self._email_available = email_available
        self._tokens = tokens
        self._requests = requests
        self._state = state
        self._users = users
        self._hasher = hasher
        self._clock = clock

    @property
    def available(self) -> bool:
        return self._settings.enabled and self._email_available and self._settings.web_origin is not None

    @property
    def link_minutes(self) -> int:
        return self._settings.token_ttl_seconds // 60

    def request(self, address: str) -> PendingResetEmail | None:
        """Prepare a reset for the address. Returns the e-mail to send, or None (same outward answer)."""
        if not self.available:
            raise PasswordResetUnavailableError()
        normalized = address.strip().casefold()
        self._count_request(address_key(normalized))
        try:
            user = self._users.get_by_username(normalized)
        except PyMongoError as error:
            raise PersistenceUnavailableError("Accounts are unavailable.") from error
        if user is None or not user.enabled or not EMAIL_ADDRESS.fullmatch(user.username):
            return None
        token = secrets.token_urlsafe(32)
        now = self._now()
        try:
            self._tokens.update_one(
                {"_id": user.id},
                {"$set": {
                    "tokenHash": token_digest(token),
                    "createdAt": now,
                    "expiresAt": now + timedelta(seconds=self._settings.token_ttl_seconds),
                    "usedAt": None,
                }},
                upsert=True,
            )
        except PyMongoError as error:
            raise PersistenceUnavailableError("Password reset is unavailable.") from error
        # The fragment never reaches a server: not in access logs, not in Referer headers.
        return PendingResetEmail(user_id=user.id, link=f"{self._settings.web_origin}/reset-password#token={token}")

    def confirm(self, token: str, new_password: str) -> PersistedUser:
        if not self.available:
            raise PasswordResetUnavailableError()
        if not isinstance(token, str) or not _TOKEN.fullmatch(token):
            raise PasswordResetTokenInvalidError()
        digest = token_digest(token)
        now = self._now()
        try:
            record = self._tokens.find_one({"tokenHash": digest})
        except PyMongoError as error:
            raise PersistenceUnavailableError("Password reset is unavailable.") from error
        if record is None or record.get("usedAt") is not None or _aware(record["expiresAt"]) <= now:
            raise PasswordResetTokenInvalidError()
        user = self._users.get_by_id(record["_id"])
        if user is None or not user.enabled:
            raise PasswordResetTokenInvalidError()
        problem = password_problem(new_password, username=user.username)
        if problem:
            raise PasswordPolicyError(problem)
        try:
            claimed = self._tokens.update_one(
                {"_id": user.id, "tokenHash": digest, "usedAt": None},
                {"$set": {"usedAt": now}},
            )
        except PyMongoError as error:
            raise PersistenceUnavailableError("Password reset is unavailable.") from error
        if claimed.matched_count != 1:
            raise PasswordResetTokenInvalidError()
        updated = self._users.update(
            replace(user, password_hash=self._hasher.hash_password(new_password)),
            expected_version=user.version,
        )
        self._state.mark_password_reset(user.id, now)
        return updated

    def _count_request(self, key: str) -> None:
        """Count one request for this address, atomically (SEC-05).

        Every step is a single conditional write, so parallel requests cannot all read the same
        count and pass: (1) $inc inside the current window while count < limit; (2) otherwise start
        a new window, but only over an expired one; (3) or create the first window (unique _id).
        A request that loses the race for (2) or (3) tries (1) once more.
        """
        now = self._now()
        window_floor = now - _WINDOW
        fresh = {"count": 1, "windowStart": now, "expiresAt": now + _WINDOW + timedelta(days=1)}
        try:
            for _ in range(2):
                if self._requests.find_one_and_update(
                    {"_id": key, "windowStart": {"$gt": window_floor},
                     "count": {"$lt": self._settings.max_requests_per_hour}},
                    {"$inc": {"count": 1}},
                ) is not None:
                    return
                if self._requests.find_one_and_update(
                    {"_id": key, "windowStart": {"$lte": window_floor}}, {"$set": fresh},
                ) is not None:
                    return
                try:
                    self._requests.insert_one({"_id": key, **fresh})
                    return
                except DuplicateKeyError:
                    continue  # another request created the window first: count against it
            record = self._requests.find_one({"_id": key}) or {}
        except PyMongoError as error:
            raise PersistenceUnavailableError("Password reset is unavailable.") from error
        start = _aware(record.get("windowStart") or now)
        raise PasswordResetRateLimitedError(retry_after=max(1, int((start + _WINDOW - now).total_seconds())))

    def _now(self) -> datetime:
        return self._clock().astimezone(UTC)
