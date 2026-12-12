"""P-01: new accounts confirm their e-mail address before they can sign in (when required).

Covers the settings, the service (hashed single-use token, TTL, resend limit, no enumeration), the
registration path, the sign-in refusal and the HTTP endpoints. Existing accounts (no verification state)
are never affected.
"""

from __future__ import annotations

import threading
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.api.v1.dependencies import (
    get_audit_event_repository,
    get_authentication_service,
    get_email_verification_service,
    get_login_throttle,
    get_notification_dispatcher,
    get_security_notifier,
)
from app.api.v1.registration import RegisterRequest, register_account
from app.application.services.email_verification_service import EmailVerificationService
from app.application.services.security_notifications import InlineDispatcher, SecurityNotifier
from app.config.email_verification_settings import EmailVerificationSettings, load_email_verification_settings
from app.domain.exceptions import (
    EmailVerificationRateLimitedError,
    EmailVerificationTokenInvalidError,
    EmailVerificationUnavailableError,
)
from app.application.services.sign_up_challenge_service import SignUpChallengeService, SignUpChallengeSettings
from app.config.sign_up_protection_settings import SignUpProtectionSettings
from app.domain.legal_documents import PRIVACY_NOTICE, TERMS_OF_USE
from app.domain.persistence import DuplicateEntityError, PersistedUser
from app.infrastructure.auth.login_throttle import LoginThrottle, LoginThrottleSettings
from app.infrastructure.email.senders import MemoryEmailSender
from app.infrastructure.persistence.memory_db import MemoryCollection, MemoryDatabase
from app.main import app
from tests.unit.test_project_completion import HASHER, AuditRecorder, persisted, principal

ORIGIN = "https://ssi.example.test"
PASSWORD = "Long-Enough-Passphrase-2026!"


class Clock:
    def __init__(self) -> None:
        self.now = datetime(2026, 12, 8, 12, 0, tzinfo=UTC)

    def __call__(self) -> datetime:
        return self.now


class Users:
    def __init__(self, *users: PersistedUser) -> None:
        self.by_id = {user.id: user for user in users}

    def get_by_username(self, username: str) -> PersistedUser | None:
        return next((u for u in self.by_id.values() if u.username == username.strip().casefold()), None)

    def get_by_id(self, user_id: str) -> PersistedUser | None:
        return self.by_id.get(user_id)

    def add(self, user: PersistedUser) -> PersistedUser:
        if self.get_by_username(user.username):
            raise DuplicateEntityError("exists")
        self.by_id[user.id] = user
        return user


_HASH = HASHER.hash_password(PASSWORD)


class Hasher:
    def hash_password(self, password: str) -> str:
        return _HASH


class World:
    def __init__(self, *, required: bool = True, email_available: bool = True, users: Users | None = None) -> None:
        self.clock = Clock()
        self.users = users or Users()
        self.tokens = MemoryCollection(unique_fields=("tokenHash",))
        self.requests = MemoryCollection()
        self.state = MemoryCollection()
        self.sender = MemoryEmailSender()
        self.audit = AuditRecorder()
        self.service = EmailVerificationService(
            settings=EmailVerificationSettings(required=required, web_origin=ORIGIN),
            email_available=email_available, tokens=self.tokens, requests=self.requests, state=self.state,
            users=self.users, clock=self.clock,
        )
        self.notifier = SecurityNotifier(
            sender=self.sender, records=MemoryCollection(),
            find_username=lambda uid: (u.username if (u := self.users.get_by_id(uid)) else None), clock=self.clock,
        )
        self.database = MemoryDatabase()

    def register(self, email: str = "new.person@example.test", role: str = "holder"):
        return register_account(
            RegisterRequest(email=email, display_name="New Person", password=PASSWORD, role=role,
                            privacy_notice_version=PRIVACY_NOTICE.version, terms_version=TERMS_OF_USE.version,
                            accepted_terms=True),
            settings=SimpleNamespace(environment="development", user_provider="mongodb"),
            users=self.users, hasher=Hasher(), manager=SimpleNamespace(database=self.database),
            audit_events=self.audit, verification=self.service, notifier=self.notifier, dispatcher=InlineDispatcher(),
            challenges=SignUpChallengeService(settings=SignUpChallengeSettings(required=False), used=None,
                                              clock=self.clock),
            protection=SignUpProtectionSettings(challenge=SignUpChallengeSettings(required=False)),
        )

    def token(self) -> str:
        return self.sender.sent[-1].text.split("#token=", 1)[1].split()[0]


