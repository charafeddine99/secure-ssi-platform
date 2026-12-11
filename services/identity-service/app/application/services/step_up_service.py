"""TOTP step-up. RFC 6238 maths comes from pyotp; this module only stores the
factor, applies replay and lockout rules, and issues narrowly scoped tokens."""

import hmac
import secrets
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

import jwt
import pyotp
from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from jwt.exceptions import InvalidTokenError
from pymongo import ReturnDocument
from pymongo.collection import Collection
from pymongo.errors import DuplicateKeyError, PyMongoError

from app.config.step_up_settings import StepUpSettings
from app.domain.auth import AuthenticatedPrincipal
from app.domain.exceptions import PermissionDeniedError
from app.domain.permissions import PLATFORM_ROLES
from app.domain.persistence import PersistenceUnavailableError


STEP_UP_AUDIENCE = "secure-ssi-step-up"
FACTOR_BINDING_ACTION = "account.factor.bind"
# Removing an authenticator has its own action, bound to that one key: a token
# minted for adding a factor (or for anything else) cannot remove one.
FACTOR_REMOVAL_ACTION = "account.factor.remove"
MFA_FACTORS_COLLECTION = "mfa_factors"
STEP_UP_TOKENS_COLLECTION = "step_up_tokens"
_TOTP_PERIOD = 30
_REQUIRED_CLAIMS = ["iss", "sub", "aud", "iat", "exp", "jti", "sid", "act", "res"]


class StepUpRequiredError(PermissionDeniedError):
    """A fresh second factor is missing, stale, replayed or for something else."""


class PrivilegedFactorRequiredError(PermissionDeniedError):
    """A platform staff account has no confirmed authenticator yet (STEP 5)."""


class StepUpLockedError(StepUpRequiredError):
    """Too many wrong codes; the factor is locked for a while."""


@dataclass(frozen=True)
class TotpEnrollment:
    secret: str
    otpauth_uri: str


