"""WP-33: the optional biometric service is reached only through a narrow, strictly limited gateway route."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.core.middleware import RateLimiterMiddleware
from app.main import app

client = TestClient(app)


@pytest.mark.parametrize("path", ["challenges", "enrollment", "verifications"])
def test_capture_endpoints_are_in_the_strict_tier(path) -> None:
    assert RateLimiterMiddleware(app)._is_sensitive_path(f"/api/v1/biometric/{path}")


def test_status_reads_are_not_in_the_strict_tier() -> None:
    assert not RateLimiterMiddleware(app)._is_sensitive_path("/api/v1/biometric/status")


@pytest.mark.parametrize("path", ["../admin", "health", "enrollment/../../x", "status/extra", "docs"])
def test_only_known_endpoints_are_forwarded(path) -> None:
    response = client.get(f"/api/v1/biometric/{path}")
    assert response.status_code == 404


def test_a_server_without_the_biometric_service_says_so_clearly() -> None:
    response = client.get("/api/v1/biometric/status")  # nothing listens on the default address in tests
    assert response.status_code == 503
    assert response.json() == {"detail": "Face check is not offered on this server.", "code": "BIOMETRIC_UNAVAILABLE"}