# --- settings ---------------------------------------------------------------------------------------------

def test_required_by_default_only_in_production_like_environments() -> None:
    assert load_email_verification_settings({"IDENTITY_ENVIRONMENT": "development"}).required is False
    assert load_email_verification_settings({}).required is False
    assert load_email_verification_settings({"IDENTITY_ENVIRONMENT": "production", "IDENTITY_WEB_ORIGIN": ORIGIN,
                                             "IDENTITY_EMAIL_CODE_SECRET": "c" * 32}).required is True
    assert load_email_verification_settings({"IDENTITY_ENVIRONMENT": "development",
                                             "IDENTITY_EMAIL_VERIFICATION_REQUIRED": "true"}).required is True


# --- registration and confirmation ------------------------------------------------------------------------

def test_registration_sends_a_link_and_stores_only_its_digest() -> None:
    world = World()
    answer = world.register()
    assert "confirm" in answer.message
    message = world.sender.sent[-1]
    assert message.to == "new.person@example.test" and f"{ORIGIN}/verify-email#token=" in message.text
    token = world.token()
    stored = world.tokens.documents[0]
    assert token not in str(stored) and len(stored["tokenHash"]) == 64
    assert stored["expiresAt"] - stored["createdAt"] == timedelta(hours=24)
    user = world.users.get_by_username("new.person@example.test")
    assert world.service.blocks_sign_in(user.id) is True
    assert "EMAIL_VERIFICATION_SENT" in world.audit.types()


def test_the_link_confirms_once_and_lifts_the_block() -> None:
    world = World()
    world.register()
    token = world.token()
    user = world.users.get_by_username("new.person@example.test")
    assert world.service.confirm(token) == user.id
    assert world.service.blocks_sign_in(user.id) is False
    assert world.service.status(user.id) == "VERIFIED"
    with pytest.raises(EmailVerificationTokenInvalidError):
        world.service.confirm(token)


