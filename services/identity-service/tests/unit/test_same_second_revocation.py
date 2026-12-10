"""A sign-in in the same whole second as a subject revocation must not produce a token revoked at birth.

Found in the WP-33 face-check run: recovery completion ends every session of the owner; a sign-in in that
same second got a token whose whole-second iat equals the revocation's not-before time, so its first use
answered 401.
"""

from datetime import UTC, datetime, timedelta

import pytest

from app.application.services.authentication_service import AuthenticationService
from app.config.auth_settings import AuthSettings
from app.domain.exceptions import AccessTokenRevokedError
from app.infrastructure.auth.argon2_password_hasher import Argon2PasswordHasher
from app.infrastructure.auth.jwt_access_token_service import JwtAccessTokenService
from app.infrastructure.auth.local_synthetic_user_provider import LocalSyntheticUserProvider
from app.infrastructure.auth.token_revocation import TokenRevocationStore

PASSWORD = "Holder-Prototype-2026!"


class Clock:
    def __init__(self, at: datetime) -> None:
        self.at = at

    def __call__(self) -> datetime:
        return self.at


def service(clock: Clock, slept: list[float], *, advance: bool = True) -> tuple[AuthenticationService, TokenRevocationStore]:
    settings = AuthSettings(
        enabled=True, jwt_issuer="test-secure-ssi-identity", jwt_audience="identity-service",
        access_token_lifetime_seconds=900, jwt_algorithm="HS256", jwt_secret="j" * 40,
        local_fixture_users_enabled=True, clock_skew_seconds=0, environment="test",
    )
    store = TokenRevocationStore(clock=clock)
    counter = iter(range(1_000))

    def sleep(seconds: float) -> None:
        slept.append(seconds)
        if advance:
            clock.at += timedelta(seconds=seconds)

    auth = AuthenticationService(
        user_provider=LocalSyntheticUserProvider.default(), password_hasher=Argon2PasswordHasher(),
        access_token_service=JwtAccessTokenService(settings), clock=clock,
        jti_generator=lambda: f"jti-{next(counter)}", revocation_store=store, sleep=sleep,
    )
    return auth, store


def test_sign_in_in_the_same_second_as_a_revocation_gets_a_working_token() -> None:
    clock, slept = Clock(datetime(2026, 12, 10, 9, 0, 0, 200_000, tzinfo=UTC)), []
    auth, _ = service(clock, slept)
    old = auth.authenticate(username="holder@example.test", password=PASSWORD)
    auth.revoke_subject(old.principal.id, reason="guardian_recovery_completed")
    clock.at += timedelta(milliseconds=500)  # same whole second

    new = auth.authenticate(username="holder@example.test", password=PASSWORD)

    assert slept and slept[0] < 1.0
    assert auth.authenticate_access_token(new.access_token).id == old.principal.id
    with pytest.raises(AccessTokenRevokedError):
        auth.authenticate_access_token(old.access_token)


def test_a_token_issued_before_the_revocation_stays_revoked_in_that_second() -> None:
    clock, slept = Clock(datetime(2026, 12, 10, 9, 0, 0, 100_000, tzinfo=UTC)), []
    auth, _ = service(clock, slept)
    before = auth.authenticate(username="holder@example.test", password=PASSWORD)
    clock.at += timedelta(milliseconds=300)
    auth.revoke_subject(before.principal.id)
    with pytest.raises(AccessTokenRevokedError):
        auth.authenticate_access_token(before.access_token)


def test_no_wait_without_a_recent_revocation() -> None:
    clock, slept = Clock(datetime(2026, 12, 10, 9, 0, 0, 900_000, tzinfo=UTC)), []
    auth, _ = service(clock, slept)
    session = auth.authenticate(username="holder@example.test", password=PASSWORD)
    assert slept == [] and auth.authenticate_access_token(session.access_token)


def test_a_revocation_that_does_not_end_is_refused_not_issued() -> None:
    clock, slept = Clock(datetime(2026, 12, 10, 9, 0, 0, tzinfo=UTC)), []
    auth, _ = service(clock, slept, advance=False)
    old = auth.authenticate(username="holder@example.test", password=PASSWORD)
    auth.revoke_subject(old.principal.id)
    with pytest.raises(AccessTokenRevokedError):
        auth.authenticate(username="holder@example.test", password=PASSWORD)


# ---- A failed step-up says why (seen in the same WP-33 run: a wrong code read "lacks the required permission").
import asyncio  # noqa: E402
import json  # noqa: E402

from starlette.requests import Request  # noqa: E402

from app.api.v1.error_handlers import authentication_error_handler  # noqa: E402
from app.application.services.step_up_service import StepUpLockedError, StepUpRequiredError  # noqa: E402
from app.domain.exceptions import PermissionDeniedError  # noqa: E402


def _body(error: Exception) -> tuple[int, dict]:
    request = Request({"type": "http", "method": "POST", "path": "/", "headers": [], "query_string": b""})
    response = asyncio.run(authentication_error_handler(request, error))
    return response.status_code, json.loads(response.body)["error"]


@pytest.mark.parametrize("error", [StepUpRequiredError("The authenticator code is invalid."),
                                   StepUpLockedError("Too many wrong codes. Try again later.")])
def test_a_failed_step_up_keeps_its_reason(error: Exception) -> None:
    status, body = _body(error)
    assert status == 403 and body["code"] == "PERMISSION_DENIED" and body["message"] == str(error)


def test_other_permission_errors_stay_generic() -> None:
    status, body = _body(PermissionDeniedError("role X missing for internal reason"))
    assert status == 403 and body["message"] == "The authenticated user lacks the required permission."
