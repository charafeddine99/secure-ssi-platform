"""Product completion (2026-11-28): e-mail adapter, security notices, password reset,
security-key management and the sign-in throttle's behaviour when its store fails.

Everything runs offline: in-memory collections, an in-memory e-mail sender and an
inline dispatcher instead of the background thread pool.
"""

import hashlib
import logging
import smtplib
import stat
from datetime import UTC, datetime, timedelta
from typing import Any

import jwt
import pytest
from fastapi.testclient import TestClient
from pymongo.errors import PyMongoError

from app.api.v1.dependencies import (
    get_account_security_state,
    get_audit_event_repository,
    get_authentication_service,
    get_current_principal,
    get_login_throttle,
    get_notification_dispatcher,
    get_password_reset_service,
    get_security_notifier,
    get_step_up_service,
    get_webauthn_service,
)
from app.application.ports.email_sender import EmailDeliveryError, OutgoingEmail
from app.application.services.password_reset_service import (
    AccountSecurityState,
    PasswordResetService,
    token_digest,
)
from app.application.services.security_notifications import (
    InlineDispatcher,
    NoticeKind,
    SecurityNotifier,
)
from app.application.services.step_up_service import (
    FACTOR_BINDING_ACTION,
    FACTOR_REMOVAL_ACTION,
    StepUpRequiredError,
    StepUpService,
)
from app.application.services.webauthn_service import (
    WebAuthnService,
    WebAuthnSettings,
    clean_key_name,
    credential_ref,
    key_kind,
)
from app.config.email_settings import EmailSettings, load_email_settings
from app.config.password_reset_settings import PasswordResetSettings, load_password_reset_settings
from app.config.step_up_settings import StepUpSettings
from app.domain.auth import AuthenticatedPrincipal
from app.domain.exceptions import FactorStateConflictError, LoginThrottleUnavailableError
from app.domain.permissions import Role
from app.domain.persistence import AuditEventType, PersistedUser
from app.infrastructure.auth import login_throttle as throttle_module
from app.infrastructure.auth.argon2_password_hasher import Argon2PasswordHasher
from app.infrastructure.auth.login_throttle import LoginThrottle, LoginThrottleSettings, login_key
from app.infrastructure.email.senders import (
    FileEmailSender,
    MemoryEmailSender,
    SmtpEmailSender,
    UnavailableEmailSender,
    build_message,
)
from app.infrastructure.persistence.memory_db import MemoryCollection
from app.main import app

T0 = datetime(2026, 11, 28, 10, 0, tzinfo=UTC)
SECRET = "s" * 40
HASHER = Argon2PasswordHasher()
OLD_PASSWORD = "Old-Prototype-Password-2026!"
NEW_PASSWORD = "Brand-New-Long-Passphrase-2026"
USER_ID = "a" * 24
OTHER_ID = "b" * 24
ADDRESS = "owner@example.test"


class Clock:
    # Starts at the real time: PyJWT checks step-up token expiry against the real clock.
    def __init__(self) -> None:
        self.value = datetime.now(UTC)

    def __call__(self) -> datetime:
        return self.value

    def advance(self, seconds: float) -> None:
        self.value += timedelta(seconds=seconds)


class AuditRecorder:
    def __init__(self) -> None:
        self.events: list[Any] = []

    def append(self, event: Any) -> Any:
        self.events.append(event)
        return event

    def types(self) -> list[str]:
        return [str(event.event_type) for event in self.events]


class FakeUsers:
    def __init__(self, *users: PersistedUser) -> None:
        self.by_id = {user.id: user for user in users}

    def get_by_username(self, username: str) -> PersistedUser | None:
        return next((u for u in self.by_id.values() if u.username == username.strip().casefold()), None)

    def get_by_id(self, user_id: str) -> PersistedUser | None:
        return self.by_id.get(user_id)

    def update(self, user: PersistedUser, *, expected_version: int) -> PersistedUser:
        assert self.by_id[user.id].version == expected_version
        from dataclasses import replace

        stored = replace(user, version=expected_version + 1)
        self.by_id[user.id] = stored
        return stored


class FakeAuthentication:
    def __init__(self) -> None:
        self.revoked: list[tuple[str, str]] = []

    def revoke_subject(self, subject: str, reason: str = "") -> None:
        self.revoked.append((subject, reason))


def persisted(user_id: str = USER_ID, username: str = ADDRESS, password: str = OLD_PASSWORD) -> PersistedUser:
    return PersistedUser(
        id=user_id, username=username, display_name="Owner", roles=(Role.HOLDER,), enabled=True,
        password_hash=HASHER.hash_password(password), created_at=T0, updated_at=T0,
    )


def principal(user_id: str = USER_ID, session: str = "session-1") -> AuthenticatedPrincipal:
    return AuthenticatedPrincipal(
        id=user_id, username=ADDRESS, display_name="Owner", roles=(Role.HOLDER,),
        permissions=(), authentication_source="test", session_id=session,
    )


