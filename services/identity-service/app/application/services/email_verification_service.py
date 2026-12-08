"""E-mail address verification for self-registered accounts (P-01).

- On registration (when verification is required) the account gets a verification state that blocks sign-in
  until the address is confirmed. Accounts without that state, including every account created before the
  feature was switched on, are not affected.
- The link carries a 256-bit token from ``secrets``; only its SHA-256 digest is stored, with an expiry (TTL
  index) and at most one open token per account, so a new link invalidates the previous one.
- Confirming claims the token with one conditional update, so a link works once even under concurrent use.
- Asking for a new link answers the same way for every address (no account enumeration) and is limited per
  address with the same atomic counter as password reset (SEC-05).
- Confirming an address proves control of the mailbox only; it is not a legal identity check.
"""

from __future__ import annotations

import hashlib
import re
import secrets
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from pymongo import ReturnDocument
from pymongo.errors import PyMongoError

from app.application.services.password_reset_service import PasswordResetService
from app.config.email_settings import EMAIL_ADDRESS
from app.config.email_verification_settings import EmailVerificationSettings
from app.domain.exceptions import (
    EmailVerificationRateLimitedError,
    EmailVerificationTokenInvalidError,
    EmailVerificationUnavailableError,
    PasswordResetRateLimitedError,
)
from app.domain.persistence import PersistedUser, PersistenceUnavailableError

EMAIL_VERIFICATION_TOKENS_COLLECTION = "email_verification_tokens"
EMAIL_VERIFICATION_REQUESTS_COLLECTION = "email_verification_requests"
EMAIL_VERIFICATION_STATE_COLLECTION = "email_verification_state"
_TOKEN = re.compile(r"^[A-Za-z0-9_-]{32,128}$")


def _digest(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def verification_address_key(address: str) -> str:
    return "verify:" + hashlib.sha256(address.strip().casefold().encode()).hexdigest()


def _aware(value: datetime) -> datetime:
    return value if value.tzinfo else value.replace(tzinfo=UTC)


@dataclass(frozen=True)
class PendingVerificationEmail:
    user_id: str
    link: str

    def __repr__(self) -> str:
        return f"PendingVerificationEmail(user_id={self.user_id!r}, link=<redacted>)"


class EmailVerificationService:
    def __init__(
        self,
        *,
        settings: EmailVerificationSettings,
        email_available: bool,
        tokens: Any,
        requests: Any,
        state: Any,
        users: Any,
        clock: Callable[[], datetime],
    ) -> None:
        self._settings = settings
        self._email_available = email_available
        self._tokens = tokens
        self._requests = requests
        self._state = state
        self._users = users
        self._clock = clock

    @property
    def required(self) -> bool:
        return self._settings.required

    @property
    def available(self) -> bool:
        return self._settings.required and self._email_available and self._settings.web_origin is not None

    @property
    def link_hours(self) -> int:
        return max(1, self._settings.token_ttl_seconds // 3600)

    def start(self, user: PersistedUser) -> PendingVerificationEmail:
        """Mark a new account as unverified and prepare its first link. Call only when ``required``."""
        if not self.available:
            raise EmailVerificationUnavailableError()
        now = self._now()
        try:
            self._state.update_one(
                {"_id": user.id},
                {"$set": {"required": True, "verifiedAt": None, "createdAt": now}},
                upsert=True,
            )
        except PyMongoError as error:
            raise PersistenceUnavailableError("E-mail verification is unavailable.") from error
        return self._issue(user.id, now)

    def resend(self, address: str) -> PendingVerificationEmail | None:
        """A new link for an unverified account, or None. The outward answer is the same either way."""
        if not self.available:
            raise EmailVerificationUnavailableError()
        normalized = address.strip().casefold()
        try:
            PasswordResetService._count_request(self, verification_address_key(normalized))  # type: ignore[arg-type]
        except PasswordResetRateLimitedError as limited:
            raise EmailVerificationRateLimitedError(retry_after=limited.retry_after) from None
        try:
            user = self._users.get_by_username(normalized)
            if user is None or not EMAIL_ADDRESS.fullmatch(user.username):
                return None
            state = self._state.find_one({"_id": user.id})
        except PyMongoError as error:
            raise PersistenceUnavailableError("E-mail verification is unavailable.") from error
        if not state or not state.get("required") or state.get("verifiedAt") is not None:
            return None
        return self._issue(user.id, self._now())

    def confirm(self, token: str) -> str:
        """Confirm the address behind a link. Returns the account id."""
        if not isinstance(token, str) or not _TOKEN.fullmatch(token):
            raise EmailVerificationTokenInvalidError()
        now = self._now()
        try:
            record = self._tokens.find_one_and_update(
                {"tokenHash": _digest(token), "usedAt": None, "expiresAt": {"$gt": now}},
                {"$set": {"usedAt": now}},
                return_document=ReturnDocument.AFTER,
            )
            if record is None:
                raise EmailVerificationTokenInvalidError()
            self._state.update_one(
                {"_id": record["_id"]},
                {"$set": {"required": True, "verifiedAt": now}},
                upsert=True,
            )
        except PyMongoError as error:
            raise PersistenceUnavailableError("E-mail verification is unavailable.") from error
        return str(record["_id"])

    def blocks_sign_in(self, user_id: str) -> bool:
        """True only for accounts registered under required verification that have not confirmed yet."""
        try:
            state = self._state.find_one({"_id": user_id})
        except PyMongoError as error:
            raise PersistenceUnavailableError("E-mail verification is unavailable.") from error
        return bool(state and state.get("required") and state.get("verifiedAt") is None)

    def status(self, user_id: str) -> str:
        """VERIFIED, UNVERIFIED, or NOT_REQUIRED (accounts created without the requirement)."""
        try:
            state = self._state.find_one({"_id": user_id})
        except PyMongoError:
            return "UNKNOWN"
        if not state or not state.get("required"):
            return "NOT_REQUIRED"
        return "VERIFIED" if state.get("verifiedAt") is not None else "UNVERIFIED"

    def _issue(self, user_id: str, now: datetime) -> PendingVerificationEmail:
        token = secrets.token_urlsafe(32)
        try:
            self._tokens.update_one(
                {"_id": user_id},
                {"$set": {
                    "tokenHash": _digest(token),
                    "createdAt": now,
                    "expiresAt": now + timedelta(seconds=self._settings.token_ttl_seconds),
                    "usedAt": None,
                }},
                upsert=True,
            )
        except PyMongoError as error:
            raise PersistenceUnavailableError("E-mail verification is unavailable.") from error
        # The fragment never reaches a server: not in access logs, not in Referer headers.
        return PendingVerificationEmail(user_id=user_id, link=f"{self._settings.web_origin}/verify-email#token={token}")

    def _now(self) -> datetime:
        return _aware(self._clock()).astimezone(UTC)
