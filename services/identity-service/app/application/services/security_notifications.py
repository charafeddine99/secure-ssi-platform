"""Security notices to the account owner by e-mail, with one delivery record per notice.

- The record (collection ``security_notifications``) says what was attempted and how it ended: ``sent``,
  ``failed`` (with a short reason code), ``not_sent`` (no e-mail address or no provider) or ``suppressed``
  (a similar notice went out recently). It never holds the message text, a link, a token, a password or
  credential data, and it expires after 90 days.
- Sending never decides or undoes the security change itself: problems are recorded and logged, not raised.
- Repeated events are limited, so failed sign-ins cannot turn into e-mail spam: a "suspicious sign-in" notice
  goes out at most once per cooldown per account.
- Messages are sent off the request path (``NotificationDispatcher``), so a slow provider neither delays the
  response nor, for password reset, reveals through timing whether an account exists.
"""

import logging
import secrets
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from typing import Any

from pymongo.errors import PyMongoError

from app.application.ports.email_sender import EmailDeliveryError, EmailSender, OutgoingEmail
from app.config.email_settings import EMAIL_ADDRESS

_LOGGER = logging.getLogger(__name__)

SECURITY_NOTIFICATIONS_COLLECTION = "security_notifications"
_RETENTION = timedelta(days=90)


class NoticeKind(StrEnum):
    PASSWORD_CHANGED = "PASSWORD_CHANGED"
    PASSWORD_RESET_REQUESTED = "PASSWORD_RESET_REQUESTED"
    PASSWORD_RESET_COMPLETED = "PASSWORD_RESET_COMPLETED"
    SECURITY_KEY_ADDED = "SECURITY_KEY_ADDED"
    TOTP_ADDED = "TOTP_ADDED"
    TOTP_REPLACED = "TOTP_REPLACED"
    AUTHENTICATOR_REMOVED = "AUTHENTICATOR_REMOVED"
    RECOVERY_REQUESTED = "RECOVERY_REQUESTED"
    RECOVERY_COMPLETED = "RECOVERY_COMPLETED"
    SUSPICIOUS_SIGN_IN = "SUSPICIOUS_SIGN_IN"
    EMAIL_VERIFICATION = "EMAIL_VERIFICATION"


COOLDOWNS: dict[NoticeKind, timedelta] = {NoticeKind.SUSPICIOUS_SIGN_IN: timedelta(hours=6)}

_NOT_YOU = (
    "\n\nIf this was not you, sign in and change your password, then check the security keys and "
    "authenticator app on your account security page. If you cannot sign in, use password reset or "
    "Guardian recovery."
)
_SIGNATURE = (
    "\n\nThis is an automatic security message from Secure SSI. Secure SSI never asks for your password "
    "or one-time codes by e-mail."
)

TEMPLATES: dict[NoticeKind, tuple[str, str]] = {
    NoticeKind.PASSWORD_CHANGED: (
        "Your Secure SSI password was changed",
        "The password of your Secure SSI account was changed, and every session was signed out." + _NOT_YOU,
    ),
    NoticeKind.PASSWORD_RESET_REQUESTED: (
        "Reset your Secure SSI password",
        "Someone asked to reset the password of your Secure SSI account. To choose a new password, open "
        "this link within {minutes} minutes:\n\n{link}\n\nThe link works once. Resetting the password keeps "
        "your security keys, authenticator app and Guardians as they are. If you did not ask for this, "
        "ignore this message: your password stays the same.",
    ),
    NoticeKind.PASSWORD_RESET_COMPLETED: (
        "Your Secure SSI password was reset",
        "The password of your Secure SSI account was reset with a link sent to this address, and every "
        "session was signed out. Your security keys, authenticator app and Guardians were not changed."
        + _NOT_YOU,
    ),
    NoticeKind.SECURITY_KEY_ADDED: (
        "A security key was added to your Secure SSI account",
        "A security key or passkey was added to your Secure SSI account." + _NOT_YOU,
    ),
    NoticeKind.TOTP_ADDED: (
        "An authenticator app was set up on your Secure SSI account",
        "An authenticator app for one-time codes was set up on your Secure SSI account." + _NOT_YOU,
    ),
    NoticeKind.TOTP_REPLACED: (
        "The authenticator app on your Secure SSI account was replaced",
        "The authenticator app for one-time codes on your Secure SSI account was replaced by a new one. Codes "
        "from the previous app no longer work." + _NOT_YOU,
    ),
    NoticeKind.AUTHENTICATOR_REMOVED: (
        "A security key was removed from your Secure SSI account",
        "A security key or passkey was removed from your Secure SSI account." + _NOT_YOU,
    ),
    NoticeKind.RECOVERY_REQUESTED: (
        "A wallet recovery was started on your Secure SSI account",
        "A Guardian recovery of your wallet was requested. It needs your Guardians' approval and waits for "
        "its time lock before it can finish. If you did not start it, cancel it on your recovery page now.",
    ),
    NoticeKind.RECOVERY_COMPLETED: (
        "A wallet recovery finished on your Secure SSI account",
        "A Guardian recovery of your wallet finished: a new wallet key replaced the old one, and every "
        "session was signed out." + _NOT_YOU,
    ),
    NoticeKind.EMAIL_VERIFICATION: (
        "Confirm your e-mail address for Secure SSI",
        "Someone created a Secure SSI account with this address. To confirm the address and be able to sign "
        "in, enter this code on the sign-up page within {code_minutes} minutes:\n\n    {code}\n\nOr open "
        "this link within {hours} hours:\n\n{link}\n\nThe code and the link work once; a newer e-mail "
        "replaces them. Confirming proves only that you control this mailbox; the code is not used to sign "
        "in. If you did not create an account, ignore this message: the account cannot be used without it.",
    ),
    NoticeKind.SUSPICIOUS_SIGN_IN: (
        "Many failed sign-ins on your Secure SSI account",
        "There were many failed attempts to sign in to your Secure SSI account, so further attempts are "
        "slowed down for a while. If they were not yours, someone may be guessing your password: consider "
        "changing it to a long, unique one.",
    ),
}