def auth_service() -> Any:
    from app.application.services.authentication_service import AuthenticationService
    from app.config.auth_settings import AuthSettings
    from app.infrastructure.auth.jwt_access_token_service import JwtAccessTokenService
    from app.infrastructure.auth.local_synthetic_user_provider import LocalSyntheticUserProvider
    from app.infrastructure.auth.token_revocation import TokenRevocationStore

    settings = AuthSettings(
        enabled=True, jwt_issuer="test-secure-ssi-identity", jwt_audience="identity-service",
        access_token_lifetime_seconds=900, jwt_algorithm="HS256", jwt_secret="j" * 40,
        local_fixture_users_enabled=True, clock_skew_seconds=10, environment="test",
    )
    return AuthenticationService(
        user_provider=LocalSyntheticUserProvider.default(), password_hasher=HASHER,
        access_token_service=JwtAccessTokenService(settings), clock=lambda: T0,
        jti_generator=lambda: "jti-completion-tests", revocation_store=TokenRevocationStore(clock=lambda: T0),
    )


def step_up_service(clock: Clock, *, binding: bool = False) -> StepUpService:
    return StepUpService(
        factors=MemoryCollection(), tokens=MemoryCollection(),
        settings=StepUpSettings(
            environment="test", required=False, dual_control_required=False,
            token_secret=SECRET, factor_key=b"f" * 32, factor_binding_step_up_required=binding,
        ),
        issuer="secure-ssi-identity-service", clock=clock,
    )


# --- E-mail settings and adapters ---------------------------------------------------------------


def test_email_is_off_by_default_and_never_claims_delivery() -> None:
    assert load_email_settings({}).deliverable is False
    with pytest.raises(EmailDeliveryError) as raised:
        UnavailableEmailSender().send(OutgoingEmail(to=ADDRESS, subject="x", text="y"))
    assert raised.value.reason == "email_not_configured"


def test_email_settings_refuse_unsafe_production_choices() -> None:
    base = {"IDENTITY_EMAIL_ENABLED": "true", "IDENTITY_EMAIL_FROM_ADDRESS": "security@example.org"}
    from app.domain.persistence import PersistenceConfigurationError

    with pytest.raises(PersistenceConfigurationError):
        load_email_settings({**base, "IDENTITY_ENVIRONMENT": "production", "IDENTITY_EMAIL_PROVIDER": "file"})
    with pytest.raises(PersistenceConfigurationError):
        load_email_settings({**base, "IDENTITY_ENVIRONMENT": "production", "IDENTITY_SMTP_HOST": "smtp.example.org",
                             "IDENTITY_SMTP_SECURITY": "none"})
    with pytest.raises(PersistenceConfigurationError):
        load_email_settings({**base, "IDENTITY_SMTP_HOST": "smtp.example.org", "IDENTITY_SMTP_USERNAME": "u"})
    settings = load_email_settings({**base, "IDENTITY_SMTP_HOST": "smtp.example.org",
                                    "IDENTITY_SMTP_USERNAME": "u", "IDENTITY_SMTP_PASSWORD": "not-a-real-secret"})
    assert settings.deliverable and settings.smtp_security == "starttls"
    assert "not-a-real-secret" not in repr(settings)


class FakeSmtp:
    calls: list[str] = []
    fail: Exception | None = None

    def __init__(self, host: str, port: int, timeout: float, **_: Any) -> None:
        FakeSmtp.calls.append(f"connect {host}:{port}")

    def __enter__(self) -> "FakeSmtp":
        return self

    def __exit__(self, *_: Any) -> None:
        FakeSmtp.calls.append("quit")

    def starttls(self, context: Any) -> None:
        assert context.verify_mode is not None and context.check_hostname
        FakeSmtp.calls.append("starttls")

    def login(self, user: str, password: str) -> None:
        FakeSmtp.calls.append("login")
        if FakeSmtp.fail:
            raise FakeSmtp.fail

    def send_message(self, message: Any) -> dict[str, Any]:
        FakeSmtp.calls.append("send")
        return {}


def smtp_settings(**overrides: Any) -> EmailSettings:
    values = {"enabled": True, "provider": "smtp", "from_address": "security@example.org",
              "smtp_host": "smtp.example.org", "smtp_username": "u", "smtp_password": "p"}
    values.update(overrides)
    return EmailSettings(**values)


def test_smtp_sender_uses_starttls_then_login_then_send() -> None:
    FakeSmtp.calls, FakeSmtp.fail = [], None
    SmtpEmailSender(smtp_settings(), smtp_factory=FakeSmtp).send(OutgoingEmail(ADDRESS, "Subject", "Body"))
    assert FakeSmtp.calls == ["connect smtp.example.org:587", "starttls", "login", "send", "quit"]


