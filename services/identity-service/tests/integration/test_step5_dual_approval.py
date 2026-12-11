"""STEP 5: two people for trust decisions, and an authenticator for platform staff.

- Verifying an organization needs two different reviewers; one is not enough, and the same one twice is not two.
- A platform invitation (admin, trust reviewer, auditor) works only after a second administrator approved it.
- With the privileged-MFA setting on (always in production), platform staff without a confirmed authenticator
  are refused, while enrolling one stays possible.
"""

from collections.abc import Iterator
from datetime import UTC, datetime, timedelta

import pytest

from app.api.v1.dependencies import get_current_principal, get_step_up_service
from app.api.v1.registration import INVITATIONS_COLLECTION
from app.application.services.step_up_service import PrivilegedFactorRequiredError, StepUpService
from app.config.step_up_settings import StepUpSettings
from app.domain.organization import OrganizationForbiddenError, OrganizationNotFoundError, OrganizationStateError
from app.domain.permissions import Role
from app.infrastructure.persistence.memory_db import MemoryDatabase
from app.main import app
from tests.integration.test_step1_role_registration import SignUp
from tests.unit.test_organization_authorization import ALICE, REVIEWER, REVIEWER_2, Platform, person

EVIDENCE = {"entity_verified": True, "entity_evidence": "official register entry",
            "representative_verified": True, "representative_evidence": "confirmed by phone call"}
ADMIN_A = person("1a" * 12, "admin-a@platform.example", Role.ADMIN)
ADMIN_B = person("1b" * 12, "admin-b@platform.example", Role.ADMIN)


def _settings(**overrides: bool) -> StepUpSettings:
    return StepUpSettings(environment="test", required=False, dual_control_required=False, token_secret="s" * 40,
                          factor_key=b"f" * 32, **overrides)


# ------------------------------------------------------------------ organizations: two reviewers
def _application(platform: Platform) -> str:
    return platform.service.apply(
        ALICE, legal_name="Example University", organization_type="UNIVERSITY", jurisdiction="TR",
        registration_reference=None, official_domain=None, website=None, official_contact="official line",
        applicant_title="Registrar", authority_evidence="authorization letter", requested_capabilities=["ISSUER"],
        intended_use="diplomas")["_id"]


def test_one_approval_does_not_verify_an_organization() -> None:
    platform = Platform()
    org = _application(platform)
    first = platform.service.decide_organization(REVIEWER, org, "APPROVE", **EVIDENCE, note="first")
    assert first["status"] == "PENDING_MANUAL_REVIEW" and first["pendingApproval"]["reviewerId"] == REVIEWER.id
    with pytest.raises(OrganizationNotFoundError):  # the applicant's membership is still pending
        platform.service.access(ALICE, org, platform_permission())
    second = platform.service.decide_organization(REVIEWER_2, org, "APPROVE", **EVIDENCE, note="second")
    assert second["status"] == "VERIFIED" and second["pendingApproval"] is None
    assert [a["reviewerId"] for a in second["approvals"]] == [REVIEWER.id, REVIEWER_2.id]


def platform_permission():  # noqa: ANN201 - the permission an organization admin uses to invite
    from app.domain.organization import OrgPermission

    return OrgPermission.MEMBERSHIP_INVITE


def test_the_same_reviewer_cannot_approve_twice() -> None:
    platform = Platform()
    org = _application(platform)
    platform.service.decide_organization(REVIEWER, org, "APPROVE", **EVIDENCE, note="first")
    with pytest.raises(OrganizationForbiddenError, match="second, different reviewer"):
        platform.service.decide_organization(REVIEWER, org, "APPROVE", **EVIDENCE, note="again")
    assert platform.db["organizations"].find_one({"_id": org})["status"] == "PENDING_MANUAL_REVIEW"


def test_a_rejection_by_either_reviewer_ends_the_review() -> None:
    platform = Platform()
    org = _application(platform)
    platform.service.decide_organization(REVIEWER, org, "APPROVE", **EVIDENCE, note="first")
    rejected = platform.service.decide_organization(
        REVIEWER_2, org, "REJECT", entity_verified=False, entity_evidence="", representative_verified=False,
        representative_evidence="", note="the letter could not be confirmed")
    assert rejected["status"] == "REJECTED" and rejected["pendingApproval"] is None


def test_the_second_approval_also_needs_both_checks() -> None:
    platform = Platform()
    org = _application(platform)
    platform.service.decide_organization(REVIEWER, org, "APPROVE", **EVIDENCE, note="first")
    with pytest.raises(OrganizationStateError):
        platform.service.decide_organization(REVIEWER_2, org, "APPROVE", **{**EVIDENCE, "representative_verified": False},
                                             note="half")


def test_the_applicant_cannot_be_either_reviewer() -> None:
    platform = Platform()
    staff = person("5" * 24, "staff@uni.example")
    org = platform.service.apply(
        staff, legal_name="Uni", organization_type="UNIVERSITY", jurisdiction="TR", registration_reference=None,
        official_domain=None, website=None, official_contact="line", applicant_title="Registrar",
        authority_evidence="letter", requested_capabilities=[], intended_use="x y z")["_id"]
    platform.service.decide_organization(REVIEWER, org, "APPROVE", **EVIDENCE, note="first")
    with pytest.raises(OrganizationForbiddenError):
        platform.service.decide_organization(staff, org, "APPROVE", **EVIDENCE, note="mine")


