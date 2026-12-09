from app.core.shared_state import (
    UNAVAILABLE_RETRY_AFTER,
    SharedState,
    SharedStateUnavailable,
    hashed,
    shared_state,
)
from app.core.telemetry import client_address
import time
import uuid
from collections import OrderedDict
from fastapi import Request, Response, status
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.responses import JSONResponse


class CorrelationIdMiddleware(BaseHTTPMiddleware):
    """
    Assigns or preserves a unique X-Correlation-ID header across requests
    for distributed request tracing and telemetry.
    """
    async def dispatch(self, request: Request, call_next):
        correlation_id = request.headers.get("x-correlation-id") or str(uuid.uuid4())
        request.state.correlation_id = correlation_id

        response: Response = await call_next(request)
        response.headers["X-Correlation-ID"] = correlation_id
        return response


class PathSafetyMiddleware(BaseHTTPMiddleware):
    """
    Rejects dot-segment and backslash paths before routing (OWASP API8/API9:2023).

    Proxy routes build upstream URLs from the path; an un-normalised '..' (raw or
    %2e/%2f-encoded, which Starlette decodes) would otherwise escape the
    /api/v1/<service>/ prefix and reach internal service routes.
    """
    async def dispatch(self, request: Request, call_next):
        path = request.scope.get("path", "")
        segments = path.split("/")
        if "\\" in path or any(segment in (".", "..") for segment in segments):
            return JSONResponse(
                status_code=status.HTTP_400_BAD_REQUEST,
                content={"error": {"code": "PATH_REJECTED", "message": "The request path is not allowed."}},
            )
        return await call_next(request)


class SecurityHeadersMiddleware(BaseHTTPMiddleware):
    """
    Injects enterprise defensive HTTP security headers according to OWASP guidelines.
    """
    def __init__(self, app, *, hsts_enabled: bool = False):
        super().__init__(app)
        self.hsts_enabled = hsts_enabled

    async def dispatch(self, request: Request, call_next):
        response: Response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["X-XSS-Protection"] = "1; mode=block"
        response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
        response.headers["Permissions-Policy"] = "camera=(), microphone=(), geolocation=()"
        response.headers["Content-Security-Policy"] = "default-src 'self'; frame-ancestors 'none'; object-src 'none'; base-uri 'self';"
        # API responses are never embedded cross-origin (no-cors); CORS fetches are unaffected.
        response.headers["Cross-Origin-Resource-Policy"] = "same-origin"
        response.headers["Cross-Origin-Opener-Policy"] = "same-origin"
        # HSTS is an operator opt-in: only enable it when a verified HTTPS
        # reverse-proxy boundary serves the public application. Do not emit
        # preload/includeSubDomains policy for localhost or unknown domains.
        if self.hsts_enabled:
            response.headers["Strict-Transport-Security"] = "max-age=31536000"
        return response


