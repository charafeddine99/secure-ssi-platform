"""E-mail address verification for self-registered accounts (P-01).

IDENTITY_EMAIL_VERIFICATION_REQUIRED decides whether a newly registered account must confirm its address
before it can sign in. Unset, it is on in a production-like environment and off in development, so the local
workflow does not change. When it is on, registration also needs working e-mail and IDENTITY_WEB_ORIGIN for
the link; without them registration answers 503 instead of creating accounts that can never be confirmed.

Confirming an address proves control of that mailbox, nothing more: it is not a legal identity check, and
the code is never a second sign-in factor. Accounts that existed before this setting was switched on are not
affected.

Holder plan, step 3 (2026-12-12): the e-mail also carries a 6-digit code. Only an HMAC-SHA256 of it under
IDENTITY_EMAIL_CODE_SECRET (32+ characters; required in production-like environments) is stored. A code
lives 15 minutes, allows 5 attempts and works once; a new e-mail replaces it, at most one every 60 seconds and
3 an hour per address.
"""

import os
from collections.abc import Mapping
from dataclasses import dataclass, field

from app.config.environment_policy import is_production_like
from app.config.password_reset_settings import _number, _origin
from app.domain.persistence import PersistenceConfigurationError


_DEVELOPMENT_CODE_SECRET = "local-email-code-secret-not-for-production-2026-only"


@dataclass(frozen=True)
class EmailVerificationSettings:
    required: bool = False
    token_ttl_seconds: int = 86_400
    max_requests_per_hour: int = 3
    web_origin: str | None = None
    code_secret: str = field(default=_DEVELOPMENT_CODE_SECRET, repr=False)
    code_ttl_seconds: int = 900
    code_max_attempts: int = 5
    resend_cooldown_seconds: int = 60


def load_email_verification_settings(environ: Mapping[str, str] | None = None) -> EmailVerificationSettings:
    values = os.environ if environ is None else environ
    production = is_production_like(values.get("IDENTITY_ENVIRONMENT", "development"))
    raw = values.get("IDENTITY_EMAIL_VERIFICATION_REQUIRED", "").strip().casefold()
    if raw and raw not in {"true", "false"}:
        raise PersistenceConfigurationError("IDENTITY_EMAIL_VERIFICATION_REQUIRED must be true or false.")
    required = (raw == "true") if raw else production
    code_secret = values.get("IDENTITY_EMAIL_CODE_SECRET", "").strip()
    if code_secret and len(code_secret) < 32:
        raise PersistenceConfigurationError("IDENTITY_EMAIL_CODE_SECRET must be at least 32 characters.")
    if production and required and not code_secret:
        raise PersistenceConfigurationError("Production-like environments need IDENTITY_EMAIL_CODE_SECRET.")
    return EmailVerificationSettings(
        required=required,
        token_ttl_seconds=_number(values, "IDENTITY_EMAIL_VERIFICATION_TOKEN_TTL_SECONDS", 86_400, 900, 604_800),
        max_requests_per_hour=_number(values, "IDENTITY_EMAIL_VERIFICATION_MAX_REQUESTS_PER_HOUR", 3, 1, 20),
        code_secret=code_secret or _DEVELOPMENT_CODE_SECRET,
        web_origin=_origin(
            values.get("IDENTITY_WEB_ORIGIN", "") or values.get("IDENTITY_WEBAUTHN_ORIGIN", ""),
            production=production,
        ),
    )
