"""STEP 1: choosing a role at sign-up grants nothing; issuer and verifier work comes only from organizations.

Through the HTTP routes, offline (in-memory stores, no database, no network):
- POST /auth/register refuses issuer and verifier and creates no account and no onboarding row;
- personal (holder) sign-up and invited platform-staff sign-up still work;
- the old one-administrator onboarding approval no longer exists;
- a global ``issuer`` or ``verifier`` account role alone signs, offers, revokes and verifies nothing, in
  development too, whatever IDENTITY_ORGANIZATION_AUTHORIZATION_ENFORCED says;
- an active membership in an active organization with an approved capability keeps working.
"""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from app.api.v1.dependencies import (
    get_audit_event_repository,
    get_auth_settings,
    get_email_verification_service,
    get_mongo_connection_manager,
    get_notification_dispatcher,
    get_password_hasher,
    get_security_notifier,
    get_sign_up_challenge_service,
    get_user_repository,
)
from app.api.v1.registration import INVITATIONS_COLLECTION
from app.application.services.security_notifications import InlineDispatcher
from app.application.services.sign_up_challenge_service import SignUpChallengeService, SignUpChallengeSettings
from app.config.organization_authorization_settings import organization_authorization_enforced
from app.domain.legal_documents import PRIVACY_NOTICE, TERMS_OF_USE
from app.domain.permissions import Role
from app.main import app
from tests.integration import test_organization_issuer_routes as issuing
from tests.integration import test_organization_verifier_routes as verifying
from tests.unit.test_organization_authorization import LEGACY_ISSUER
from tests.unit.test_p01_email_verification import PASSWORD, Hasher
from tests.unit.test_p01_email_verification import World as RegistrationWorld

REGISTER = "/api/v1/auth/register"
CODE = "invitation-code-" + "x" * 32


class SignUp:
    """The registration route wired to in-memory stores; e-mail confirmation off, as in development."""

    def __init__(self, *, challenge_required: bool = False) -> None:
        self.world = RegistrationWorld(required=False)
        self.challenges = SignUpChallengeService(
            settings=SignUpChallengeSettings(required=challenge_required, secret="t" * 40, max_number=2_000),
            used=self.world.database["sign_up_challenges_used"], clock=self.world.clock,
        )
        app.dependency_overrides.update({
            get_auth_settings: lambda: SimpleNamespace(environment="development", user_provider="mongodb"),
            get_user_repository: lambda: self.world.users,
            get_password_hasher: Hasher,
            get_mongo_connection_manager: lambda: SimpleNamespace(database=self.world.database),
            get_audit_event_repository: lambda: self.world.audit,
            get_email_verification_service: lambda: self.world.service,
            get_security_notifier: lambda: self.world.notifier,
            get_notification_dispatcher: InlineDispatcher,
            get_sign_up_challenge_service: lambda: self.challenges,
        })
        self.client = TestClient(app, raise_server_exceptions=False)

    def post(self, email: str, role: str, **extra: str):  # noqa: ANN201
        body = {"email": email, "displayName": "New Person", "password": PASSWORD, "role": role,
                "privacyNoticeVersion": PRIVACY_NOTICE.version, "termsVersion": TERMS_OF_USE.version,
                "acceptedTerms": True, **extra}
        return self.client.post(REGISTER, json=body)

    def account(self, email: str):  # noqa: ANN201
        return self.world.users.get_by_username(email)


@pytest.fixture
def signup(monkeypatch: pytest.MonkeyPatch) -> Iterator[SignUp]:
    monkeypatch.setenv("IDENTITY_SELF_REGISTRATION_ENABLED", "true")
    # The removed switch must not bring the old path back.
    monkeypatch.setenv("IDENTITY_LEGACY_ROLE_APPLICATIONS_ENABLED", "true")
    state = SignUp()
    yield state
    app.dependency_overrides.clear()


# ------------------------------------------------------------------ sign-up
@pytest.mark.parametrize("role", ["issuer", "verifier"])
def test_issuer_and_verifier_sign_up_is_refused_and_creates_nothing(signup: SignUp, role: str) -> None:
    email = f"{role}@example.test"
    refused = signup.post(email, role)
    assert refused.status_code == 422, refused.text
    # Not even with the old organization fields.
    with_org = signup.post(email, role, organization="Example University", purpose="Issue diplomas")
    assert with_org.status_code == 422, with_org.text
    assert signup.account(email) is None
    assert signup.world.database["onboarding_requests"].find_one({}) is None
    assert signup.world.audit.types() == []


@pytest.mark.parametrize("role", ["trust_reviewer", "platform_auditor", "ISSUER", "anything"])
def test_no_other_role_can_be_chosen_at_sign_up(signup: SignUp, role: str) -> None:
    assert signup.post("someone@example.test", role).status_code == 422
    assert signup.account("someone@example.test") is None


def test_holder_sign_up_creates_a_personal_account(signup: SignUp) -> None:
    created = signup.post("holder@example.test", "holder")
    assert created.status_code == 202, created.text
    account = signup.account("holder@example.test")
    assert account is not None and account.enabled is True and account.roles == (Role.HOLDER,)
    assert signup.world.audit.types() == ["ACCOUNT_REGISTERED"]


def test_sign_up_without_a_role_is_a_holder(signup: SignUp) -> None:
    body = {"email": "plain@example.test", "displayName": "Plain Person", "password": PASSWORD,
            "privacyNoticeVersion": PRIVACY_NOTICE.version, "termsVersion": TERMS_OF_USE.version, "acceptedTerms": True}
    assert signup.client.post(REGISTER, json=body).status_code == 202
    assert signup.account("plain@example.test").roles == (Role.HOLDER,)


