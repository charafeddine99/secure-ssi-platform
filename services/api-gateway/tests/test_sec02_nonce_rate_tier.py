"""SEC-02: the unauthenticated OID4VCI nonce endpoint stores a record per call, so it is limited
like the token endpoint (strict tier), not like ordinary reads."""

from __future__ import annotations

from fastapi.testclient import TestClient

from app.core.middleware import RateLimiterMiddleware
from app.main import app


def test_the_nonce_endpoint_is_in_the_strict_tier() -> None:
    assert RateLimiterMiddleware(app)._is_sensitive_path("/api/v1/oid4vci/nonce")
    response = TestClient(app).post("/api/v1/oid4vci/nonce")
    assert response.headers.get("X-RateLimit-Limit") == "30"


def test_nonce_requests_are_refused_once_the_strict_budget_is_spent() -> None:
    limited = TestClient(RateLimiterMiddleware(app, max_requests=100, window_seconds=60, sensitive_requests=2))
    for _ in range(2):
        limited.post("/api/v1/oid4vci/nonce")
    assert limited.post("/api/v1/oid4vci/nonce").status_code == 429