@pytest.mark.parametrize(("error", "reason"), [
    (smtplib.SMTPAuthenticationError(535, b"no"), "smtp_authentication_failed"),
    (OSError("refused"), "smtp_unavailable"),
])
def test_smtp_failures_become_safe_reason_codes(error: Exception, reason: str) -> None:
    FakeSmtp.calls, FakeSmtp.fail = [], error
    with pytest.raises(EmailDeliveryError) as raised:
        SmtpEmailSender(smtp_settings(), smtp_factory=FakeSmtp).send(OutgoingEmail(ADDRESS, "S", "B"))
    assert raised.value.reason == reason
    FakeSmtp.fail = None


def test_header_injection_is_refused() -> None:
    with pytest.raises(EmailDeliveryError):
        build_message(OutgoingEmail("victim@example.test\r\nBcc: x@evil.test", "S", "B"), "a@example.org")
    with pytest.raises(EmailDeliveryError):
        build_message(OutgoingEmail(ADDRESS, "S\r\nBcc: x@evil.test", "B"), "a@example.org")


def test_file_sender_writes_a_private_message_file(tmp_path: Any) -> None:
    sender = FileEmailSender(EmailSettings(enabled=True, provider="file", from_address="dev@example.test",
                                           file_directory=str(tmp_path / "mail")))
    sender.send(OutgoingEmail(ADDRESS, "Reset", "link https://example.test/reset-password#token=abc"))
    files = list((tmp_path / "mail").glob("*.eml"))
    assert len(files) == 1
    assert stat.S_IMODE(files[0].stat().st_mode) == 0o600
    assert b"To: owner@example.test" in files[0].read_bytes()


# --- Security notices ---------------------------------------------------------------------------


def notifier(sender: Any, clock: Clock, *, records: MemoryCollection | None = None,
             names: dict[str, str] | None = None) -> SecurityNotifier:
    table = names if names is not None else {USER_ID: ADDRESS}
    return SecurityNotifier(sender=sender, records=records if records is not None else MemoryCollection(),
                            find_username=table.get, clock=clock)


def test_notice_is_sent_and_recorded_without_its_text() -> None:
    sender, records = MemoryEmailSender(), MemoryCollection()
    assert notifier(sender, Clock(), records=records).notify(USER_ID, NoticeKind.PASSWORD_CHANGED) == "sent"
    assert sender.sent[0].to == ADDRESS and "password" in sender.sent[0].subject.lower()
    record = records.find_one({"userId": USER_ID})
    assert record["status"] == "sent" and record["kind"] == "PASSWORD_CHANGED"
    assert "text" not in record and "link" not in record


def test_notice_failures_are_recorded_never_raised() -> None:
    records = MemoryCollection()
    status = notifier(MemoryEmailSender(fail_with="smtp_unavailable"), Clock(), records=records).notify(
        USER_ID, NoticeKind.SECURITY_KEY_ADDED)
    assert status == "failed"
    assert records.find_one({"userId": USER_ID})["reason"] == "smtp_unavailable"
    assert notifier(UnavailableEmailSender(), Clock()).notify(USER_ID, NoticeKind.TOTP_ADDED) == "not_sent"
    assert notifier(MemoryEmailSender(), Clock(), names={USER_ID: "not-an-address"}).notify(
        USER_ID, NoticeKind.TOTP_ADDED) == "not_sent"

    def explode(_user_id: str) -> str:
        raise RuntimeError("lookup broke")

    broken = SecurityNotifier(sender=MemoryEmailSender(), records=MemoryCollection(), find_username=explode,
                              clock=Clock())
    assert broken.notify(USER_ID, NoticeKind.PASSWORD_CHANGED) == "failed"


def test_suspicious_sign_in_notices_are_limited_per_cooldown() -> None:
    clock, sender, records = Clock(), MemoryEmailSender(), MemoryCollection()
    service = notifier(sender, clock, records=records)
    assert service.notify(USER_ID, NoticeKind.SUSPICIOUS_SIGN_IN) == "sent"
    clock.advance(60)
    assert service.notify(USER_ID, NoticeKind.SUSPICIOUS_SIGN_IN) == "suppressed"
    clock.advance(6 * 3600)
    assert service.notify(USER_ID, NoticeKind.SUSPICIOUS_SIGN_IN) == "sent"
    assert len(sender.sent) == 2


# --- Password reset -----------------------------------------------------------------------------