def test_invited_administrator_sign_up_works(signup: SignUp) -> None:
    now = datetime.now(UTC)
    signup.world.database[INVITATIONS_COLLECTION].insert_one({
        "_id": sha256(CODE.encode()).hexdigest(), "email": "admin@platform.example", "invitedBy": "a" * 24,
        "expiresAt": now + timedelta(hours=24), "usedAt": None, "createdAt": now, "role": "admin",
        "approvedBy": "b" * 24})  # STEP 5: a second administrator approved it
    created = signup.post("admin@platform.example", "admin", invitationCode=CODE)
    assert created.status_code == 202, created.text
    account = signup.account("admin@platform.example")
    assert account is not None and account.enabled is True and account.roles == (Role.ADMIN,)
    # The invitation works once.
    again = signup.post("admin@platform.example", "admin", invitationCode=CODE)
    assert again.status_code == 403


def test_administrator_sign_up_without_a_valid_invitation_is_refused(signup: SignUp) -> None:
    assert signup.post("admin@platform.example", "admin", invitationCode="w" * 40).status_code == 403
    assert signup.account("admin@platform.example") is None


@pytest.mark.parametrize(("method", "path"), [
    ("get", "/api/v1/admin/onboarding"),
    ("post", "/api/v1/admin/onboarding/onb_abcdefghijklmnop/approve"),
    ("post", "/api/v1/admin/onboarding/onb_abcdefghijklmnop/reject"),
])
def test_the_one_administrator_onboarding_approval_is_gone(method: str, path: str) -> None:
    routes = {getattr(route, "path", "") for route in app.routes}
    assert not any("onboarding" in route for route in routes)
    client = TestClient(app, raise_server_exceptions=False)
    response = client.get(path) if method == "get" else client.post(path, json={"note": "approve"})
    assert response.status_code in {404, 405}


# ------------------------------------------------------------------ global roles grant nothing
def test_the_enforcement_switch_cannot_turn_organizations_off() -> None:
    for environment in ("development", "test", "production"):
        assert organization_authorization_enforced({
            "IDENTITY_ENVIRONMENT": environment, "IDENTITY_ORGANIZATION_AUTHORIZATION_ENFORCED": "false"}) is True
    assert organization_authorization_enforced({}) is True


@pytest.fixture
def issuing_world(monkeypatch: pytest.MonkeyPatch) -> Iterator[issuing.Enforced]:
    monkeypatch.setenv("IDENTITY_ENVIRONMENT", "development")
    monkeypatch.setenv("IDENTITY_ORGANIZATION_AUTHORIZATION_ENFORCED", "false")
    state = issuing.Enforced()
    yield state
    app.dependency_overrides.clear()


@pytest.fixture
def verifying_world(monkeypatch: pytest.MonkeyPatch) -> Iterator[verifying.Enforced]:
    monkeypatch.setenv("IDENTITY_ENVIRONMENT", "development")
    monkeypatch.setenv("IDENTITY_ORGANIZATION_AUTHORIZATION_ENFORCED", "false")
    state = verifying.Enforced()
    yield state
    app.dependency_overrides.clear()


def test_a_global_issuer_role_alone_signs_offers_and_revokes_nothing(issuing_world: issuing.Enforced) -> None:
    client = issuing_world.as_(LEGACY_ISSUER)  # global issuer role and a server-assigned issuer DID, no membership
    for path, body in (("/api/v1/credentials/sign", issuing.fresh()), ("/api/v1/oid4vci/offers", issuing.OFFER),
                       (f"/api/v1/credentials/{issuing.CREDENTIAL_ID}/revoke", {"reason": "Issued in error"})):
        response = client.post(path, json=body)
        assert response.status_code == 403, (path, response.text)
        assert issuing.code(response) == "ORGANIZATION_PERMISSION_DENIED"
    for path in ("/api/v1/credentials/issued", f"/api/v1/credentials/{issuing.CREDENTIAL_ID}/history"):
        assert client.get(path).status_code == 403, path
    listed = client.get("/api/v1/oid4vci/offers?as_issuer=true")
    assert listed.status_code == 403, listed.text


def test_a_global_verifier_role_alone_verifies_nothing(verifying_world: verifying.Enforced) -> None:
    client = verifying_world.as_(verifying.LEGACY_VERIFIER)
    for path, body in (("/api/v1/oid4vp/requests", verifying.REQUEST),
                       ("/api/v1/presentation-challenges", verifying.CHALLENGE)):
        response = client.post(path, json=body)
        assert response.status_code == 403, (path, response.text)
        assert verifying.code(response) == "ORGANIZATION_PERMISSION_DENIED"
    assert client.get("/api/v1/oid4vp/requests").status_code == 403


# ------------------------------------------------------------------ organizations keep working
def test_an_approved_issuing_membership_still_signs_and_offers(issuing_world: issuing.Enforced) -> None:
    signed = issuing_world.as_(issuing.BOB).post("/api/v1/credentials/sign", json=issuing.fresh())
    assert signed.status_code == 201, signed.text
    assert signed.json()["credential"]["issuer"] == issuing.UNI_DID
    assert issuing_world.as_(issuing.BOB).post("/api/v1/oid4vci/offers", json=issuing.OFFER).status_code == 201


def test_an_approved_verifying_membership_still_verifies(verifying_world: verifying.Enforced) -> None:
    made = verifying_world.as_(verifying.BOB).post("/api/v1/oid4vp/requests", json=verifying.REQUEST)
    assert made.status_code == 201, made.text
    challenge = verifying_world.as_(verifying.BOB).post("/api/v1/presentation-challenges", json=verifying.CHALLENGE)
    assert challenge.status_code == 201, challenge.text
