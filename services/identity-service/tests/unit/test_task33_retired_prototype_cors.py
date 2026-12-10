"""TASK 33: the retired prototype app never grants cross-origin access (Semgrep wildcard-cors)."""

from fastapi.testclient import TestClient

from ssi_layer3_service import app


def test_preflight_from_foreign_origin_is_not_allowed() -> None:
    client = TestClient(app)
    response = client.options(
        "/health",
        headers={
            "Origin": "https://attacker.example",
            "Access-Control-Request-Method": "POST",
        },
    )
    assert response.headers.get("access-control-allow-origin") is None
    assert response.headers.get("access-control-allow-credentials") is None


def test_simple_request_with_origin_gets_no_cors_headers() -> None:
    client = TestClient(app)
    response = client.get("/health", headers={"Origin": "https://attacker.example"})
    assert response.headers.get("access-control-allow-origin") is None