class ResetWorld:
    def __init__(self, *, enabled: bool = True, sender: Any | None = None) -> None:
        self.clock = Clock()
        self.users = FakeUsers(persisted(), persisted(OTHER_ID, "other@example.test"))
        self.tokens = MemoryCollection(unique_fields=("tokenHash",))
        self.requests = MemoryCollection()
        self.state = AccountSecurityState(MemoryCollection(), clock=self.clock, hold=timedelta(days=7))
        self.sender = sender if sender is not None else MemoryEmailSender()
        self.records = MemoryCollection()
        self.audit = AuditRecorder()
        self.auth = FakeAuthentication()
        self.throttle = LoginThrottle(LoginThrottleSettings(enabled=True, max_failures=3), clock=self.clock)
        self.service = PasswordResetService(
            settings=PasswordResetSettings(enabled=enabled, web_origin="https://ssi.example.test"),
            email_available=True, tokens=self.tokens, requests=self.requests, state=self.state,
            users=self.users, hasher=HASHER, clock=self.clock,
        )
        self.notifier = SecurityNotifier(
            sender=self.sender, records=self.records,
            find_username=lambda uid: (u.username if (u := self.users.get_by_id(uid)) else None), clock=self.clock,
        )

    def install(self) -> None:
        app.dependency_overrides.update({
            get_password_reset_service: lambda: self.service,
            get_security_notifier: lambda: self.notifier,
            get_notification_dispatcher: InlineDispatcher,
            get_audit_event_repository: lambda: self.audit,
            get_authentication_service: lambda: self.auth,
            get_login_throttle: lambda: self.throttle,
            get_account_security_state: lambda: self.state,
        })

    def link_token(self) -> str:
        text = self.sender.sent[-1].text
        return text.split("#token=", 1)[1].split()[0]


@pytest.fixture
def world():
    state = ResetWorld()
    state.install()
    with TestClient(app, raise_server_exceptions=False) as client:
        state.client = client
        yield state
    app.dependency_overrides.clear()


def ask(client: TestClient, address: str):
    return client.post("/api/v1/auth/password-reset/request", json={"email": address})


def confirm(client: TestClient, token: str, password: str = NEW_PASSWORD):
    return client.post("/api/v1/auth/password-reset/confirm", json={"token": token, "newPassword": password})


def test_reset_is_unavailable_until_enabled_with_working_email() -> None:
    state = ResetWorld(enabled=False)
    state.install()
    try:
        with TestClient(app, raise_server_exceptions=False) as client:
            assert client.get("/api/v1/auth/password-reset").json() == {"available": False}
            refused = ask(client, ADDRESS)
            assert refused.status_code == 503
            assert refused.json()["error"]["code"] == "PASSWORD_RESET_UNAVAILABLE"
    finally:
        app.dependency_overrides.clear()
    assert state.sender.sent == []


def test_reset_answer_is_the_same_for_known_and_unknown_addresses(world: ResetWorld) -> None:
    known = ask(world.client, ADDRESS)
    unknown = ask(world.client, "nobody@example.test")
    assert known.status_code == unknown.status_code == 202
    assert known.json() == unknown.json()
    assert len(world.sender.sent) == 1 and world.sender.sent[0].to == ADDRESS
    assert "#token=" in world.sender.sent[0].text  # fragment: never sent to a server


def test_only_a_digest_of_the_token_is_stored(world: ResetWorld) -> None:
    ask(world.client, ADDRESS)
    token = world.link_token()
    stored = world.tokens.find_one({"_id": USER_ID})
    assert stored["tokenHash"] == hashlib.sha256(token.encode()).hexdigest() == token_digest(token)
    assert token not in str(stored)
    assert token not in str([event.metadata for event in world.audit.events])


def test_reset_changes_the_password_ends_sessions_and_keeps_factors(world: ResetWorld) -> None:
    ask(world.client, ADDRESS)
    response = confirm(world.client, world.link_token())
    assert response.status_code == 204
    user = world.users.get_by_id(USER_ID)
    assert HASHER.verify_password(NEW_PASSWORD, user.password_hash)
    assert not HASHER.verify_password(OLD_PASSWORD, user.password_hash)
    assert (USER_ID, "password_reset") in world.auth.revoked
    assert AuditEventType.PASSWORD_RESET_COMPLETED.value in world.audit.types()
    assert world.sender.sent[-1].subject == "Your Secure SSI password was reset"
    assert world.state.factor_change_held(USER_ID) is True


def test_reset_link_works_once(world: ResetWorld) -> None:
    ask(world.client, ADDRESS)
    token = world.link_token()
    assert confirm(world.client, token).status_code == 204
    again = confirm(world.client, token, "Another-Long-Passphrase-2026")
    assert again.status_code == 400
    assert again.json()["error"]["code"] == "PASSWORD_RESET_LINK_INVALID"


def test_expired_and_invalid_links_are_refused(world: ResetWorld) -> None:
    ask(world.client, ADDRESS)
    token = world.link_token()
    world.clock.advance(1801)
    assert confirm(world.client, token).status_code == 400
    assert confirm(world.client, "A" * 43).status_code == 400
    assert confirm(world.client, "short").status_code == 422


def test_a_new_request_invalidates_the_previous_link(world: ResetWorld) -> None:
    ask(world.client, ADDRESS)
    first = world.link_token()
    ask(world.client, ADDRESS)
    second = world.link_token()
    assert first != second
    assert confirm(world.client, first).status_code == 400
    assert confirm(world.client, second).status_code == 204