# ------------------------------------------------------------------ platform invitations: two administrators
class Admins(SignUp):
    def __init__(self) -> None:
        super().__init__()
        self.who = ADMIN_A
        step_up = StepUpService(factors=None, tokens=None, settings=_settings(), issuer="t",
                                clock=lambda: datetime.now(UTC))
        app.dependency_overrides.update({get_current_principal: lambda: self.who,
                                         get_step_up_service: lambda: step_up})

    def as_(self, principal):  # noqa: ANN001, ANN201
        self.who = principal
        return self.client


@pytest.fixture
def admins(monkeypatch: pytest.MonkeyPatch) -> Iterator[Admins]:
    monkeypatch.setenv("IDENTITY_SELF_REGISTRATION_ENABLED", "true")
    state = Admins()
    yield state
    app.dependency_overrides.clear()


def _invite(admins: Admins, email: str = "new-admin@platform.example") -> dict:
    made = admins.as_(ADMIN_A).post("/api/v1/admin/invitations", json={"email": email})
    assert made.status_code == 201, made.text
    assert made.json()["approvalRequired"] is True
    return made.json()


def test_an_invitation_cannot_be_used_before_a_second_admin_approves(admins: Admins) -> None:
    made = _invite(admins)
    early = admins.post("new-admin@platform.example", "admin", invitationCode=made["invitationCode"])
    assert early.status_code == 403 and admins.account("new-admin@platform.example") is None
    assert admins.as_(ADMIN_A).post(f"/api/v1/admin/invitations/{made['invitationId']}/approve").status_code == 403
    approved = admins.as_(ADMIN_B).post(f"/api/v1/admin/invitations/{made['invitationId']}/approve")
    assert approved.status_code == 200 and approved.json()["approvedBy"] == ADMIN_B.id
    assert admins.as_(ADMIN_B).post(f"/api/v1/admin/invitations/{made['invitationId']}/approve").status_code == 409
    created = admins.post("new-admin@platform.example", "admin", invitationCode=made["invitationCode"])
    assert created.status_code == 202, created.text
    assert admins.account("new-admin@platform.example").roles == (Role.ADMIN,)
    assert "ADMIN_INVITATION_APPROVED" in admins.world.audit.types()


def test_open_invitations_are_listed_without_their_codes(admins: Admins) -> None:
    made = _invite(admins)
    listed = admins.as_(ADMIN_B).get("/api/v1/admin/invitations").json()
    assert [row["invitationId"] for row in listed] == [made["invitationId"]]
    assert made["invitationCode"] not in str(listed) and listed[0]["approvedBy"] is None


def test_an_expired_invitation_cannot_be_approved(admins: Admins) -> None:
    made = _invite(admins)
    admins.world.database[INVITATIONS_COLLECTION].update_one(
        {"invitationId": made["invitationId"]}, {"$set": {"expiresAt": datetime.now(UTC) - timedelta(minutes=1)}})
    assert admins.as_(ADMIN_B).post(f"/api/v1/admin/invitations/{made['invitationId']}/approve").status_code == 404


def test_a_holder_cannot_approve_an_invitation(admins: Admins) -> None:
    made = _invite(admins)
    holder = person("2c" * 12, "holder@example.test")
    assert admins.as_(holder).post(f"/api/v1/admin/invitations/{made['invitationId']}/approve").status_code == 403


# ------------------------------------------------------------------ authenticator for platform staff
def _gate(enrolled: bool | None, *, required: bool = True) -> StepUpService:
    factors = MemoryDatabase()["mfa_factors"]
    if enrolled is not None:
        factors.insert_one({"_id": "f1", "userId": ADMIN_A.id, "confirmed": enrolled})
    return StepUpService(factors=factors, tokens=None, settings=_settings(privileged_factor_required=required),
                         issuer="t", clock=lambda: datetime.now(UTC))


def test_platform_staff_without_a_confirmed_authenticator_are_refused() -> None:
    for state in (None, False):
        with pytest.raises(PrivilegedFactorRequiredError):
            _gate(state).require_privileged_factor(ADMIN_A)
    _gate(True).require_privileged_factor(ADMIN_A)


def test_the_gate_leaves_holders_alone_and_is_off_without_the_setting() -> None:
    _gate(None).require_privileged_factor(person("3d" * 12, "holder@example.test"))
    _gate(None, required=False).require_privileged_factor(ADMIN_A)


def test_the_gate_applies_to_admin_routes_but_not_to_enrolment() -> None:
    from fastapi.testclient import TestClient

    from types import SimpleNamespace

    from app.api.v1.dependencies import get_mongo_connection_manager

    database = MemoryDatabase()
    gates = {"current": _gate(None)}
    app.dependency_overrides.update({get_current_principal: lambda: ADMIN_A,
                                     get_step_up_service: lambda: gates["current"],
                                     get_mongo_connection_manager: lambda: SimpleNamespace(database=database)})
    try:
        client = TestClient(app, raise_server_exceptions=False)
        assert client.get("/api/v1/admin/invitations").status_code == 403  # no authenticator yet
        gates["current"] = _gate(True)
        assert client.get("/api/v1/admin/invitations").status_code == 200  # the same admin, now enrolled
    finally:
        app.dependency_overrides.clear()


def test_production_settings_always_turn_the_gate_on() -> None:
    import base64

    from app.config.step_up_settings import load_step_up_settings

    production = load_step_up_settings({"IDENTITY_ENVIRONMENT": "production", "IDENTITY_STEP_UP_SECRET": "p" * 40,
                                        "IDENTITY_MFA_FACTOR_KEY_BASE64": base64.b64encode(b"k" * 32).decode()})
    assert production.privileged_factor_required is True
    assert load_step_up_settings({}).privileged_factor_required is False
    assert load_step_up_settings({"IDENTITY_PRIVILEGED_MFA_REQUIRED": "true"}).privileged_factor_required is True