class StepUpService:
    def __init__(
        self,
        *,
        factors: Collection[dict[str, Any]],
        tokens: Collection[dict[str, Any]],
        settings: StepUpSettings,
        issuer: str,
        clock: Callable[[], datetime],
    ) -> None:
        self._factors = factors
        self._tokens = tokens
        self._settings = settings
        self._issuer = issuer
        self._clock = clock

    @property
    def required(self) -> bool:
        return self._settings.required

    def require_privileged_factor(self, principal: AuthenticatedPrincipal) -> None:
        """STEP 5: platform staff act only with a confirmed authenticator (when the setting asks for it).

        Enrolling one needs only a signed-in session, so this never locks anyone out of enrolling.
        """
        if not self._settings.privileged_factor_required or not PLATFORM_ROLES.intersection(principal.roles):
            return
        factor = self._factor(principal.id)
        if not (factor and factor.get("confirmed")):
            raise PrivilegedFactorRequiredError(
                "Platform staff must enrol an authenticator before using their permissions.")

    @property
    def factor_binding_required(self) -> bool:
        return self._settings.factor_binding_step_up_required

    def status(self, user_id: str) -> dict[str, Any]:
        factor = self._factor(user_id)
        return {
            "required": self._settings.required,
            "enrolled": bool(factor and factor.get("confirmed")),
            "method": "TOTP" if factor and factor.get("confirmed") else None,
            "factor_binding_step_up_required": self._settings.factor_binding_step_up_required,
        }

    def require_for_factor_binding(
        self,
        principal: AuthenticatedPrincipal,
        token: str | None,
        *,
        has_existing_factor: bool,
        enforce: bool = False,
    ) -> None:
        """Adding an authenticator must be proved with one the account already has.

        A password and a session are not enough once a second factor exists:
        otherwise whoever stole the password could bind their own authenticator
        and then pass every later step-up. The first factor needs no step-up.
        Off unless IDENTITY_FACTOR_BINDING_STEP_UP_REQUIRED is true (always on in
        production-like environments) or ``enforce`` is set, which callers do
        for a while after an e-mail password reset.
        """
        if not (self._settings.factor_binding_step_up_required or enforce) or not has_existing_factor:
            return
        self._verify(principal, token, action=FACTOR_BINDING_ACTION, resource=principal.id)

    def require_for_factor_removal(
        self,
        principal: AuthenticatedPrincipal,
        token: str | None,
        *,
        resource: str,
    ) -> None:
        """Removing an authenticator always needs a fresh, single-use token for
        this exact key, whatever the global step-up setting says."""
        self._verify(principal, token, action=FACTOR_REMOVAL_ACTION, resource=resource)

    def begin_enrollment(
        self,
        principal: AuthenticatedPrincipal,
        *,
        current_code: str | None,
    ) -> TotpEnrollment:
        """A confirmed factor can only be replaced by proving that factor."""
        existing = self._factor(principal.id)
        if existing is not None and existing.get("confirmed"):
            if not current_code:
                raise StepUpRequiredError(
                    "The current authenticator code is required."
                )
            self._check_code(existing, current_code)
            existing = self._factor(principal.id)
        secret = pyotp.random_base32()
        now = self._now()
        document = {
            "userId": principal.id,
            "confirmed": False,
            "pendingSecret": self._seal(principal.id, secret),
            "secret": existing.get("secret") if existing else None,
            "lastCounter": existing.get("lastCounter", 0) if existing else 0,
            "failedAttempts": 0,
            "lockedUntil": None,
            "version": (existing.get("version", 0) if existing else 0) + 1,
            "updatedAt": now,
        }
        if existing is not None and existing.get("confirmed"):
            document["confirmed"] = True
        self._write(principal.id, document, existing)
        return TotpEnrollment(
            secret=secret,
            otpauth_uri=pyotp.TOTP(secret).provisioning_uri(
                name=principal.username,
                issuer_name=self._settings.totp_issuer,
            ),
        )

    def confirm_enrollment(
        self,
        principal: AuthenticatedPrincipal,
        *,
        code: str,
    ) -> None:
        factor = self._factor(principal.id)
        if factor is None or not factor.get("pendingSecret"):
            raise StepUpRequiredError("No authenticator enrollment is open.")
        secret = self._open(principal.id, factor["pendingSecret"])
        counter = self._matching_counter(secret, code)
        if counter is None:
            self._record_failure(factor)
            raise StepUpRequiredError("The authenticator code is invalid.")
        self._write(
            principal.id,
            {
                **factor,
                "confirmed": True,
                "secret": factor["pendingSecret"],
                "pendingSecret": None,
                "lastCounter": counter,
                "failedAttempts": 0,
                "lockedUntil": None,
                "version": factor.get("version", 0) + 1,
                "updatedAt": self._now(),
            },
            factor,
        )

    def issue_token(
        self,
        principal: AuthenticatedPrincipal,
        *,
        action: str,
        resource: str,
        code: str,
    ) -> tuple[str, int]:
        factor = self._factor(principal.id)
        if factor is None or not factor.get("confirmed"):
            raise StepUpRequiredError("No authenticator is enrolled.")
        self._check_code(factor, code)
        return self.mint_token(
            principal,
            action=action,
            resource=resource,
            method="otp",
        )

    def mint_token(
        self,
        principal: AuthenticatedPrincipal,
        *,
        action: str,
        resource: str,
        method: str,
    ) -> tuple[str, int]:
        """Only for callers that have just verified a factor themselves."""
        now = self._now()
        lifetime = self._settings.token_lifetime_seconds
        token = jwt.encode(
            {
                "iss": self._issuer,
                "sub": principal.id,
                "aud": STEP_UP_AUDIENCE,
                "iat": int(now.timestamp()),
                "exp": int((now + timedelta(seconds=lifetime)).timestamp()),
                "jti": secrets.token_urlsafe(24),
                "sid": principal.session_id,
                "act": action,
                "res": resource,
                "amr": [method],
            },
            self._settings.token_secret,
            algorithm="HS256",
        )
        return token, lifetime

    def require(
        self,
        principal: AuthenticatedPrincipal,
        token: str | None,
        *,
        action: str,
        resource: str,
    ) -> None:
        """No-op only when the setting allows it, which production never does."""
        if not self._settings.required:
            return
        self._verify(principal, token, action=action, resource=resource)

    def _verify(
        self,
        principal: AuthenticatedPrincipal,
        token: str | None,
        *,
        action: str,
        resource: str,
    ) -> None:
        """Check one step-up token for this session, action and resource, and use it up."""
        if not token or len(token) > 4096:
            raise StepUpRequiredError("Fresh authentication is required.")
        try:
            claims = jwt.decode(
                token,
                self._settings.token_secret,
                algorithms=["HS256"],
                audience=STEP_UP_AUDIENCE,
                issuer=self._issuer,
                options={"require": _REQUIRED_CLAIMS, "strict_aud": True},
            )
        except (InvalidTokenError, ValueError) as error:
            raise StepUpRequiredError(
                "Fresh authentication is required."
            ) from error
        if (
            claims["sub"] != principal.id
            or claims["sid"] != principal.session_id
            or claims["act"] != action
            or claims["res"] != resource
        ):
            raise StepUpRequiredError("Fresh authentication is required.")
        try:
            self._tokens.insert_one(
                {
                    "_id": str(claims["jti"]),
                    "expiresAt": datetime.fromtimestamp(
                        int(claims["exp"]), UTC
                    ),
                }
            )
        except DuplicateKeyError as error:
            raise StepUpRequiredError(
                "Fresh authentication is required."
            ) from error
        except PyMongoError as error:
            raise PersistenceUnavailableError(
                "Step-up replay protection is unavailable."
            ) from error

    def _check_code(self, factor: dict[str, Any], code: str) -> None:
        now = self._now()
        # SEC-04: take one attempt from the budget atomically *before* the code is checked.
        # Parallel wrong codes each count, and once the budget is spent no further code is
        # even evaluated until the lockout ends.
        factor = self._reserve_attempt(factor["userId"], now)
        secret = self._open(factor["userId"], factor["secret"])
        counter = self._matching_counter(secret, code)
        if counter is None or counter <= int(factor.get("lastCounter", 0)):
            self._record_failure(factor)
            raise StepUpRequiredError("The authenticator code is invalid.")
        updated = {
            **factor,
            "lastCounter": counter,
            "failedAttempts": 0,
            "lockedUntil": None,
            "version": factor.get("version", 0) + 1,
            "updatedAt": now,
        }
        # Compare-and-set: two requests racing with one code cannot both pass.
        self._write(factor["userId"], updated, factor)

    def _matching_counter(self, secret: str, code: str) -> int | None:
        if not isinstance(code, str) or not code.isdigit() or len(code) != 6:
            return None
        totp = pyotp.TOTP(secret)
        now = self._now()
        current = int(now.timestamp()) // _TOTP_PERIOD
        for offset in (-1, 0, 1):
            if hmac.compare_digest(totp.at(now, offset), code):
                return current + offset
        return None

    def _reserve_attempt(self, user_id: str, now: datetime) -> dict[str, Any]:
        """Count one attempt atomically; refuse while locked or once the budget is spent."""
        try:
            reserved = self._factors.find_one_and_update(
                {
                    "userId": user_id,
                    "$or": [{"lockedUntil": None}, {"lockedUntil": {"$lte": now}}],
                },
                {
                    "$inc": {"failedAttempts": 1, "version": 1},
                    "$set": {"lockedUntil": None, "updatedAt": now},
                },
                return_document=ReturnDocument.AFTER,
            )
        except PyMongoError as error:
            raise PersistenceUnavailableError(
                "Authenticator data is unavailable."
            ) from error
        if reserved is None:
            raise StepUpLockedError(
                "Too many wrong codes. Wait before trying again."
            )
        if int(reserved.get("failedAttempts", 0)) > self._settings.max_failed_attempts:
            self._lock_out(user_id, now)
            raise StepUpLockedError(
                "Too many wrong codes. Wait before trying again."
            )
        return reserved

    def _record_failure(self, factor: dict[str, Any]) -> None:
        """The attempt was already counted by _reserve_attempt; lock once the budget is used."""
        if int(factor.get("failedAttempts", 0)) >= self._settings.max_failed_attempts:
            self._lock_out(factor["userId"], self._now())

    def _lock_out(self, user_id: str, now: datetime) -> None:
        try:
            self._factors.update_one(
                {"userId": user_id},
                {
                    "$set": {
                        "lockedUntil": now + timedelta(seconds=self._settings.lockout_seconds),
                        "failedAttempts": 0,
                        "updatedAt": now,
                    },
                    "$inc": {"version": 1},
                },
            )
        except PyMongoError as error:
            raise PersistenceUnavailableError(
                "Authenticator data is unavailable."
            ) from error

    def _factor(self, user_id: str) -> dict[str, Any] | None:
        try:
            return self._factors.find_one({"userId": user_id})
        except PyMongoError as error:
            raise PersistenceUnavailableError(
                "Authenticator data is unavailable."
            ) from error

    def _write(
        self,
        user_id: str,
        document: dict[str, Any],
        expected: dict[str, Any] | None,
        *,
        tolerate_conflict: bool = False,
    ) -> None:
        fields = {k: v for k, v in document.items() if k != "_id"}
        try:
            if expected is None:
                self._factors.insert_one({"_id": user_id, **fields})
                return
            result = self._factors.update_one(
                {"userId": user_id, "version": expected.get("version", 0)},
                {"$set": fields},
            )
        except DuplicateKeyError as error:
            raise StepUpRequiredError(
                "Authenticator data changed. Try again."
            ) from error
        except PyMongoError as error:
            raise PersistenceUnavailableError(
                "Authenticator data is unavailable."
            ) from error
        if result.matched_count != 1 and not tolerate_conflict:
            raise StepUpRequiredError("Authenticator data changed. Try again.")

    def _seal(self, user_id: str, secret: str) -> str:
        return FactorCipher(self._settings).seal(user_id, secret)

    def _open(self, user_id: str, value: str) -> str:
        return FactorCipher(self._settings).open(user_id, value)

    def _now(self) -> datetime:
        return self._clock().astimezone(UTC)