def test_weak_password_does_not_burn_the_link(world: ResetWorld) -> None:
    ask(world.client, ADDRESS)
    token = world.link_token()
    weak = confirm(world.client, token, "owner@example.test-owner@example.test")
    assert weak.status_code == 422
    assert confirm(world.client, token).status_code == 204


def test_reset_requests_are_limited_per_address_alike(world: ResetWorld) -> None:
    for address in (ADDRESS, "nobody@example.test"):
        for _ in range(3):
            assert ask(world.client, address).status_code == 202
        limited = ask(world.client, address)
        assert limited.status_code == 429
        assert int(limited.headers["retry-after"]) > 0
        assert limited.json()["error"]["code"] == "PASSWORD_RESET_RATE_LIMITED"


def test_provider_failure_keeps_the_generic_answer_and_is_recorded() -> None:
    state = ResetWorld(sender=MemoryEmailSender(fail_with="smtp_unavailable"))
    state.install()
    try:
        with TestClient(app, raise_server_exceptions=False) as client:
            response = ask(client, ADDRESS)
    finally:
        app.dependency_overrides.clear()
    assert response.status_code == 202
    assert "will be sent" in response.json()["message"]  # a promise to try, never "was sent"
    assert state.records.find_one({"userId": USER_ID})["status"] == "failed"


def test_tokens_and_passwords_never_reach_the_logs(world: ResetWorld, caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG)
    ask(world.client, ADDRESS)
    token = world.link_token()
    confirm(world.client, token)
    logged = "\n".join(record.getMessage() for record in caplog.records)
    assert token not in logged and NEW_PASSWORD not in logged


def test_reset_clears_the_sign_in_throttle(world: ResetWorld) -> None:
    key = login_key(ADDRESS)
    for _ in range(3):
        world.throttle.record_failure(key)
    assert world.throttle.retry_after(key) is not None
    ask(world.client, ADDRESS)
    confirm(world.client, world.link_token())
    assert world.throttle.retry_after(key) is None


def test_reset_settings_validation() -> None:
    from app.domain.persistence import PersistenceConfigurationError

    with pytest.raises(PersistenceConfigurationError):
        load_password_reset_settings({"IDENTITY_PASSWORD_RESET_ENABLED": "true"})
    with pytest.raises(PersistenceConfigurationError):
        load_password_reset_settings({"IDENTITY_ENVIRONMENT": "production", "IDENTITY_WEB_ORIGIN": "http://x.example"})
    fallback = load_password_reset_settings({"IDENTITY_PASSWORD_RESET_ENABLED": "true",
                                            "IDENTITY_WEBAUTHN_ORIGIN": "http://localhost:3000"})
    assert fallback.enabled and fallback.web_origin == "http://localhost:3000"


# --- After a reset, a new factor needs an existing one ------------------------------------------


class FakeWebAuthn:
    configured = True

    def __init__(self, enrolled: bool) -> None:
        self._enrolled = enrolled

    def enrolled(self, user_id: str) -> bool:
        return self._enrolled

    def registration_options(self, who: AuthenticatedPrincipal) -> dict[str, Any]:
        return {"challenge": "c"}


def test_after_reset_adding_a_key_needs_an_existing_factor_even_with_binding_off() -> None:
    from app.infrastructure.auth.local_synthetic_user_provider import LocalSyntheticUserProvider

    record = LocalSyntheticUserProvider.default().find_by_username("holder@example.test")
    who = AuthenticatedPrincipal(
        id=record.user.id, username=record.user.username, display_name="Holder", roles=record.user.roles,
        permissions=(), authentication_source="test", session_id="session-1",
    )
    clock = Clock()
    state = AccountSecurityState(MemoryCollection(), clock=clock, hold=timedelta(days=7))
    service = step_up_service(clock, binding=False)
    app.dependency_overrides.update({
        get_current_principal: lambda: who,
        get_step_up_service: lambda: service,
        get_webauthn_service: lambda: FakeWebAuthn(enrolled=True),
        get_account_security_state: lambda: state,
        get_authentication_service: auth_service,
    })
    try:
        with TestClient(app, raise_server_exceptions=False) as client:
            body = {"password": "Holder-Prototype-2026!"}
            assert client.post("/api/v1/auth/webauthn/register/options", json=body).status_code == 200
            state.mark_password_reset(who.id, clock())
            assert client.get("/api/v1/auth/mfa").json()["factorBindingStepUpRequired"] is True
            assert client.post("/api/v1/auth/webauthn/register/options", json=body).status_code == 403
            token, _ = service.mint_token(who, action=FACTOR_BINDING_ACTION, resource=who.id, method="webauthn")
            approved = client.post("/api/v1/auth/webauthn/register/options", json=body,
                                   headers={"X-Step-Up-Token": token})
            assert approved.status_code == 200
            clock.advance(8 * 86400)  # the hold ends
            assert client.post("/api/v1/auth/webauthn/register/options", json=body).status_code == 200
    finally:
        app.dependency_overrides.clear()


