"""Configuration and the release gate. Everything fails closed: a missing key, model or approval stops the feature."""

from __future__ import annotations

import base64
import binascii
import os
from dataclasses import dataclass


CONSENT_VERSION = "kvkk-face-recovery-1"


class ConfigurationError(RuntimeError):
    """The service must not serve biometric requests with this configuration."""


def _flag(name: str, default: str = "false") -> bool:
    return os.getenv(name, default).strip().lower() == "true"


def _float(name: str, default: float, low: float, high: float) -> float:
    try:
        value = float(os.getenv(name, str(default)))
    except ValueError as error:
        raise ConfigurationError(f"{name} must be a number.") from error
    if not low <= value <= high:
        raise ConfigurationError(f"{name} must be between {low} and {high}.")
    return value


@dataclass(frozen=True)
class Settings:
    enabled: bool
    environment: str
    mongo_uri: str
    template_key: bytes
    ticket_secret: str
    identity_url: str
    model_dir: str
    match_threshold: float
    consistency_threshold: float
    turn_threshold: float
    centre_threshold: float
    pitch_threshold: float
    retention_days: int
    dpia_reference: str
    pad_reference: str
    step_up_required: bool
    cors_origins: tuple[str, ...]

    @property
    def production(self) -> bool:
        return self.environment == "production"

    @classmethod
    def from_env(cls) -> Settings:
        raw_key = os.getenv("BIOMETRIC_TEMPLATE_KEY", "").strip()
        try:
            key = base64.b64decode(raw_key, validate=True) if raw_key else b""
        except (binascii.Error, ValueError) as error:
            raise ConfigurationError("BIOMETRIC_TEMPLATE_KEY must be base64.") from error
        settings = cls(
            enabled=_flag("BIOMETRIC_ENABLED"),
            environment=os.getenv("BIOMETRIC_ENVIRONMENT", "development").strip().lower(),
            mongo_uri=os.getenv("BIOMETRIC_MONGO_URI", "").strip(),
            template_key=key,
            ticket_secret=os.getenv("BIOMETRIC_RESULT_SECRET", ""),
            identity_url=os.getenv("IDENTITY_SERVICE_URL", "http://127.0.0.1:8001").rstrip("/"),
            model_dir=os.getenv("BIOMETRIC_MODEL_DIR", "/app/models"),
            match_threshold=_float("BIOMETRIC_MATCH_THRESHOLD", 0.363, 0.2, 0.9),
            consistency_threshold=_float("BIOMETRIC_CONSISTENCY_THRESHOLD", 0.30, 0.2, 0.9),
            turn_threshold=_float("BIOMETRIC_TURN_THRESHOLD", 0.22, 0.1, 0.8),
            centre_threshold=_float("BIOMETRIC_CENTRE_THRESHOLD", 0.12, 0.03, 0.3),
            pitch_threshold=_float("BIOMETRIC_PITCH_THRESHOLD", 0.12, 0.05, 0.5),
            retention_days=int(_float("BIOMETRIC_RETENTION_DAYS", 730, 1, 3650)),
            dpia_reference=os.getenv("BIOMETRIC_DPIA_REFERENCE", "").strip(),
            pad_reference=os.getenv("BIOMETRIC_PAD_EVALUATION_REFERENCE", "").strip(),
            step_up_required=_flag("BIOMETRIC_STEP_UP_REQUIRED", "true"),
            cors_origins=tuple(o.strip() for o in os.getenv("BIOMETRIC_CORS_ORIGINS", "").split(",") if o.strip()),
        )
        settings.validate()
        return settings

    def validate(self) -> None:
        if self.environment not in {"development", "test", "production"}:
            raise ConfigurationError("BIOMETRIC_ENVIRONMENT must be development, test or production.")
        if not self.enabled:
            return
        if self.production and not (self.dpia_reference and self.pad_reference):
            raise ConfigurationError(
                "Biometric processing is not approved for production: set BIOMETRIC_DPIA_REFERENCE (KVKK review) "
                "and BIOMETRIC_PAD_EVALUATION_REFERENCE (independent PAD evaluation)."
            )
        if len(self.template_key) != 32:
            raise ConfigurationError("BIOMETRIC_TEMPLATE_KEY must be 32 bytes (base64).")
        if len(self.ticket_secret) < 32:
            raise ConfigurationError("BIOMETRIC_RESULT_SECRET must be at least 32 characters.")
        if self.production and not self.mongo_uri:
            raise ConfigurationError("BIOMETRIC_MONGO_URI is required in production.")
        if self.production and not self.step_up_required:
            raise ConfigurationError("Step-up cannot be turned off in production.")
        if self.consistency_threshold > self.match_threshold + 0.2:
            raise ConfigurationError("Consistency threshold is out of line with the match threshold.")
