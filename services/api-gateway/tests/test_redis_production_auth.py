"""TASK 4: a production-like gateway refuses to use Redis without a password.

Rate-limit and spray-guard counts live in Redis when GATEWAY_RATE_LIMIT_STORE=redis; whoever can
reach an unauthenticated Redis could reset or inflate every count. Development keeps working with
the local passwordless Redis.
"""

import pytest

from app.core.shared_state import load_shared_state_settings


def settings(environment: str, url: str):
    return load_shared_state_settings({
        "GATEWAY_ENVIRONMENT": environment,
        "GATEWAY_RATE_LIMIT_STORE": "redis",
        "GATEWAY_REDIS_URL": url,
    })


@pytest.mark.parametrize("environment", ["production", "staging", "prd", ""])
@pytest.mark.parametrize("url", ["redis://redis:6379/0", "redis://user@redis:6379/0", "redis://:@redis:6379/0"])
def test_production_like_gateway_refuses_redis_without_a_password(environment: str, url: str) -> None:
    with pytest.raises(RuntimeError, match="must carry the Redis password"):
        settings(environment, url)


@pytest.mark.parametrize("url", ["redis://:s3cret-value@redis:6379/0", "rediss://default:s3cret-value@redis:6380/0"])
def test_production_like_gateway_accepts_an_authenticated_url(url: str) -> None:
    assert settings("production", url).shared is True


def test_the_error_never_contains_the_url() -> None:
    with pytest.raises(RuntimeError) as error:
        settings("production", "redis://redis-host-name:6379/0")
    assert "redis-host-name" not in str(error.value)


def test_development_still_uses_the_local_passwordless_redis() -> None:
    assert settings("development", "redis://redis:6379/0").shared is True


def test_memory_store_needs_no_redis_in_any_environment() -> None:
    assert load_shared_state_settings({"GATEWAY_ENVIRONMENT": "production"}).shared is False


def test_environment_policy_is_the_shared_one() -> None:
    from app.core.environment_policy import DEVELOPMENT_ENVIRONMENTS

    assert DEVELOPMENT_ENVIRONMENTS == frozenset({"development", "dev", "local", "test", "testing"})
