"""Proof-of-work for holder sign-up (holder plan step 4, 2026-12-12), in the ALTCHA challenge format.

An extra layer against scripted mass sign-up; it does not replace the gateway's per-IP limit or the per-address
limit, and it is not a CAPTCHA: no third party is contacted and nothing identifies the person.

- GET issues ``{algorithm, challenge, maxnumber, salt, signature}``. The salt carries a random part and an
  expiry (``?expires=<unix time>``); ``challenge = SHA-256(salt + number)`` for a secret random ``number`` up to
  ``maxnumber``; ``signature = HMAC-SHA256(server secret, challenge)``. No state is kept for issued challenges.
- The browser searches numbers until the hash matches and sends back base64(JSON) with the number found.
- The server checks the signature, the expiry, the hash and the range, and then records the signature so a
  solution works once (records expire with the challenge).
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import json
import re
import secrets
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import parse_qs

from pymongo.errors import DuplicateKeyError, PyMongoError

from app.domain.exceptions import SignUpChallengeInvalidError
from app.domain.persistence import PersistenceUnavailableError

SIGN_UP_CHALLENGES_USED_COLLECTION = "sign_up_challenges_used"
#: Per-address sign-up counters (same atomic window counter as password reset); records expire by TTL.
REGISTRATION_REQUESTS_COLLECTION = "registration_requests"
ALGORITHM = "SHA-256"
_HEX64 = re.compile(r"^[0-9a-f]{64}$")


@dataclass(frozen=True)
class SignUpChallengeSettings:
    required: bool = True
    secret: str = ""
    max_number: int = 50_000
    ttl_seconds: int = 600

    def __repr__(self) -> str:
        return (f"SignUpChallengeSettings(required={self.required}, max_number={self.max_number}, "
                f"ttl_seconds={self.ttl_seconds}, secret=<redacted>)")


class SignUpChallengeService:
    def __init__(self, *, settings: SignUpChallengeSettings, used: Any, clock: Callable[[], datetime]) -> None:
        self._settings = settings
        self._used = used
        self._clock = clock

    @property
    def required(self) -> bool:
        return self._settings.required

    def issue(self) -> dict[str, Any]:
        expires = int((self._now() + timedelta(seconds=self._settings.ttl_seconds)).timestamp())
        salt = f"{secrets.token_hex(12)}?expires={expires}"
        number = secrets.randbelow(self._settings.max_number + 1)
        challenge = hashlib.sha256(f"{salt}{number}".encode()).hexdigest()
        return {
            "algorithm": ALGORITHM,
            "challenge": challenge,
            "maxnumber": self._settings.max_number,
            "salt": salt,
            "signature": self._sign(challenge),
        }

    def verify(self, payload: str | None) -> None:
        """Accept one solved challenge once, or raise SignUpChallengeInvalidError. A no-op when not required."""
        if not self._settings.required:
            return
        solution = self._decode(payload)
        challenge, salt, signature = solution["challenge"], solution["salt"], solution["signature"]
        number = solution["number"]
        expires = _expiry(salt)
        now = self._now()
        if (
            solution["algorithm"] != ALGORITHM
            or not _HEX64.fullmatch(challenge)
            or not _HEX64.fullmatch(signature)
            or expires is None
            or expires <= now
            or not 0 <= number <= self._settings.max_number
            or not hmac.compare_digest(signature, self._sign(challenge))
            or not hmac.compare_digest(hashlib.sha256(f"{salt}{number}".encode()).hexdigest(), challenge)
        ):
            raise SignUpChallengeInvalidError()
        try:
            self._used.insert_one({"_id": signature, "expiresAt": expires})
        except DuplicateKeyError:
            raise SignUpChallengeInvalidError() from None
        except PyMongoError as error:
            raise PersistenceUnavailableError("Sign-up is unavailable.") from error

    def _decode(self, payload: str | None) -> dict[str, Any]:
        if not isinstance(payload, str) or not payload or len(payload) > 2048:
            raise SignUpChallengeInvalidError()
        try:
            data = json.loads(base64.b64decode(payload, validate=True))
        except (binascii.Error, ValueError, UnicodeDecodeError):
            raise SignUpChallengeInvalidError() from None
        if not isinstance(data, dict):
            raise SignUpChallengeInvalidError()
        fields = {"algorithm": str, "challenge": str, "salt": str, "signature": str, "number": int}
        if any(not isinstance(data.get(name), kind) or isinstance(data.get(name), bool) for name, kind in fields.items()):
            raise SignUpChallengeInvalidError()
        return data

    def _sign(self, challenge: str) -> str:
        return hmac.new(self._settings.secret.encode(), challenge.encode(), hashlib.sha256).hexdigest()

    def _now(self) -> datetime:
        value = self._clock()
        return (value if value.tzinfo else value.replace(tzinfo=UTC)).astimezone(UTC)


def _expiry(salt: str) -> datetime | None:
    if len(salt) > 200 or "?" not in salt:
        return None
    values = parse_qs(salt.split("?", 1)[1]).get("expires", [])
    if len(values) != 1 or not values[0].isdigit():
        return None
    try:
        return datetime.fromtimestamp(int(values[0]), UTC)
    except (OverflowError, ValueError, OSError):
        return None
