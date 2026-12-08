"""TASK 8: production recovery refuses docker-compose's default MongoDB password (or none)."""

import base64

import pytest

from app.core.config import RecoveryConfigurationError, load_settings

PRODUCTION = {
    "RECOVERY_ENVIRONMENT": "production",
    "RECOVERY_AUTH_JWT_SECRET": "J" * 32,
    "RECOVERY_IDENTITY_GRANT_SECRET": "G" * 32,
    "RECOVERY_SHARE_ENVELOPE_KEY_BASE64": base64.b64encode(b"E" * 32).decode(),
    "RECOVERY_STEP_UP_SECRET": "S" * 32,
    "FRAUD_INTERNAL_SERVICE_TOKEN": "F" * 32,
    "RECOVERY_MONGO_ENABLED": "true",
}
DEFAULT = "mongodb://recovery_app:change-me-recovery@mongodb:27017/secure_recovery?authSource=secure_recovery"


@pytest.mark.parametrize("uri", [None, DEFAULT, "mongodb://recovery_app@mongodb:27017/secure_recovery",
                                 "mongodb://recovery_app:placeholder-1234567890@mongodb:27017/secure_recovery"])
def test_production_refuses_default_or_missing_mongo_password(uri: str | None) -> None:
    values = dict(PRODUCTION)
    if uri is not None:
        values["RECOVERY_MONGO_URI"] = uri
    with pytest.raises(RecoveryConfigurationError, match="RECOVERY_MONGO_URI needs real credentials") as error:
        load_settings(values)
    assert "mongodb://" not in str(error.value)


def test_production_accepts_a_real_password() -> None:
    values = {**PRODUCTION, "RECOVERY_MONGO_URI": "mongodb://recovery_app:Hk4vQ9wZr2Lx7mPn3bTc@mongodb:27017/secure_recovery"}
    assert load_settings(values).mongo_enabled is True


def test_development_keeps_the_compose_default() -> None:
    assert load_settings({"RECOVERY_MONGO_ENABLED": "true"}).mongo_uri == DEFAULT
