"""P-01: the unauthenticated e-mail confirmation endpoints get the strict per-address limit."""

from app.core.middleware import RateLimiterMiddleware


def test_email_verification_endpoints_use_the_strict_per_address_limit() -> None:
    limiter = RateLimiterMiddleware.__new__(RateLimiterMiddleware)
    for path in ("/api/v1/identity/auth/email-verification",
                 "/api/v1/identity/auth/email-verification/resend",
                 "/api/v1/identity/auth/email-verification/confirm"):
        assert limiter._is_sensitive_path(path) is True
    assert limiter._is_sensitive_path("/api/v1/identity/auth/me") is False
