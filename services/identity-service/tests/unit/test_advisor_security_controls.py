"""Advisor security controls (2026-11): per-account sign-in throttling,
step-up before binding another authenticator, and account-security audit events.

Both new behaviours are off by default; these tests cover the default (unchanged
behaviour) and the enabled mode.
"""

from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.api.v1.dependencies import (
    get_audit_event_repository,
    get_authentication_service,
    get_current_principal,
    get_login_throttle,
    get_step_up_service,
    get_webauthn_service,
)
from app.application.services.authentication_service import AuthenticationService
from app.application.services.step_up_service import (
    FACTOR_BINDING_ACTION,
    StepUpRequiredError,
    StepUpService,
)
from app.config.auth_settings import AuthSettings
from app.config.step_up_settings import StepUpSettings, load_step_up_settings
from app.domain.auth import AuthenticatedPrincipal
from app.domain.persistence import AuditEventType
from app.domain.permissions import Role
from app.infrastructure.auth.argon2_password_hasher import Argon2PasswordHasher
from app.infrastructure.auth.jwt_access_token_service import JwtAccessTokenService
from app.infrastructure.auth.local_synthetic_user_provider import LocalSyntheticUserProvider
from app.infrastructure.auth.login_throttle import (
    LoginThrottle,
    LoginThrottleSettings,
    load_login_throttle_settings,
)
from app.infrastructure.auth.token_revocation import TokenRevocationStore
from app.infrastructure.persistence.memory_db import MemoryCollection
from app.main import app


T0 = datetime(2026, 11, 25, 12, 0, tzinfo=UTC)
SECRET = "s" * 40
HOLDER_PASSWORD = "Holder-Prototype-2026!"


class Clock:
    def __init__(self) -> None:
        self.value = T0

    def __call__(self) -> datetime:
        return self.value

    def advance(self, seconds: float) -> None:
        self.value += timedelta(seconds=seconds)


def throttle(clock: Clock, *, collection: Any | None = None, **overrides: int) -> LoginThrottle:
    settings = LoginThrottleSettings(
        enabled=True,
        max_failures=overrides.get("max_failures", 3),
        window_seconds=overrides.get("window_seconds", 900),
        base_delay_seconds=overrides.get("base_delay_seconds", 30),
        max_delay_seconds=overrides.get("max_delay_seconds", 120),
    )
    return LoginThrottle(settings, collection=collection, clock=clock)


# --- LoginThrottle ---------------------------------------------------------


def test_disabled_throttle_never_blocks_or_stores_anything() -> None:
    collection = MemoryCollection()
    limiter = LoginThrottle(LoginThrottleSettings(enabled=False), collection=collection, clock=Clock())
    for _ in range(50):
        assert limiter.record_failure("login:k") is None
    assert limiter.retry_after("login:k") is None
    assert collection.count_documents({}) == 0


@pytest.mark.parametrize("use_collection", [False, True])
def test_block_starts_at_threshold_doubles_and_is_capped(use_collection: bool) -> None:
    clock = Clock()
    limiter = throttle(clock, collection=MemoryCollection() if use_collection else None)
    assert limiter.record_failure("k") is None
    assert limiter.record_failure("k") is None
    assert limiter.retry_after("k") is None
    assert limiter.record_failure("k") == 30
    assert limiter.retry_after("k") == 30
    clock.advance(31)
    assert limiter.retry_after("k") is None
    assert limiter.record_failure("k") == 60
    clock.advance(61)
    assert limiter.record_failure("k") == 120
    clock.advance(121)
    assert limiter.record_failure("k") == 120  # capped, never permanent


@pytest.mark.parametrize("use_collection", [False, True])
def test_success_resets_and_window_expiry_resets(use_collection: bool) -> None:
    clock = Clock()
    limiter = throttle(clock, collection=MemoryCollection() if use_collection else None)
    limiter.record_failure("k")
    limiter.record_failure("k")
    limiter.record_success("k")
    assert limiter.record_failure("k") is None
    assert limiter.record_failure("k") is None
    clock.advance(901)  # outside the 15-minute window: counting starts again
    assert limiter.record_failure("k") is None
    assert limiter.retry_after("k") is None


def test_keys_are_independent() -> None:
    limiter = throttle(Clock())
    for _ in range(3):
        limiter.record_failure("a")
    assert limiter.retry_after("a") == 30
    assert limiter.retry_after("b") is None


