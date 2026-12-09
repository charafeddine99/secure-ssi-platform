"""Short-lived, single-use, request-bound result tickets that the recovery service accepts."""

from __future__ import annotations

import secrets
from datetime import UTC, datetime, timedelta

import jwt

ISSUER = "secure-ssi-biometric"
AUDIENCE = "secure-ssi-recovery"
PURPOSE = "recovery-face-check"
LIFETIME = timedelta(minutes=10)


def issue(secret: str, *, user_id: str, recovery_request_id: str, score_bucket: str, now: datetime | None = None) -> str:
    issued = now or datetime.now(UTC)
    return jwt.encode(
        {
            "iss": ISSUER,
            "aud": AUDIENCE,
            "sub": user_id,
            "rid": recovery_request_id,
            "purpose": PURPOSE,
            "result": "MATCH",
            "score": score_bucket,
            "jti": secrets.token_urlsafe(24),
            "iat": int(issued.timestamp()),
            "nbf": int(issued.timestamp()),
            "exp": int((issued + LIFETIME).timestamp()),
        },
        secret,
        algorithm="HS256",
    )