def recipient_address(username: str) -> str | None:
    """Accounts sign in with their e-mail address; anything else has no address to write to."""
    candidate = username.strip()
    return candidate if EMAIL_ADDRESS.fullmatch(candidate) else None


class SecurityNotifier:
    def __init__(
        self,
        *,
        sender: EmailSender,
        records: Any,
        find_username: Callable[[str], str | None],
        clock: Callable[[], datetime],
        link_minutes: int = 30,
        verification_hours: int = 24,
        code_minutes: int = 15,
    ) -> None:
        self._sender = sender
        self._records = records
        self._find_username = find_username
        self._clock = clock
        self._link_minutes = link_minutes
        self._verification_hours = verification_hours
        self._code_minutes = code_minutes

    @property
    def provider(self) -> str:
        return self._sender.provider

    def notify(self, user_id: str, kind: NoticeKind, *, link: str | None = None, code: str | None = None) -> str:
        """Send one notice and record the outcome. Never raises. Returns the recorded status."""
        now = self._clock().astimezone(UTC)
        record: dict[str, Any] = {
            "_id": "ntf_" + secrets.token_hex(12),
            "userId": user_id,
            "kind": kind.value,
            "provider": self._sender.provider,
            "createdAt": now,
            "expiresAt": now + _RETENTION,
        }
        try:
            status, reason = self._deliver(user_id, kind, link, now, code=code)
        except Exception as error:  # noqa: BLE001 - a notice must never break the caller
            status, reason = "failed", f"unexpected_{type(error).__name__}"
        record.update({"status": status, "reason": reason, "finishedAt": self._clock().astimezone(UTC)})
        try:
            self._records.insert_one(record)
        except PyMongoError as error:
            _LOGGER.warning("Security notice record was not written (%s)", type(error).__name__)
        if status == "failed":
            _LOGGER.error("Security notice %s was not delivered: %s", kind.value, reason)
        return status

    def _deliver(
        self, user_id: str, kind: NoticeKind, link: str | None, now: datetime, *, code: str | None = None,
    ) -> tuple[str, str]:
        cooldown = COOLDOWNS.get(kind)
        if cooldown is not None and self._records.find_one(
            {"userId": user_id, "kind": kind.value, "status": "sent", "createdAt": {"$gte": now - cooldown}}
        ):
            return "suppressed", "recent_notice"
        username = self._find_username(user_id)
        address = recipient_address(username) if username else None
        if address is None:
            return "not_sent", "no_email_address"
        subject, body = TEMPLATES[kind]
        if kind is NoticeKind.PASSWORD_RESET_REQUESTED:
            if not link:
                return "failed", "missing_link"
            body = body.format(link=link, minutes=self._link_minutes)
        elif kind is NoticeKind.EMAIL_VERIFICATION:
            if not link or not code:
                return "failed", "missing_link"
            body = body.format(link=link, hours=self._verification_hours, code=code, code_minutes=self._code_minutes)
        try:
            self._sender.send(OutgoingEmail(to=address, subject=subject, text=body + _SIGNATURE))
        except EmailDeliveryError as error:
            if error.reason == "email_not_configured":
                return "not_sent", error.reason
            return "failed", error.reason
        return "sent", ""

    def recent(self, user_id: str, *, limit: int = 10) -> list[dict[str, Any]]:
        try:
            rows = self._records.find({"userId": user_id}).sort("createdAt", -1).limit(limit)
            return [
                {"kind": row["kind"], "status": row["status"], "reason": row.get("reason", ""),
                 "createdAt": row["createdAt"]}
                for row in rows
            ]
        except PyMongoError:
            return []


class NotificationDispatcher:
    """Runs notices off the request thread. Tests replace it with ``InlineDispatcher``."""

    def __init__(self, workers: int = 2) -> None:
        self._executor = ThreadPoolExecutor(max_workers=workers, thread_name_prefix="security-notice")

    def submit(self, function: Callable[..., Any], *args: Any, **kwargs: Any) -> None:
        self._executor.submit(function, *args, **kwargs)


class InlineDispatcher:
    def submit(self, function: Callable[..., Any], *args: Any, **kwargs: Any) -> None:
        function(*args, **kwargs)