def test_settings_loader_defaults_and_bounds() -> None:
    assert load_login_throttle_settings({}) == LoginThrottleSettings()
    custom = load_login_throttle_settings({
        "IDENTITY_LOGIN_THROTTLE_ENABLED": "true",
        "IDENTITY_LOGIN_THROTTLE_MAX_FAILURES": "5",
        "IDENTITY_LOGIN_THROTTLE_BASE_DELAY_SECONDS": "10",
        "IDENTITY_LOGIN_THROTTLE_MAX_DELAY_SECONDS": "5",
    })
    assert custom.enabled and custom.max_failures == 5
    assert custom.max_delay_seconds == 10  # never below the base delay
    with pytest.raises(ValueError):
        load_login_throttle_settings({"IDENTITY_LOGIN_THROTTLE_MAX_FAILURES": "1"})


def test_stored_record_holds_no_password_ip_or_user_agent() -> None:
    collection = MemoryCollection()
    throttle(Clock(), collection=collection).record_failure("login:digest")
    stored = collection.find_one({"_id": "login:digest"})
    assert set(stored) == {"_id", "failures", "windowStart", "blockedUntil", "updatedAt", "expiresAt"}


# --- Step-up before binding another authenticator ---------------------------


def principal(session: str = "session-1", user: str = "user-1") -> AuthenticatedPrincipal:
    return AuthenticatedPrincipal(
        id=user, username=user, display_name=user, roles=(Role.HOLDER,),
        permissions=(), authentication_source="test", session_id=session,
    )


def step_up(*, binding: bool, required: bool = False) -> StepUpService:
    return StepUpService(
        factors=MemoryCollection(),
        tokens=MemoryCollection(),
        settings=StepUpSettings(
            environment="test", required=required, dual_control_required=False,
            token_secret=SECRET, factor_key=b"f" * 32,
            factor_binding_step_up_required=binding,
        ),
        issuer="secure-ssi-identity-service",
        clock=lambda: datetime.now(UTC),
    )


def test_factor_binding_off_by_default_is_a_no_op() -> None:
    service = step_up(binding=False)
    service.require_for_factor_binding(principal(), None, has_existing_factor=True)
    assert service.status("user-1")["factor_binding_step_up_required"] is False


def test_first_factor_never_needs_step_up() -> None:
    step_up(binding=True).require_for_factor_binding(principal(), None, has_existing_factor=False)


def test_existing_factor_requires_a_single_use_token_for_this_action() -> None:
    service = step_up(binding=True)
    who = principal()
    with pytest.raises(StepUpRequiredError):
        service.require_for_factor_binding(who, None, has_existing_factor=True)
    other, _ = service.mint_token(who, action="account.password.change", resource=who.id, method="otp")
    with pytest.raises(StepUpRequiredError):
        service.require_for_factor_binding(who, other, has_existing_factor=True)
    foreign, _ = service.mint_token(principal(session="session-2"), action=FACTOR_BINDING_ACTION, resource=who.id, method="otp")
    with pytest.raises(StepUpRequiredError):
        service.require_for_factor_binding(who, foreign, has_existing_factor=True)
    token, _ = service.mint_token(who, action=FACTOR_BINDING_ACTION, resource=who.id, method="webauthn")
    service.require_for_factor_binding(who, token, has_existing_factor=True)
    with pytest.raises(StepUpRequiredError):  # replay
        service.require_for_factor_binding(who, token, has_existing_factor=True)


def test_global_step_up_switch_is_unchanged_by_the_refactor() -> None:
    service = step_up(binding=False, required=False)
    service.require(principal(), None, action="x", resource="y")  # still a no-op when not required
    strict = step_up(binding=False, required=True)
    with pytest.raises(StepUpRequiredError):
        strict.require(principal(), None, action="x", resource="y")


def test_settings_factor_binding_flag_and_production_default() -> None:
    assert load_step_up_settings({}).factor_binding_step_up_required is False
    assert load_step_up_settings(
        {"IDENTITY_FACTOR_BINDING_STEP_UP_REQUIRED": "true"}
    ).factor_binding_step_up_required is True
    production = load_step_up_settings({
        "IDENTITY_ENVIRONMENT": "production",
        "IDENTITY_STEP_UP_SECRET": "p" * 40,
        "IDENTITY_MFA_FACTOR_KEY_BASE64": "ZmZmZmZmZmZmZmZmZmZmZmZmZmZmZmZmZmZmZmZmZmY=",
    })
    assert production.factor_binding_step_up_required is True


