"""Self-service password reset by e-mail (off by default).

IDENTITY_PASSWORD_RESET_ENABLED=true turns it on, and it then also needs working e-mail (email_settings) and
the browser-facing origin of the web app, IDENTITY_WEB_ORIGIN (IDENTITY_WEBAUTHN_ORIGIN is used when unset).

The origin is configuration on purpose: building the link from the request's Host or X-Forwarded-Host
header would let anyone send a victim a genuine reset message whose link points at the attacker's site
("password reset poisoning").
"""

import os
from collections.abc import Mapping
from dataclasses import dataclass
from urllib.parse import urlsplit

from app.config.environment_policy import is_production_like
from app.domain.persistence import PersistenceConfigurationError


@dataclass(frozen=True)
class PasswordResetSettings:
    enabled: bool = False
    token_ttl_seconds: int = 1800
    max_requests_per_hour: int = 3
    web_origin: str | None = None
    # After a reset, adding a security key or authenticator app needs proof with an existing factor
    # for this long, whatever IDENTITY_FACTOR_BINDING_STEP_UP_REQUIRED says.
    factor_change_hold_days: int = 7


def _number(values: Mapping[str, str], name: str, default: int, low: int, high: int) -> int:
    raw = values.get(name, "").strip()
    if not raw:
        return default
    try:
        value = int(raw)
    except ValueError as error:
        raise PersistenceConfigurationError(f"{name} must be a whole number.") from error
    if not low <= value <= high:
        raise PersistenceConfigurationError(f"{name} must be between {low} and {high}.")
    return value


def _origin(raw: str, *, production: bool) -> str | None:
    origin = raw.strip().rstrip("/")
    if not origin:
        return None
    parts = urlsplit(origin)
    if parts.scheme not in {"http", "https"} or not parts.hostname or parts.path or parts.query or parts.fragment:
        raise PersistenceConfigurationError("IDENTITY_WEB_ORIGIN must be a bare origin such as https://example.org.")
    if production and parts.scheme != "https":
        raise PersistenceConfigurationError("A production-like web origin must use HTTPS.")
    return origin


def load_password_reset_settings(environ: Mapping[str, str] | None = None) -> PasswordResetSettings:
    values = os.environ if environ is None else environ
    production = is_production_like(values.get("IDENTITY_ENVIRONMENT", "development"))
    enabled = values.get("IDENTITY_PASSWORD_RESET_ENABLED", "false").strip().casefold() in {"1", "true", "yes"}
    origin = _origin(
        values.get("IDENTITY_WEB_ORIGIN", "") or values.get("IDENTITY_WEBAUTHN_ORIGIN", ""),
        production=production,
    )
    if enabled and origin is None:
        raise PersistenceConfigurationError("Password reset needs IDENTITY_WEB_ORIGIN for its links.")
    return PasswordResetSettings(
        enabled=enabled,
        token_ttl_seconds=_number(values, "IDENTITY_PASSWORD_RESET_TOKEN_TTL_SECONDS", 1800, 300, 3600),
        max_requests_per_hour=_number(values, "IDENTITY_PASSWORD_RESET_MAX_REQUESTS_PER_HOUR", 3, 1, 20),
        web_origin=origin,
        factor_change_hold_days=_number(values, "IDENTITY_PASSWORD_RESET_FACTOR_HOLD_DAYS", 7, 1, 90),
    )