# --- Security-key management ----------------------------------------------------------------------


def stored_key(credential_id: str, user_id: str, **extra: Any) -> dict[str, Any]:
    return {"_id": credential_id, "userId": user_id, "publicKey": "pk", "signCount": 0, "createdAt": T0, **extra}


class KeyWorld:
    def __init__(self, keys: list[dict[str, Any]], *, totp: bool = False) -> None:
        self.clock = Clock()
        self.credentials = MemoryCollection()
        for key in keys:
            self.credentials.insert_one(key)
        self.locks = MemoryCollection()
        self.step_up = step_up_service(self.clock)
        if totp:
            self.step_up._factors.insert_one({"_id": USER_ID, "userId": USER_ID, "confirmed": True, "version": 1})
        self.webauthn = WebAuthnService(
            credentials=self.credentials, challenges=MemoryCollection(),
            settings=WebAuthnSettings(rp_id="example.test", origin="https://example.test"),
            step_up=self.step_up, clock=self.clock, factor_locks=self.locks,
        )
        self.audit = AuditRecorder()
        self.sender = MemoryEmailSender()
        self.notifier = notifier(self.sender, self.clock)
        self.who = principal()

    def install(self) -> None:
        app.dependency_overrides.update({
            get_current_principal: lambda: self.who,
            get_step_up_service: lambda: self.step_up,
            get_webauthn_service: lambda: self.webauthn,
            get_audit_event_repository: lambda: self.audit,
            get_security_notifier: lambda: self.notifier,
            get_notification_dispatcher: InlineDispatcher,
        })

    def token(self, ref: str, action: str = FACTOR_REMOVAL_ACTION) -> str:
        return self.step_up.mint_token(self.who, action=action, resource=ref, method="otp")[0]


@pytest.fixture
def keys():
    world = KeyWorld([
        stored_key("cred-A", USER_ID, name="Laptop", transports=["internal"]),
        stored_key("cred-B", USER_ID, name="Blue key", transports=["usb"]),
        stored_key("cred-X", OTHER_ID, name="Someone else's"),
    ])
    world.install()
    with TestClient(app, raise_server_exceptions=False) as client:
        world.client = client
        yield world
    app.dependency_overrides.clear()


def remove(world: KeyWorld, ref: str, token: str | None):
    headers = {"X-Step-Up-Token": token} if token else {}
    return world.client.delete(f"/api/v1/auth/webauthn/credentials/{ref}", headers=headers)


def test_owner_sees_only_their_own_keys_and_no_secret_data(keys: KeyWorld) -> None:
    body = keys.client.get("/api/v1/auth/webauthn/credentials").json()
    assert [item["name"] for item in body["items"]] == ["Laptop", "Blue key"]
    assert {item["kind"] for item in body["items"]} == {"device_passkey", "security_key"}
    text = str(body)
    assert "cred-A" not in text and "pk" not in text and "Someone else" not in text
    assert set(body["items"][0]) == {"id", "name", "kind", "createdAt", "lastUsedAt"}


def test_rename_is_limited_to_the_owner(keys: KeyWorld) -> None:
    mine = credential_ref("cred-A")
    renamed = keys.client.patch(f"/api/v1/auth/webauthn/credentials/{mine}", json={"name": "  Work\tlaptop\n "})
    assert renamed.status_code == 200 and renamed.json()["name"] == "Work laptop"
    theirs = credential_ref("cred-X")
    refused = keys.client.patch(f"/api/v1/auth/webauthn/credentials/{theirs}", json={"name": "mine now"})
    assert refused.status_code == 404
    assert keys.credentials.find_one({"_id": "cred-X"})["name"] == "Someone else's"


def test_removal_needs_a_removal_token_for_that_key(keys: KeyWorld) -> None:
    ref_a, ref_b = credential_ref("cred-A"), credential_ref("cred-B")
    assert remove(keys, ref_a, None).status_code == 403
    assert remove(keys, ref_a, keys.token(ref_a, FACTOR_BINDING_ACTION)).status_code == 403  # wrong action
    assert remove(keys, ref_a, keys.token(ref_b)).status_code == 403  # minted for another key
    keys.clock.value = datetime.now(UTC) - timedelta(hours=1)
    expired = keys.token(ref_a)  # minted an hour ago, lived 120 s
    keys.clock.value = datetime.now(UTC)
    assert remove(keys, ref_a, expired).status_code == 403
    assert keys.credentials.count_documents({"userId": USER_ID}) == 2  # nothing removed by any of these
    assert remove(keys, ref_a, keys.token(ref_a)).status_code == 204
    assert keys.credentials.find_one({"_id": "cred-A"}) is None
    assert keys.audit.types() == [AuditEventType.AUTHENTICATOR_UNBOUND.value]
    assert keys.audit.events[0].metadata == {"method": "webauthn"}
    assert keys.sender.sent[-1].subject.startswith("A security key was removed")


