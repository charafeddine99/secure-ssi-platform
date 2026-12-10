"""TASK 8: a production-like identity service refuses docker-compose's default MongoDB passwords.

docker-compose falls back to known passwords ("change-me-app", ...) when the env file leaves them
empty. The preflight already fails on them; the service itself now refuses to start with them (or
with no password at all) in a production-like environment. Development is unchanged.
"""

import pytest

from app.config.mongo_settings import load_mongo_settings
from app.domain.persistence import PersistenceConfigurationError

COMPOSE_DEFAULT = "mongodb://identity_app:change-me-app@mongodb:27017/secure_identity?authSource=secure_identity"


def load(environment: str, uri: str, enabled: str = "true"):
    return load_mongo_settings({
        "IDENTITY_ENVIRONMENT": environment,
        "IDENTITY_MONGO_ENABLED": enabled,
        "IDENTITY_MONGO_URI": uri,
    })


@pytest.mark.parametrize("uri", [
    COMPOSE_DEFAULT,
    "mongodb://identity_app@mongodb:27017/secure_identity",
    "mongodb://mongodb:27017/secure_identity",
    "mongodb://identity_app:CHANGE-ME@mongodb:27017/secure_identity",
    "mongodb://identity_app:local-dev-password-0000000@mongodb:27017/secure_identity",
    "mongodb://identity_app:change%2Dme%2Dapp@mongodb:27017/secure_identity",
])
@pytest.mark.parametrize("environment", ["production", "staging", ""])
def test_production_like_identity_refuses_default_or_missing_mongo_passwords(uri: str, environment: str) -> None:
    with pytest.raises(PersistenceConfigurationError, match="IDENTITY_MONGO_URI needs real credentials") as error:
        load(environment, uri)
    assert "change" not in str(error.value).split("(")[0] and "mongodb://" not in str(error.value)


def test_a_real_password_is_accepted_in_production() -> None:
    settings = load("production", "mongodb://identity_app:Qx7vR2mN9pL4sT8wK3zB@mongodb:27017/secure_identity")
    assert settings.enabled is True


def test_development_keeps_the_compose_default() -> None:
    assert load("development", COMPOSE_DEFAULT).uri == COMPOSE_DEFAULT


def test_disabled_mongo_is_not_checked() -> None:
    assert load("production", COMPOSE_DEFAULT, enabled="false").enabled is False