def _aware(value: datetime) -> datetime:
    return value if value.tzinfo else value.replace(tzinfo=UTC)


class FactorCipher:
    """AES-256-GCM sealing of TOTP secrets, bound to the user id, with key versions (TASK 28).

    Sealed values look like ``k<id>:<hex nonce+ciphertext>``. Values from before key versioning have no prefix
    (hex never starts with ``k``); they are opened with the current key, then with each previous key.
    """

    def __init__(self, settings: StepUpSettings) -> None:
        self._current_id = settings.factor_key_id
        self._keys = {settings.factor_key_id: settings.factor_key, **dict(settings.previous_factor_keys)}

    @property
    def current_key_id(self) -> str:
        return self._current_id

    @staticmethod
    def key_id_of(value: str) -> str | None:
        """The key id a sealed value names, or None for a value from before versioning."""
        if value.startswith("k") and ":" in value:
            return value[1:value.index(":")]
        return None

    def seal(self, user_id: str, secret: str) -> str:
        nonce = secrets.token_bytes(12)
        sealed = AESGCM(self._keys[self._current_id]).encrypt(nonce, secret.encode(), user_id.encode())
        return f"k{self._current_id}:" + (nonce + sealed).hex()

    def open(self, user_id: str, value: str) -> str:
        key_id = self.key_id_of(value)
        if key_id is not None:
            key = self._keys.get(key_id)
            candidates = [key] if key is not None else []
            payload = value[value.index(":") + 1:]
        else:
            candidates = list(self._keys.values())
            payload = value
        try:
            raw = bytes.fromhex(payload)
        except ValueError as error:
            raise PersistenceUnavailableError("Authenticator data cannot be read.") from error
        for key in candidates:
            try:
                return AESGCM(key).decrypt(raw[:12], raw[12:], user_id.encode()).decode()
            except InvalidTag:
                continue
        raise PersistenceUnavailableError("Authenticator data cannot be read.")