def test_another_users_key_cannot_be_removed(keys: KeyWorld) -> None:
    theirs = credential_ref("cred-X")
    response = remove(keys, theirs, keys.token(theirs))
    assert response.status_code == 404
    assert keys.credentials.find_one({"_id": "cred-X"}) is not None


def test_removal_token_is_single_use() -> None:
    clock = Clock()
    service = step_up_service(clock)
    who = principal()
    token, _ = service.mint_token(who, action=FACTOR_REMOVAL_ACTION, resource="r" * 32, method="otp")
    service.require_for_factor_removal(who, token, resource="r" * 32)
    with pytest.raises(StepUpRequiredError):
        service.require_for_factor_removal(who, token, resource="r" * 32)


def test_the_last_factor_cannot_be_removed() -> None:
    world = KeyWorld([stored_key("cred-A", USER_ID)])
    world.install()
    try:
        with TestClient(app, raise_server_exceptions=False) as client:
            world.client = client
            ref = credential_ref("cred-A")
            refused = remove(world, ref, world.token(ref))
            assert refused.status_code == 409
            assert refused.json()["error"]["code"] == "LAST_AUTHENTICATOR"
            assert world.credentials.find_one({"_id": "cred-A"}) is not None
    finally:
        app.dependency_overrides.clear()


def test_a_key_can_go_when_an_authenticator_app_remains() -> None:
    world = KeyWorld([stored_key("cred-A", USER_ID)], totp=True)
    world.install()
    try:
        with TestClient(app, raise_server_exceptions=False) as client:
            world.client = client
            ref = credential_ref("cred-A")
            assert remove(world, ref, world.token(ref)).status_code == 204
    finally:
        app.dependency_overrides.clear()


def test_two_concurrent_removals_cannot_take_the_last_factors() -> None:
    world = KeyWorld([stored_key("cred-A", USER_ID), stored_key("cred-B", USER_ID)])
    service, who = world.webauthn, world.who

    def racing_removal_of_b() -> None:
        # Runs inside removal A's step-up check: removal B passes every check first and finishes.
        service.remove_credential(who, credential_ref("cred-B"), totp_enrolled=False, step_up_check=lambda: None)

    with pytest.raises(FactorStateConflictError):
        service.remove_credential(who, credential_ref("cred-A"), totp_enrolled=False,
                                  step_up_check=racing_removal_of_b)
    assert [doc["_id"] for doc in world.credentials.find({"userId": USER_ID})] == ["cred-A"]


def test_key_names_and_kinds() -> None:
    assert clean_key_name("  a\x00b \n c  ") == "a b c"
    assert clean_key_name("") == "Security key"
    assert len(clean_key_name("x" * 200)) == 64
    assert key_kind({"backedUp": True}) == "synced_passkey"
    assert key_kind({"transports": ["usb"]}) == "security_key"
    assert key_kind({}) == "authenticator"


def test_key_management_never_touches_wallet_keys(keys: KeyWorld) -> None:
    from app.api.v1.dependencies import get_mongo_connection_manager

    database = get_mongo_connection_manager().database
    before = {name: list(database[name].find({})) for name in ("holder_wallets", "managed_keys")}
    ref = credential_ref("cred-A")
    assert remove(keys, ref, keys.token(ref)).status_code == 204
    after = {name: list(database[name].find({})) for name in ("holder_wallets", "managed_keys")}
    assert before == after


# --- Sign-in throttle when its store fails --------------------------------------------------------


class BrokenCollection:
    def __init__(self) -> None:
        self.broken = True
        self.inner = MemoryCollection()

    def _check(self) -> None:
        if self.broken:
            raise PyMongoError("store down")

    def find_one(self, *args: Any, **kwargs: Any) -> Any:
        self._check()
        return self.inner.find_one(*args, **kwargs)

    def update_one(self, *args: Any, **kwargs: Any) -> Any:
        self._check()
        return self.inner.update_one(*args, **kwargs)

    def find_one_and_update(self, *args: Any, **kwargs: Any) -> Any:
        self._check()
        return self.inner.find_one_and_update(*args, **kwargs)

    def insert_one(self, *args: Any, **kwargs: Any) -> Any:
        self._check()
        return self.inner.insert_one(*args, **kwargs)

    def create_indexes(self, indexes: Any) -> Any:
        self._check()
        return self.inner.create_indexes(indexes)


def broken_throttle(mode: str, collection: BrokenCollection, clock: Clock) -> LoginThrottle:
    settings = LoginThrottleSettings(enabled=True, max_failures=3, base_delay_seconds=30, max_delay_seconds=120,
                                     store_failure_mode=mode)
    return LoginThrottle(settings, collection=collection, clock=clock)


