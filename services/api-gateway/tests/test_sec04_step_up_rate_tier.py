"""SEC-04: second-factor code checks are limited like sign-in, not like ordinary API calls."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.core.middleware import RateLimiterMiddleware
from app.main import app

client = TestClient(app)


@pytest.mark.parametrize(
    "path",
    [
        "/api/v1/identity/auth/step-up",
        "/api/v1/identity/auth/step-up/verify",
        "/api/v1/identity/auth/mfa/totp",
        "/api/v1/identity/auth/mfa/totp/confirm",
    ],
)
def test_second_factor_paths_are_in_the_strict_tier(path) -> None:
    assert RateLimiterMiddleware(app)._is_sensitive_path(path)
    response = client.post(path, json={})
    assert response.headers.get("X-RateLimit-Limit") == "30"


def test_ordinary_paths_stay_in_the_standard_tier() -> None:
    assert not RateLimiterMiddleware(app)._is_sensitive_path("/api/v1/identity/auth/me")


def test_step_up_is_refused_once_the_strict_budget_is_spent() -> None:
    limited = TestClient(RateLimiterMiddleware(app, max_requests=100, window_seconds=60, sensitive_requests=2))
    for _ in range(2):
        limited.post("/api/v1/identity/auth/step-up", json={})
    exceeded = limited.post("/api/v1/identity/auth/step-up", json={})
    assert exceeded.status_code == 429
    assert "Retry-After" in exceeded.headers
