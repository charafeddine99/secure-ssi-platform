"""Anti-automation settings for holder sign-up (holder plan step 4, 2026-12-12).

- IDENTITY_SIGNUP_CHALLENGE_REQUIRED: the proof-of-work check (ALTCHA format). On unless set to false, and it
  cannot be switched off in a production-like environment.
- IDENTITY_SIGNUP_CHALLENGE_SECRET: HMAC key for the challenges, 32+ characters; required in production-like
  environments. Development falls back to a fixed local value.
- IDENTITY_SIGNUP_CHALLENGE_MAX_NUMBER / _TTL_SECONDS: the work (search space) and how long a challenge lives.
- IDENTITY_REGISTRATION_MAX_PER_ADDRESS_PER_HOUR: sign-up requests per e-mail address and hour. This adds to,
  and does not replace, the gateway's strict per-IP limit on the sign-up route.
"""

import os
from collections.abc import Mapping
from dataclasses import dataclass

from app.application.services.sign_up_challenge_service import SignUpChallengeSettings
from app.config.environment_policy import is_production_like
from app.config.password_reset_settings import _number
from app.domain.persistence import PersistenceConfigurationError

_DEVELOPMENT_CHALLENGE_SECRET = "local-sign-up-challenge-secret-not-for-production-2026"


@dataclass(frozen=True)
class SignUpProtectionSettings:
    challenge: SignUpChallengeSettings
    max_registrations_per_address_per_hour: int = 5


def load_sign_up_protection_settings(environ: Mapping[str, str] | None = None) -> SignUpProtectionSettings:
    values = os.environ if environ is None else environ
    production = is_production_like(values.get("IDENTITY_ENVIRONMENT", "development"))
    raw = values.get("IDENTITY_SIGNUP_CHALLENGE_REQUIRED", "").strip().casefold()
    if raw and raw not in {"true", "false"}:
        raise PersistenceConfigurationError("IDENTITY_SIGNUP_CHALLENGE_REQUIRED must be true or false.")
    required = raw != "false"
    if production and not required:
        raise PersistenceConfigurationError("The sign-up challenge cannot be switched off in production.")
    secret = values.get("IDENTITY_SIGNUP_CHALLENGE_SECRET", "").strip()
    if secret and len(secret) < 32:
        raise PersistenceConfigurationError("IDENTITY_SIGNUP_CHALLENGE_SECRET must be at least 32 characters.")
    if production and not secret:
        raise PersistenceConfigurationError("Production-like environments need IDENTITY_SIGNUP_CHALLENGE_SECRET.")
    return SignUpProtectionSettings(
        challenge=SignUpChallengeSettings(
            required=required,
            secret=secret or _DEVELOPMENT_CHALLENGE_SECRET,
            max_number=_number(values, "IDENTITY_SIGNUP_CHALLENGE_MAX_NUMBER", 50_000, 1_000, 1_000_000),
            ttl_seconds=_number(values, "IDENTITY_SIGNUP_CHALLENGE_TTL_SECONDS", 600, 60, 3_600),
        ),
        max_registrations_per_address_per_hour=_number(
            values, "IDENTITY_REGISTRATION_MAX_PER_ADDRESS_PER_HOUR", 5, 1, 20,
        ),
    )
