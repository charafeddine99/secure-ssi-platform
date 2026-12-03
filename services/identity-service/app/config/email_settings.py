"""Outgoing e-mail for account-security messages: password reset links and security notices.

Off by default. Nothing is sent unless IDENTITY_EMAIL_ENABLED=true and a provider is configured:

- ``smtp``: any SMTP relay. STARTTLS (default) or implicit TLS with certificate checks; plaintext ``none``
  is accepted only in development-like environments, for a local test sink;
- ``file``: development only. Each message is written as one ``.eml`` file into a private directory instead
  of being sent, so the reset flow can be followed without a provider. Rejected in production-like
  environments.

The SMTP password comes from the environment, is never logged and is hidden from ``repr``.
"""

import os
import re
from collections.abc import Mapping
from dataclasses import dataclass, field

from app.config.environment_policy import is_production_like
from app.domain.persistence import PersistenceConfigurationError


EMAIL_ADDRESS = re.compile(r"^[^@\s<>\"',;:\\()\[\]]{1,64}@[A-Za-z0-9-]{1,63}(\.[A-Za-z0-9-]{1,63})*\.[A-Za-z]{2,63}$")
_HOST = re.compile(r"^[A-Za-z0-9.-]{1,253}$")


@dataclass(frozen=True)
class EmailSettings:
    enabled: bool = False
    provider: str = "none"
    from_address: str = ""
    smtp_host: str = ""
    smtp_port: int = 587
    smtp_username: str = ""
    smtp_password: str = field(default="", repr=False)
    smtp_security: str = "starttls"
    smtp_timeout_seconds: float = 10.0
    file_directory: str = "/tmp/identity-mail"

    @property
    def deliverable(self) -> bool:
        return self.enabled and self.provider in {"smtp", "file"}


def _flag(values: Mapping[str, str], name: str) -> bool:
    return values.get(name, "false").strip().casefold() in {"1", "true", "yes"}


def load_email_settings(environ: Mapping[str, str] | None = None) -> EmailSettings:
    values = os.environ if environ is None else environ
    production = is_production_like(values.get("IDENTITY_ENVIRONMENT", "development"))
    if not _flag(values, "IDENTITY_EMAIL_ENABLED"):
        return EmailSettings()
    provider = values.get("IDENTITY_EMAIL_PROVIDER", "smtp").strip().casefold() or "smtp"
    if provider not in {"smtp", "file"}:
        raise PersistenceConfigurationError("IDENTITY_EMAIL_PROVIDER must be smtp or file.")
    from_address = values.get("IDENTITY_EMAIL_FROM_ADDRESS", "").strip()
    if not EMAIL_ADDRESS.fullmatch(from_address):
        raise PersistenceConfigurationError("IDENTITY_EMAIL_FROM_ADDRESS must be a plain e-mail address.")
    if provider == "file":
        if production:
            raise PersistenceConfigurationError("The file e-mail provider is for development only.")
        directory = values.get("IDENTITY_EMAIL_FILE_DIRECTORY", "").strip() or "/tmp/identity-mail"
        return EmailSettings(enabled=True, provider="file", from_address=from_address, file_directory=directory)
    host = values.get("IDENTITY_SMTP_HOST", "").strip()
    if not _HOST.fullmatch(host):
        raise PersistenceConfigurationError("IDENTITY_SMTP_HOST is required for SMTP.")
    try:
        port = int(values.get("IDENTITY_SMTP_PORT", "").strip() or "587")
        timeout = float(values.get("IDENTITY_SMTP_TIMEOUT_SECONDS", "").strip() or "10")
    except ValueError as error:
        raise PersistenceConfigurationError("SMTP port and timeout must be numbers.") from error
    if not 1 <= port <= 65535 or not 1 <= timeout <= 60:
        raise PersistenceConfigurationError("SMTP port or timeout is out of range.")
    security = values.get("IDENTITY_SMTP_SECURITY", "starttls").strip().casefold() or "starttls"
    if security not in {"starttls", "tls", "none"}:
        raise PersistenceConfigurationError("IDENTITY_SMTP_SECURITY must be starttls, tls or none.")
    if security == "none" and production:
        raise PersistenceConfigurationError("A production-like SMTP relay must use STARTTLS or TLS.")
    username = values.get("IDENTITY_SMTP_USERNAME", "").strip()
    password = values.get("IDENTITY_SMTP_PASSWORD", "")
    if bool(username) != bool(password):
        raise PersistenceConfigurationError(
            "Set both IDENTITY_SMTP_USERNAME and IDENTITY_SMTP_PASSWORD, or neither."
        )
    return EmailSettings(
        enabled=True,
        provider="smtp",
        from_address=from_address,
        smtp_host=host,
        smtp_port=port,
        smtp_username=username,
        smtp_password=password,
        smtp_security=security,
        smtp_timeout_seconds=timeout,
    )