class RateLimiterMiddleware(BaseHTTPMiddleware):
    """
    Sliding-window rate limiter to protect microservice APIs from DoS
    and brute-force credential stuffing.
    - Standard endpoints: 180 requests per minute.
    - Sensitive endpoints (auth, credentials, recovery): 30 requests per minute.
    """
    def __init__(
        self,
        app,
        max_requests: int = 180,
        window_seconds: int = 60,
        sensitive_requests: int = 30,
        max_clients: int = 10_000,
        shared: SharedState | None | str = "auto",
    ):
        super().__init__(app)
        if max_clients < 1:
            raise ValueError("max_clients must be greater than zero")
        self.max_requests = max_requests
        self.sensitive_requests = sensitive_requests
        self.window_seconds = window_seconds
        self.max_clients = max_clients
        self.clients: OrderedDict[str, list[float]] = OrderedDict()
        # COND-A: GATEWAY_RATE_LIMIT_STORE=redis shares the counts between replicas.
        self.shared = shared_state() if shared == "auto" else shared

    def _is_sensitive_path(self, path: str) -> bool:
        sensitive_prefixes = (
            "/api/v1/auth/login",
            "/api/v1/identity/auth/login",
            "/api/v1/identity/auth/token",
            "/api/v1/identity/auth/password-reset",
            # P-01: confirmation links are sent and claimed here (unauthenticated, writes a record).
            "/api/v1/identity/auth/email-verification",
            # SEC-04: second-factor code checks get the strict per-address limit too.
            "/api/v1/identity/auth/step-up",
            "/api/v1/identity/auth/mfa/totp",
            "/api/v1/identity/auth/register",
            "/api/v1/oid4vci/token",
            # SEC-02: the unauthenticated nonce endpoint writes a record per call.
            "/api/v1/oid4vci/nonce",
            "/api/v1/oid4vci/credential",
            "/api/v1/identity/credentials/sign",
            "/api/v1/recovery/request",
            # WP-33: biometric frames are large and every check runs a model.
            "/api/v1/biometric/challenges",
            "/api/v1/biometric/enrollment",
            "/api/v1/biometric/verifications",
            "/api/v1/fraud/quarantine",
        )
        return any(path.startswith(prefix) for prefix in sensitive_prefixes)

    async def dispatch(self, request: Request, call_next):
        client_ip = client_address(request)
        now = time.time()
        path = request.url.path

        # Exclude health and root discovery from rate limiting
        if path in ("/health", "/api/v1/system/status", "/docs", "/openapi.json"):
            return await call_next(request)

        is_sensitive = self._is_sensitive_path(path)
        effective_limit = self.sensitive_requests if is_sensitive else self.max_requests
        tier = "sensitive" if is_sensitive else "standard"
        rate_key = f"{client_ip}:{tier}"

        if self.shared is not None:
            try:
                decision = await self.shared.window(
                    self.shared.key("rl", tier, hashed(client_ip)),
                    limit=effective_limit, window_seconds=self.window_seconds,
                )
            except SharedStateUnavailable:
                if is_sensitive:
                    # Fail closed, briefly: sign-in, second factor, tokens and resets are never
                    # counted per replica, so spreading them over replicas cannot raise the limit.
                    return self._unavailable(request)
                # Ordinary requests: keep a per-replica limit (never unlimited) until Redis is back.
            else:
                if not decision.allowed:
                    return self._limited(request, effective_limit, decision.retry_after, decision.reset_epoch)
                response: Response = await call_next(request)
                response.headers["X-RateLimit-Limit"] = str(effective_limit)
                response.headers["X-RateLimit-Remaining"] = str(max(0, effective_limit - decision.count))
                response.headers["X-RateLimit-Reset"] = str(decision.reset_epoch)
                return response

        if rate_key not in self.clients and len(self.clients) >= self.max_clients:
            # Bound per-process memory even if requests arrive with many client IPs.
            self.clients.popitem(last=False)

        # Clean timestamps older than the sliding window
        timestamps = self.clients.get(rate_key, [])
        timestamps = [t for t in timestamps if now - t < self.window_seconds]

        reset_time = int(timestamps[0] + self.window_seconds) if timestamps else int(now + self.window_seconds)
        remaining = max(0, effective_limit - len(timestamps))

        if len(timestamps) >= effective_limit:
            retry_after = int(self.window_seconds - (now - timestamps[0]))
            return self._limited(request, effective_limit, retry_after, reset_time)

        timestamps.append(now)
        self.clients[rate_key] = timestamps
        self.clients.move_to_end(rate_key)

        response: Response = await call_next(request)
        response.headers["X-RateLimit-Limit"] = str(effective_limit)
        response.headers["X-RateLimit-Remaining"] = str(remaining - 1 if remaining > 0 else 0)
        response.headers["X-RateLimit-Reset"] = str(reset_time)
        return response

    def _limited(self, request: Request, limit: int, retry_after: int, reset_time: int) -> JSONResponse:
        correlation_id = getattr(request.state, "correlation_id", str(uuid.uuid4()))
        return JSONResponse(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            content={
                "error": {
                    "code": "RATE_LIMIT_EXCEEDED",
                    "message": f"Rate limit of {limit} requests per minute exceeded for this endpoint tier.",
                    "correlation_id": correlation_id,
                    "retry_after": retry_after
                }
            },
            headers={
                "Retry-After": str(retry_after),
                "X-RateLimit-Limit": str(limit),
                "X-RateLimit-Remaining": "0",
                "X-RateLimit-Reset": str(reset_time),
            }
        )

    @staticmethod
    def _unavailable(request: Request) -> JSONResponse:
        correlation_id = getattr(request.state, "correlation_id", str(uuid.uuid4()))
        return JSONResponse(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            content={
                "error": {
                    "code": "RATE_LIMIT_STORE_UNAVAILABLE",
                    "message": "This action is briefly unavailable. Try again in a few seconds.",
                    "correlation_id": correlation_id,
                    "retry_after": UNAVAILABLE_RETRY_AFTER,
                }
            },
            headers={"Retry-After": str(UNAVAILABLE_RETRY_AFTER)},
        )