def test_parallel_use_of_one_link_succeeds_once() -> None:
    world = World()
    world.register()
    token = world.token()
    results: list[str] = []
    barrier = threading.Barrier(10)

    def run() -> None:
        barrier.wait()
        try:
            world.service.confirm(token)
            results.append("ok")
        except EmailVerificationTokenInvalidError:
            results.append("refused")

    threads = [threading.Thread(target=run) for _ in range(10)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(10)
    assert results.count("ok") == 1 and results.count("refused") == 9


def test_an_expired_link_is_refused() -> None:
    world = World()
    world.register()
    token = world.token()
    world.clock.now += timedelta(hours=24, seconds=1)
    with pytest.raises(EmailVerificationTokenInvalidError):
        world.service.confirm(token)


@pytest.mark.parametrize("token", ["", "short", "x" * 200, "has spaces in it 0123456789012345678901"])
def test_malformed_tokens_are_refused(token: str) -> None:
    with pytest.raises(EmailVerificationTokenInvalidError):
        World().service.confirm(token)


def test_an_existing_address_gets_the_same_answer_and_no_mail() -> None:
    owner = persisted()
    world = World(users=Users(owner))
    new = world.register("someone.new@example.test")
    existing = world.register(owner.username)
    assert new.message == existing.message
    assert [m.to for m in world.sender.sent] == ["someone.new@example.test"]


def test_registration_refuses_when_verification_is_required_but_mail_cannot_be_sent() -> None:
    world = World(email_available=False)
    with pytest.raises(EmailVerificationUnavailableError):
        world.register()
    assert world.users.by_id == {}  # no account that could never be confirmed


def test_nothing_changes_when_verification_is_not_required() -> None:
    world = World(required=False)
    answer = world.register()
    assert answer.message.startswith("If this address can be registered, you can now sign in")
    assert world.sender.sent == [] and world.state.documents == []


def test_accounts_created_before_the_requirement_are_not_blocked() -> None:
    world = World(users=Users(persisted()))
    assert world.service.blocks_sign_in(persisted().id) is False
    assert world.service.status(persisted().id) == "NOT_REQUIRED"


# --- resend -----------------------------------------------------------------------------------------------

def test_resend_replaces_the_link_and_the_old_one_stops_working() -> None:
    world = World()
    world.register()
    first = world.token()
    world.clock.now += timedelta(seconds=61)  # past the one-minute resend cooldown
    pending = world.service.resend("new.person@example.test")
    assert pending is not None
    second = pending.link.split("#token=", 1)[1]
    with pytest.raises(EmailVerificationTokenInvalidError):
        world.service.confirm(first)
    world.service.confirm(second)


def test_resend_answers_none_for_unknown_verified_or_legacy_accounts() -> None:
    world = World(users=Users(persisted()))
    assert world.service.resend("nobody@example.test") is None
    assert world.service.resend(persisted().username) is None  # legacy account: nothing to confirm
    world.register()
    world.service.confirm(world.token())
    assert world.service.resend("new.person@example.test") is None  # already verified


def test_resend_is_limited_per_address_also_under_parallel_requests() -> None:
    world = World()
    barrier = threading.Barrier(12)
    outcomes: list[str] = []

    def run() -> None:
        barrier.wait()
        try:
            world.service.resend("Target@Example.test")
            outcomes.append("ok")
        except EmailVerificationRateLimitedError:
            outcomes.append("limited")

    threads = [threading.Thread(target=run) for _ in range(12)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(10)
    assert outcomes.count("ok") == 3 and outcomes.count("limited") == 9


# --- HTTP: sign-in refusal and endpoints ------------------------------------------------------------------

class FakeAuth:
    def __init__(self, user_id: str) -> None:
        self.user_id = user_id
        self.revoked: list[tuple[str, str]] = []

    def authenticate(self, *, username: str, password: str) -> Any:
        return SimpleNamespace(access_token="token-value", expires_in=900, principal=principal(self.user_id))

    def revoke_subject(self, subject: str, reason: str = "") -> None:
        self.revoked.append((subject, reason))


@pytest.fixture
def api_world():
    world = World()
    world.register()
    user = world.users.get_by_username("new.person@example.test")
    auth = FakeAuth(user.id)
    app.dependency_overrides.update({
        get_email_verification_service: lambda: world.service,
        get_security_notifier: lambda: world.notifier,
        get_notification_dispatcher: InlineDispatcher,
        get_audit_event_repository: lambda: world.audit,
        get_authentication_service: lambda: auth,
        get_login_throttle: lambda: LoginThrottle(LoginThrottleSettings(enabled=False)),
    })
    try:
        yield world, auth, user, TestClient(app)
    finally:
        app.dependency_overrides.clear()


def test_sign_in_is_refused_until_the_address_is_confirmed(api_world) -> None:
    world, auth, user, client = api_world
    body = {"username": user.username, "password": PASSWORD}
    refused = client.post("/api/v1/auth/token", json=body)
    assert refused.status_code == 403 and refused.json()["error"]["code"] == "EMAIL_NOT_VERIFIED"
    assert "token-value" not in refused.text
    assert auth.revoked == [(user.id, "email_not_verified")]
    assert "LOGIN_REFUSED_EMAIL_NOT_VERIFIED" in world.audit.types()

    assert client.post("/api/v1/auth/email-verification/confirm", json={"token": world.token()}).status_code == 204
    assert "EMAIL_VERIFIED" in world.audit.types()
    assert client.post("/api/v1/auth/token", json=body).status_code == 200


def test_endpoints_answer_alike_and_refuse_bad_links(api_world) -> None:
    world, _auth, _user, client = api_world
    policy = client.get("/api/v1/auth/email-verification").json()
    assert policy == {"required": True, "available": True}
    known = client.post("/api/v1/auth/email-verification/resend", json={"email": "new.person@example.test"})
    unknown = client.post("/api/v1/auth/email-verification/resend", json={"email": "nobody@example.test"})
    assert known.status_code == unknown.status_code == 202 and known.json() == unknown.json()
    bad = client.post("/api/v1/auth/email-verification/confirm", json={"token": "A" * 43})
    assert bad.status_code == 400 and bad.json()["error"]["code"] == "EMAIL_VERIFICATION_LINK_INVALID"


def test_the_message_holds_no_token_digest_and_the_audit_holds_no_link() -> None:
    world = World()
    world.register()
    digest = world.tokens.documents[0]["tokenHash"]
    assert digest not in world.sender.sent[-1].text
    assert all("token" not in str(getattr(event, "metadata", {})) for event in world.audit.events)