# --- Routes ----------------------------------------------------------------


class AuditRecorder:
    def __init__(self) -> None:
        self.events: list[Any] = []

    def append(self, event: Any) -> Any:
        self.events.append(event)
        return event

    def types(self) -> list[str]:
        return [str(event.event_type) for event in self.events]


class FakeWebAuthn:
    configured = True

    def __init__(self, enrolled: bool) -> None:
        self._enrolled = enrolled

    def enrolled(self, user_id: str) -> bool:
        return self._enrolled

    def registration_options(self, who: AuthenticatedPrincipal) -> dict[str, Any]:
        return {"challenge": "c", "rp": {"id": "example.test"}}


def auth_service() -> AuthenticationService:
    settings = AuthSettings(
        enabled=True, jwt_issuer="test-secure-ssi-identity", jwt_audience="identity-service",
        access_token_lifetime_seconds=900, jwt_algorithm="HS256", jwt_secret="j" * 40,
        local_fixture_users_enabled=True, clock_skew_seconds=10, environment="test",
    )
    return AuthenticationService(
        user_provider=LocalSyntheticUserProvider.default(),
        password_hasher=Argon2PasswordHasher(),
        access_token_service=JwtAccessTokenService(settings),
        clock=lambda: T0,
        jti_generator=lambda: "jti-advisor-tests",
        revocation_store=TokenRevocationStore(clock=lambda: T0),
    )


@pytest.fixture
def audit() -> AuditRecorder:
    return AuditRecorder()


@pytest.fixture
def api(audit: AuditRecorder):
    service = auth_service()
    app.dependency_overrides[get_authentication_service] = lambda: service
    app.dependency_overrides[get_audit_event_repository] = lambda: audit
    with TestClient(app, raise_server_exceptions=False) as client:
        yield client
    app.dependency_overrides.clear()


def sign_in(client: TestClient, username: str, password: str):
    return client.post("/api/v1/auth/token", json={"username": username, "password": password})


def test_login_unchanged_when_throttle_is_disabled(api: TestClient) -> None:
    app.dependency_overrides[get_login_throttle] = lambda: LoginThrottle(LoginThrottleSettings(enabled=False))
    for _ in range(12):
        assert sign_in(api, "holder@example.test", "wrong-password").status_code == 401
    assert sign_in(api, "holder@example.test", HOLDER_PASSWORD).status_code == 200


def test_throttled_login_answers_429_alike_for_known_and_unknown_names(api: TestClient, audit: AuditRecorder) -> None:
    limiter = throttle(Clock())
    app.dependency_overrides[get_login_throttle] = lambda: limiter
    shapes = []
    for username in ("holder@example.test", "nobody@example.test"):
        for _ in range(3):
            assert sign_in(api, username, "wrong-password").status_code == 401
        refused = sign_in(api, username, HOLDER_PASSWORD)  # even the right password waits
        assert refused.status_code == 429
        assert refused.headers["retry-after"] == "30"
        assert "www-authenticate" not in refused.headers
        shapes.append((refused.json()["error"]["code"], refused.json()["error"]["message"]))
    assert shapes[0] == shapes[1] == ("LOGIN_THROTTLED", "Too many sign-in attempts. Try again later.")
    assert audit.types().count(AuditEventType.LOGIN_THROTTLED.value) == 2  # one per block, not per attempt
    assert HOLDER_PASSWORD not in str([event.metadata for event in audit.events])


def test_successful_login_clears_the_failure_count(api: TestClient) -> None:
    limiter = throttle(Clock())
    app.dependency_overrides[get_login_throttle] = lambda: limiter
    for _ in range(2):
        sign_in(api, "holder@example.test", "wrong-password")
    assert sign_in(api, "holder@example.test", HOLDER_PASSWORD).status_code == 200
    for _ in range(2):
        assert sign_in(api, "holder@example.test", "wrong-password").status_code == 401
    assert sign_in(api, "holder@example.test", HOLDER_PASSWORD).status_code == 200


def holder() -> AuthenticatedPrincipal:
    from app.infrastructure.auth.local_synthetic_user_provider import LocalSyntheticUserProvider as Provider

    record = Provider.default().find_by_username("holder@example.test")
    who = AuthenticatedPrincipal.from_user(record.user, authentication_source="test")
    return AuthenticatedPrincipal(
        id=who.id, username=who.username, display_name=who.display_name, roles=who.roles,
        permissions=who.permissions, authentication_source="test", session_id="session-1",
    )


