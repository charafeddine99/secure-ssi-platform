import base64
import binascii
import hashlib
import os
import re
from collections.abc import Mapping
from dataclasses import dataclass, field

from app.config.environment_policy import is_production_like
from app.domain.persistence import PersistenceConfigurationError


_DEVELOPMENT_STEP_UP_SECRET = (
    "local-step-up-token-secret-not-for-production-2026-only"
)
_DEVELOPMENT_FACTOR_KEY = hashlib.sha256(
    b"secure-ssi-development-mfa-factor-key"
).digest()


@dataclass(frozen=True)
class StepUpSettings:
    environment: str
    required: bool
    dual_control_required: bool
    token_secret: str = field(repr=False)
    factor_key: bytes = field(repr=False)
    token_lifetime_seconds: int = 120
    max_failed_attempts: int = 5
    lockout_seconds: int = 300
    totp_issuer: str = "Secure SSI"
    # Binding another authenticator needs a step-up token from one the account
    # already has (NIST SP 800-63B-4 4.1.2; OWASP MFA cheat sheet).
    factor_binding_step_up_required: bool = False
    # STEP 5: platform staff (admin, trust reviewer, platform auditor) use their permissions only with a
    # confirmed authenticator. Always on in production-like environments; IDENTITY_PRIVILEGED_MFA_REQUIRED
    # turns it on elsewhere.
    privileged_factor_required: bool = False
    # TASK 28: key versioning. New TOTP secrets are sealed under ``factor_key`` and tagged with its id;
    # ``previous_factor_keys`` (id -> key) only open older records until they are re-wrapped.
    factor_key_id: str = "1"
    previous_factor_keys: Mapping[str, bytes] = field(default_factory=dict, repr=False)


def load_step_up_settings(
    environ: Mapping[str, str] | None = None,
) -> StepUpSettings:
    values = os.environ if environ is None else environ
    environment = values.get("IDENTITY_ENVIRONMENT", "development")
    production = is_production_like(environment)
    secret = values.get("IDENTITY_STEP_UP_SECRET", "").strip()
    encoded = values.get("IDENTITY_MFA_FACTOR_KEY_BASE64", "").strip()
    if production and (
        not secret
        or secret == _DEVELOPMENT_STEP_UP_SECRET
        or len(secret) < 32
        or not encoded
    ):
        raise PersistenceConfigurationError(
            "Production-like environments need a step-up secret and an MFA "
            "factor key."
        )
    factor_key = _DEVELOPMENT_FACTOR_KEY
    if encoded:
        try:
            factor_key = base64.b64decode(encoded, validate=True)
        except (binascii.Error, ValueError) as error:
            raise PersistenceConfigurationError(
                "The MFA factor key is not valid base64."
            ) from error
        if len(factor_key) != 32:
            raise PersistenceConfigurationError(
                "The MFA factor key must be 32 bytes."
            )
    key_id = values.get("IDENTITY_MFA_FACTOR_KEY_ID", "1").strip() or "1"
    if not _KEY_ID.fullmatch(key_id):
        raise PersistenceConfigurationError("IDENTITY_MFA_FACTOR_KEY_ID: 1-16 letters, digits, - or _.")
    previous = _previous_keys(values.get("IDENTITY_MFA_FACTOR_PREVIOUS_KEYS", ""), current_id=key_id,
                              current_key=factor_key)
    return StepUpSettings(
        environment=environment,
        factor_key_id=key_id,
        previous_factor_keys=previous,
        required=production or _flag(values, "IDENTITY_STEP_UP_REQUIRED"),
        dual_control_required=(
            production or _flag(values, "IDENTITY_DUAL_CONTROL_REQUIRED")
        ),
        token_secret=secret or _DEVELOPMENT_STEP_UP_SECRET,
        factor_key=factor_key,
        factor_binding_step_up_required=(
            production or _flag(values, "IDENTITY_FACTOR_BINDING_STEP_UP_REQUIRED")
        ),
        privileged_factor_required=production or _flag(values, "IDENTITY_PRIVILEGED_MFA_REQUIRED"),
    )


def _flag(values: Mapping[str, str], name: str) -> bool:
    return values.get(name, "false").strip().casefold() == "true"


_KEY_ID = re.compile(r"^[A-Za-z0-9_-]{1,16}$")


def _previous_keys(raw: str, *, current_id: str, current_key: bytes) -> dict[str, bytes]:
    """``id:base64;id:base64`` - keys kept only to open records sealed before a rotation."""
    keys: dict[str, bytes] = {}
    for item in (part.strip() for part in raw.split(";")):
        if not item:
            continue
        key_id, _, encoded = item.partition(":")
        key_id = key_id.strip()
        if not _KEY_ID.fullmatch(key_id) or key_id == current_id or key_id in keys:
            raise PersistenceConfigurationError("IDENTITY_MFA_FACTOR_PREVIOUS_KEYS: each id once, not the current one.")
        try:
            key = base64.b64decode(encoded.strip(), validate=True)
        except (binascii.Error, ValueError) as error:
            raise PersistenceConfigurationError("A previous MFA factor key is not valid base64.") from error
        if len(key) != 32 or key == current_key:
            raise PersistenceConfigurationError("A previous MFA factor key must be 32 bytes and differ from the current one.")
        keys[key_id] = key
    return keys