def test_memory_mode_keeps_throttling_and_reports_the_outage(caplog: pytest.LogCaptureFixture) -> None:
    throttle_module._fallback.clear()
    throttle_module._last_alert = 0.0
    caplog.set_level(logging.CRITICAL, logger=throttle_module.__name__)
    clock, store = Clock(), BrokenCollection()
    limiter = broken_throttle("memory", store, clock)
    before = throttle_module.store_failure_count()
    for _ in range(3):
        limiter.record_failure("login:outage")
    assert limiter.retry_after("login:outage") == 30
    assert throttle_module.store_failure_count() > before
    assert any("store unavailable" in record.getMessage() for record in caplog.records)
    store.broken = False  # the store is back: a block from the outage is still honoured
    assert limiter.retry_after("login:outage") == 30
    limiter.record_success("login:outage")
    assert limiter.retry_after("login:outage") is None


def test_closed_mode_refuses_sign_in_with_503() -> None:
    throttle_module._fallback.clear()
    limiter = broken_throttle("closed", BrokenCollection(), Clock())
    with pytest.raises(LoginThrottleUnavailableError):
        limiter.retry_after("login:k")
    app.dependency_overrides[get_login_throttle] = lambda: limiter
    try:
        with TestClient(app, raise_server_exceptions=False) as client:
            response = client.post("/api/v1/auth/token",
                                   json={"username": "holder@example.test", "password": "Holder-Prototype-2026!"})
    finally:
        app.dependency_overrides.clear()
    assert response.status_code == 503
    assert response.headers["retry-after"] == "30"
    assert response.json()["error"]["code"] == "SIGN_IN_TEMPORARILY_UNAVAILABLE"


def test_store_failure_mode_setting() -> None:
    assert throttle_module.load_login_throttle_settings({}).store_failure_mode == "memory"
    assert throttle_module.load_login_throttle_settings(
        {"IDENTITY_LOGIN_THROTTLE_STORE_FAILURE_MODE": "closed"}).store_failure_mode == "closed"
    with pytest.raises(ValueError):
        throttle_module.load_login_throttle_settings({"IDENTITY_LOGIN_THROTTLE_STORE_FAILURE_MODE": "open"})


def test_throttle_block_sends_one_suspicious_sign_in_notice() -> None:
    service = auth_service()
    holder = service.user_provider.find_by_username("holder@example.test")
    sender, records = MemoryEmailSender(), MemoryCollection()
    clock = Clock()
    notices = SecurityNotifier(sender=sender, records=records,
                               find_username=lambda uid: "holder@example.test" if uid == holder.user.id else None,
                               clock=clock)
    limiter = LoginThrottle(LoginThrottleSettings(enabled=True, max_failures=3), clock=clock)
    app.dependency_overrides.update({
        get_authentication_service: lambda: service,
        get_login_throttle: lambda: limiter,
        get_security_notifier: lambda: notices,
        get_notification_dispatcher: InlineDispatcher,
        get_audit_event_repository: AuditRecorder,
    })
    try:
        with TestClient(app, raise_server_exceptions=False) as client:
            for _ in range(3):
                client.post("/api/v1/auth/token", json={"username": "holder@example.test", "password": "wrong"})
            for _ in range(3):  # unknown account: same answers, no e-mail
                client.post("/api/v1/auth/token", json={"username": "ghost@example.test", "password": "wrong"})
    finally:
        app.dependency_overrides.clear()
    assert [message.subject for message in sender.sent] == ["Many failed sign-ins on your Secure SSI account"]


# --- Recovery notices from the recovery service ---------------------------------------------------


def test_recovery_service_can_ask_for_a_recovery_notice() -> None:
    from app.api.internal import recovery as internal
    from app.config.recovery_grant_settings import load_recovery_grant_settings

    settings = load_recovery_grant_settings()
    now = int(datetime.now(UTC).timestamp())

    def grant(scope: str) -> str:
        return jwt.encode({
            "iss": settings.issuer, "sub": USER_ID, "aud": settings.audience, "iat": now, "nbf": now,
            "exp": now + 60, "jti": f"jti-{scope}", "scope": scope, "wallet_id": "wallet_" + "w" * 20,
            "request_id": "recovery_request_1",
        }, settings.secret, algorithm="HS256")

    sender = MemoryEmailSender()
    app.dependency_overrides.update({
        get_security_notifier: lambda: notifier(sender, Clock()),
        get_notification_dispatcher: InlineDispatcher,
    })
    body = {"event": "RECOVERY_REQUESTED", "walletId": "wallet_" + "w" * 20, "requestId": "recovery_request_1"}
    try:
        with TestClient(app, raise_server_exceptions=False) as client:
            ok = client.post("/internal/v1/recovery/notifications", json=body,
                             headers={"Authorization": f"Bearer {grant('account:notify')}"})
            wrong = client.post("/internal/v1/recovery/notifications", json=body,
                                headers={"Authorization": f"Bearer {grant('session:read')}"})
    finally:
        app.dependency_overrides.clear()
    assert internal.router is not None
    assert ok.status_code == 202 and wrong.status_code == 401
    assert [message.subject for message in sender.sent] == ["A wallet recovery was started on your Secure SSI account"]