@pytest.mark.parametrize("binding", [False, True])
def test_new_security_key_with_an_existing_factor(api: TestClient, audit: AuditRecorder, binding: bool) -> None:
    who = holder()
    service = step_up(binding=binding)
    app.dependency_overrides[get_current_principal] = lambda: who
    app.dependency_overrides[get_step_up_service] = lambda: service
    app.dependency_overrides[get_webauthn_service] = lambda: FakeWebAuthn(enrolled=True)
    without = api.post("/api/v1/auth/webauthn/register/options", json={"password": HOLDER_PASSWORD})
    if not binding:
        assert without.status_code == 200  # default: unchanged behaviour
        return
    assert without.status_code == 403
    assert without.json()["error"]["code"] == "PERMISSION_DENIED"
    token, _ = service.mint_token(who, action=FACTOR_BINDING_ACTION, resource=who.id, method="webauthn")
    approved = api.post(
        "/api/v1/auth/webauthn/register/options",
        json={"password": HOLDER_PASSWORD},
        headers={"X-Step-Up-Token": token},
    )
    assert approved.status_code == 200
    # The password is still checked first, also with a valid token.
    token2, _ = service.mint_token(who, action=FACTOR_BINDING_ACTION, resource=who.id, method="webauthn")
    wrong = api.post(
        "/api/v1/auth/webauthn/register/options",
        json={"password": "wrong-password"},
        headers={"X-Step-Up-Token": token2},
    )
    assert wrong.status_code == 403


def test_first_security_key_needs_only_the_password(api: TestClient) -> None:
    who = holder()
    app.dependency_overrides[get_current_principal] = lambda: who
    app.dependency_overrides[get_step_up_service] = lambda: step_up(binding=True)
    app.dependency_overrides[get_webauthn_service] = lambda: FakeWebAuthn(enrolled=False)
    response = api.post("/api/v1/auth/webauthn/register/options", json={"password": HOLDER_PASSWORD})
    assert response.status_code == 200


@pytest.mark.parametrize("binding", [False, True])
def test_adding_totp_next_to_a_security_key(api: TestClient, binding: bool) -> None:
    who = holder()
    service = step_up(binding=binding)
    app.dependency_overrides[get_current_principal] = lambda: who
    app.dependency_overrides[get_step_up_service] = lambda: service
    app.dependency_overrides[get_webauthn_service] = lambda: FakeWebAuthn(enrolled=True)
    without = api.post("/api/v1/auth/mfa/totp", json={"password": HOLDER_PASSWORD})
    assert without.status_code == (403 if binding else 200)
    if binding:
        token, _ = service.mint_token(who, action=FACTOR_BINDING_ACTION, resource=who.id, method="webauthn")
        approved = api.post(
            "/api/v1/auth/mfa/totp",
            json={"password": HOLDER_PASSWORD},
            headers={"X-Step-Up-Token": token},
        )
        assert approved.status_code == 200
        assert "secret" in approved.json()


def test_mfa_status_reports_the_binding_flag(api: TestClient) -> None:
    app.dependency_overrides[get_current_principal] = holder
    app.dependency_overrides[get_step_up_service] = lambda: step_up(binding=True)
    body = api.get("/api/v1/auth/mfa").json()
    assert body["factorBindingStepUpRequired"] is True
    assert {"required", "enrolled", "method"} <= set(body)


def test_confirmed_totp_is_audited_without_secret_material(api: TestClient, audit: AuditRecorder) -> None:
    import pyotp

    who = holder()
    service = step_up(binding=False)
    app.dependency_overrides[get_current_principal] = lambda: who
    app.dependency_overrides[get_step_up_service] = lambda: service
    app.dependency_overrides[get_webauthn_service] = lambda: FakeWebAuthn(enrolled=False)
    secret = api.post("/api/v1/auth/mfa/totp", json={"password": HOLDER_PASSWORD}).json()["secret"]
    confirmed = api.post("/api/v1/auth/mfa/totp/confirm", json={"code": pyotp.TOTP(secret).now()})
    assert confirmed.status_code == 200
    bound = [e for e in audit.events if str(e.event_type) == AuditEventType.AUTHENTICATOR_BOUND.value]
    assert len(bound) == 1 and bound[0].metadata == {"method": "totp"} and bound[0].subject_id == who.id
    assert secret not in str(bound[0])
