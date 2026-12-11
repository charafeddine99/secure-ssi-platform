"""STEP 2: the organization verification lifecycle, Verification Records, expiry and the prepared migration.

Offline and in-memory. The lifecycle moves only along ``domain.organization.TRANSITIONS``; these tests try the
allowed moves, refuse the others, and check that an expired verification takes away issuing and registry trust.
"""

from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.api.v1.dependencies import get_current_principal, get_step_up_service
from app.api.v1.organizations import get_organization_service
from app.application.services import organization_service as module
from app.application.services.organization_service import (
    CAPABILITIES,
    MEMBERSHIPS,
    ORGANIZATIONS,
    VERIFICATION_RECORDS,
    OrganizationService,
)
from app.application.services.step_up_service import StepUpService
from app.config.organization_verification_settings import organization_verification_validity
from app.config.step_up_settings import StepUpSettings
from app.domain.auth import AuthenticatedPrincipal
from app.domain.organization import (
    TRANSITIONS,
    OrganizationNotFoundError,
    OrganizationStateError,
    OrganizationStatus,
    OrgPermission,
    can_transition,
    organization_status,
)
from app.domain.permissions import Role, permissions_for_roles
from app.domain.persistence import PersistenceConfigurationError
from app.infrastructure.persistence.memory_db import MemoryDatabase
from app.main import app
from app.tools import organization_lifecycle_migration as migration
from tests.support.capability_evidence import APPROVAL, authorizations

S = OrganizationStatus
UNI_DID = "did:web:uni.example"


def person(user_id: str, email: str, *roles: Role) -> AuthenticatedPrincipal:
    roles = roles or (Role.HOLDER,)
    return AuthenticatedPrincipal(id=user_id, username=email, display_name=email, roles=roles,
                                  permissions=permissions_for_roles(roles), authentication_source="test",
                                  session_id=f"s-{user_id}")


ALICE = person("a" * 24, "alice@uni.example")
BOB = person("b" * 24, "bob@uni.example")
MALLORY = person("e" * 24, "mallory@elsewhere.example")
REVIEWER = person("d" * 24, "reviewer@platform.example", Role.ADMIN)
REVIEWER_2 = person("9" * 24, "second-reviewer@platform.example", Role.ADMIN)  # STEP 5: two approvals
EVIDENCE = {"entity_verified": True, "entity_evidence": "official register entry",
            "representative_verified": True, "representative_evidence": "confirmed by phone call"}


class Clock:
    def __init__(self) -> None:
        self.value = datetime.now(UTC)

    def __call__(self) -> datetime:
        return self.value


class TrustHook:
    """Records what the registry bridge would be told."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, str]] = []

    def __call__(self, capability: dict[str, Any], organization: dict[str, Any], actor_id: str) -> str:
        self.calls.append((capability["_id"], organization["status"]))
        return "OK"


class Platform:
    def __init__(self) -> None:
        module._indexes_ready = False
        self.db = MemoryDatabase()
        self.clock = Clock()
        self.hook = TrustHook()
        self.events: list[dict[str, str]] = []
        self.service = OrganizationService(self.db, clock=self.clock, production=False,
                                           record=lambda kind, subject, actor, meta: self.events.append(meta),
                                           verification_validity=timedelta(days=365), trust_hook=self.hook)

    def apply(self, applicant: AuthenticatedPrincipal = ALICE, *, submit: bool = True) -> dict[str, Any]:
        return self.service.apply(
            applicant, legal_name="Example University", organization_type="UNIVERSITY", jurisdiction="TR",
            registration_reference=None, official_domain="uni.example", website=None,
            official_contact="official line", applicant_title="Registrar", authority_evidence="authorization letter",
            requested_capabilities=["ISSUER"], intended_use="diplomas", submit=submit)

    def verified(self, *, issuer: bool = True) -> str:
        org = self.apply()["_id"]
        self.service.decide_organization(REVIEWER, org, "APPROVE", **EVIDENCE, note="ok", trust_hook=self.hook)
        self.service.decide_organization(REVIEWER_2, org, "APPROVE", **EVIDENCE, note="ok", trust_hook=self.hook)
        if issuer:
            cap = self.service.request_capability(ALICE, org, "ISSUER", credential_types=["UniversityDegree"],
                                                  purpose="diplomas", issuer_did=UNI_DID, authorizations=authorizations(["UniversityDegree"]))["_id"]
            self.service.decide_capability(REVIEWER, cap, "APPROVE", "ok", trust_hook=self.hook, **APPROVAL)
        return org

    def status(self, org: str) -> str:
        return self.db[ORGANIZATIONS].find_one({"_id": org})["status"]

    def records(self, org: str) -> list[dict[str, Any]]:
        return self.service.verification_records(org)


@pytest.fixture
def platform() -> Platform:
    return Platform()


# ------------------------------------------------------------------ the transition table
def test_rejected_and_revoked_are_final_and_nothing_skips_review() -> None:
    assert TRANSITIONS[S.REJECTED] == frozenset() and TRANSITIONS[S.REVOKED] == frozenset()
    for start in S:
        if start is not S.PENDING_MANUAL_REVIEW and start is not S.SUSPENDED:
            assert not can_transition(start, S.VERIFIED), f"{start} must not reach VERIFIED directly"
    assert not can_transition(S.EXPIRED, S.VERIFIED)  # an expired one is verified again, not reinstated
    assert not can_transition(S.DRAFT, S.PENDING_MANUAL_REVIEW)
    assert organization_status("ACTIVE") is S.VERIFIED  # legacy stored value keeps working


# ------------------------------------------------------------------ draft, submit, automated step
def test_submitting_runs_the_automated_step_and_waits_for_a_reviewer(platform: Platform) -> None:
    org = platform.apply()
    assert org["status"] == "PENDING_MANUAL_REVIEW"
    moves = [h["status"] for h in org["history"]]
    assert moves == ["DRAFT", "SUBMITTED", "PENDING_VERIFICATION", "PENDING_MANUAL_REVIEW"]
    (record,) = platform.records(org["_id"])
    assert record["method"] == "AUTOMATED" and record["outcome"] == "UNAVAILABLE" and record["validUntil"] is None


def test_a_draft_can_be_changed_by_its_applicant_only_then_submitted(platform: Platform) -> None:
    org = platform.apply(submit=False)
    assert org["status"] == "DRAFT" and platform.records(org["_id"]) == []
    with pytest.raises(OrganizationNotFoundError):
        platform.service.update_draft(MALLORY, org["_id"], legal_name="Hijacked")
    changed = platform.service.update_draft(ALICE, org["_id"], legal_name="Example Technical University")
    assert changed["legalName"] == "Example Technical University"
    with pytest.raises(OrganizationNotFoundError):
        platform.service.submit(MALLORY, org["_id"])
    assert platform.service.submit(ALICE, org["_id"])["status"] == "PENDING_MANUAL_REVIEW"
    with pytest.raises(OrganizationStateError):  # no longer a draft
        platform.service.update_draft(ALICE, org["_id"], legal_name="Changed after submit")
    with pytest.raises(OrganizationStateError):
        platform.service.submit(ALICE, org["_id"])


def test_a_draft_cannot_be_approved(platform: Platform) -> None:
    org = platform.apply(submit=False)["_id"]
    with pytest.raises(OrganizationStateError):
        platform.service.decide_organization(REVIEWER, org, "APPROVE", **EVIDENCE, note="ok")
    assert platform.status(org) == "DRAFT"


def test_a_pending_organization_gives_no_power(platform: Platform) -> None:
    org = platform.apply()["_id"]
    with pytest.raises(OrganizationNotFoundError):  # the membership is still PENDING
        platform.service.access(ALICE, org, OrgPermission.MEMBERSHIP_INVITE)


# ------------------------------------------------------------------ manual review and records
def test_approval_writes_a_verification_record_and_an_expiry(platform: Platform) -> None:
    org = platform.verified(issuer=False)
    stored = platform.db[ORGANIZATIONS].find_one({"_id": org})
    assert stored["status"] == "VERIFIED"
    automated, first, manual = platform.records(org)
    assert first["outcome"] == "FIRST_APPROVAL" and first["actor"] == REVIEWER.id  # STEP 5
    assert manual["method"] == "MANUAL_REVIEW" and manual["outcome"] == "VERIFIED" and manual["actor"] == REVIEWER_2.id
    assert manual["evidence"]["approvedBy"] == [REVIEWER.id, REVIEWER_2.id]
    assert manual["evidence"]["entityEvidence"] == "official register entry"
    assert stored["verification"]["recordId"] == manual["_id"]
    assert stored["verification"]["validUntil"] == platform.clock.value + timedelta(days=365)


def test_rejection_is_recorded_and_final(platform: Platform) -> None:
    org = platform.apply()["_id"]
    platform.service.decide_organization(REVIEWER, org, "REJECT", entity_verified=False, entity_evidence="",
                                         representative_verified=False, representative_evidence="",
                                         note="not found in the official register")
    assert platform.status(org) == "REJECTED"
    assert platform.records(org)[-1]["outcome"] == "REJECTED"
    for decision in ("APPROVE", "REINSTATE", "SUSPEND", "REVOKE"):
        with pytest.raises(OrganizationStateError):
            platform.service.decide_organization(REVIEWER, org, decision, **EVIDENCE, note="again")


def test_the_applicant_cannot_review_their_own_application(platform: Platform) -> None:
    staff_applicant = person("f" * 24, "staff@uni.example")
    org = platform.apply(staff_applicant)["_id"]
    with pytest.raises(Exception, match="cannot review"):
        platform.service.decide_organization(staff_applicant, org, "APPROVE", **EVIDENCE, note="mine")


def test_a_concurrent_decision_does_not_overwrite(platform: Platform) -> None:
    org = platform.apply()
    platform.db[ORGANIZATIONS].update_one({"_id": org["_id"]}, {"$set": {"status": "REJECTED"}})
    with pytest.raises(OrganizationStateError):
        platform.service._transition(org, S.VERIFIED, REVIEWER.id, "stale read")
    assert platform.status(org["_id"]) == "REJECTED"


def test_suspend_reinstate_revoke(platform: Platform) -> None:
    org = platform.verified(issuer=False)
    platform.service.decide_organization(REVIEWER, org, "SUSPEND", **EVIDENCE, note="investigating")
    assert platform.status(org) == "SUSPENDED"
    with pytest.raises(OrganizationStateError):  # suspended: no acting, reading still allowed
        platform.service.access(ALICE, org, OrgPermission.MEMBERSHIP_INVITE)
    assert platform.service.access(ALICE, org, OrgPermission.ORGANIZATION_READ)[0]["_id"] == org
    platform.service.decide_organization(REVIEWER, org, "REINSTATE", **EVIDENCE, note="cleared")
    assert platform.status(org) == "VERIFIED"
    platform.service.decide_organization(REVIEWER, org, "REVOKE", **EVIDENCE, note="closed")
    assert platform.status(org) == "REVOKED"


# ------------------------------------------------------------------ expiry
@pytest.fixture
def issuing(platform: Platform) -> tuple[Platform, str]:
    org = platform.verified()
    code, _ = platform.service.invite(ALICE, org, BOB.username, ["ISSUER_OPERATOR"])
    platform.service.accept_invitation(BOB, code)
    return platform, org


def test_expiry_takes_away_issuing_and_trust(issuing: tuple[Platform, str]) -> None:
    platform, org = issuing
    assert platform.service.acting_scope(BOB, OrgPermission.CREDENTIAL_ISSUE)[0]["_id"] == org
    platform.hook.calls.clear()
    platform.clock.value += timedelta(days=366)
    with pytest.raises(OrganizationStateError, match="expired"):
        platform.service.acting_scope(BOB, OrgPermission.CREDENTIAL_ISSUE)
    assert platform.status(org) == "EXPIRED"
    assert platform.hook.calls and all(status == "EXPIRED" for _, status in platform.hook.calls)
    assert platform.service.access(BOB, org, OrgPermission.ORGANIZATION_READ)[0]["status"] == "EXPIRED"
    assert any(event.get("decision") == "EXPIRE" for event in platform.events)  # audited
    assert platform.service.verifier_profile(org)["status"] == "NOT_ACTIVE"


def test_an_expired_organization_cannot_be_reinstated_or_take_new_members(issuing: tuple[Platform, str]) -> None:
    platform, org = issuing
    code, _ = platform.service.invite(ALICE, org, MALLORY.username, ["ORG_AUDITOR"])
    platform.clock.value += timedelta(days=366)
    platform.service.expire_due()
    with pytest.raises(OrganizationStateError):
        platform.service.decide_organization(REVIEWER, org, "REINSTATE", **EVIDENCE, note="no")
    with pytest.raises(Exception, match="not valid"):
        platform.service.accept_invitation(MALLORY, code)


def test_expire_due_sweeps_only_what_ran_out(platform: Platform) -> None:
    old = platform.verified(issuer=False)
    platform.clock.value += timedelta(days=200)
    young = platform.service.apply(
        BOB, legal_name="Second Org", organization_type="COMPANY", jurisdiction="TR", registration_reference=None,
        official_domain=None, website=None, official_contact="line", applicant_title="Director",
        authority_evidence="letter", requested_capabilities=[], intended_use="checks")["_id"]
    platform.service.decide_organization(REVIEWER, young, "APPROVE", **EVIDENCE, note="ok")
    platform.service.decide_organization(REVIEWER_2, young, "APPROVE", **EVIDENCE, note="ok")
    platform.clock.value += timedelta(days=200)
    assert platform.service.expire_due() == [old]
    assert platform.status(old) == "EXPIRED" and platform.status(young) == "VERIFIED"


def test_reverification_goes_back_through_review(issuing: tuple[Platform, str]) -> None:
    platform, org = issuing
    platform.clock.value += timedelta(days=366)
    platform.service.expire_due()
    with pytest.raises(Exception):  # an operator is not an organization administrator
        platform.service.request_reverification(BOB, org)
    again = platform.service.request_reverification(ALICE, org)
    assert again["status"] == "PENDING_MANUAL_REVIEW"
    platform.service.decide_organization(REVIEWER, org, "APPROVE", **EVIDENCE, note="re-verified")
    platform.service.decide_organization(REVIEWER_2, org, "APPROVE", **EVIDENCE, note="re-verified")
    stored = platform.db[ORGANIZATIONS].find_one({"_id": org})
    assert stored["status"] == "VERIFIED" and stored["verification"]["validUntil"] > platform.clock.value
    assert platform.service.acting_scope(BOB, OrgPermission.CREDENTIAL_ISSUE)[0]["_id"] == org
    with pytest.raises(OrganizationStateError):  # only an expired verification can be requested again
        platform.service.request_reverification(ALICE, org)


def test_a_legacy_active_organization_keeps_working_without_expiry(platform: Platform) -> None:
    org = platform.verified()
    platform.db[ORGANIZATIONS].update_one({"_id": org}, {"$set": {"status": "ACTIVE", "verification": None}})
    code, _ = platform.service.invite(ALICE, org, BOB.username, ["ISSUER_OPERATOR"])
    platform.service.accept_invitation(BOB, code)
    platform.clock.value += timedelta(days=5000)
    assert platform.service.acting_scope(BOB, OrgPermission.CREDENTIAL_ISSUE)[0]["status"] == "ACTIVE"
    platform.service.decide_organization(REVIEWER, org, "SUSPEND", **EVIDENCE, note="legacy suspend")
    assert platform.status(org) == "SUSPENDED"


def test_a_legacy_submitted_application_is_in_the_review_queue_and_can_be_decided(platform: Platform) -> None:
    org = platform.apply()["_id"]
    platform.db[ORGANIZATIONS].update_one({"_id": org}, {"$set": {"status": "SUBMITTED"}})
    assert [row["_id"] for row in platform.service.review_queue("PENDING_MANUAL_REVIEW")] == [org]
    platform.service.decide_organization(REVIEWER, org, "APPROVE", **EVIDENCE, note="ok")
    platform.service.decide_organization(REVIEWER_2, org, "APPROVE", **EVIDENCE, note="ok")
    assert platform.status(org) == "VERIFIED"


# ------------------------------------------------------------------ setting
def test_validity_setting() -> None:
    assert organization_verification_validity({}) == timedelta(days=365)
    assert organization_verification_validity({"IDENTITY_ORGANIZATION_VERIFICATION_VALIDITY_DAYS": "90"}) == timedelta(days=90)
    for bad in ("0", "29", "1096", "-5", "1y"):
        with pytest.raises(PersistenceConfigurationError):
            organization_verification_validity({"IDENTITY_ORGANIZATION_VERIFICATION_VALIDITY_DAYS": bad})


# ------------------------------------------------------------------ HTTP
class Http:
    def __init__(self, platform: Platform) -> None:
        self.platform = platform
        self.who = ALICE
        step_up = StepUpService(factors=None, tokens=None, settings=StepUpSettings(
            environment="test", required=False, dual_control_required=False, token_secret="s" * 40,
            factor_key=b"f" * 32), issuer="t", clock=platform.clock)
        app.dependency_overrides.update({get_organization_service: lambda: platform.service,
                                         get_current_principal: lambda: self.who,
                                         get_step_up_service: lambda: step_up})
        self.client = TestClient(app, raise_server_exceptions=False)

    def as_(self, principal: AuthenticatedPrincipal) -> TestClient:
        self.who = principal
        return self.client


@pytest.fixture
def http(platform: Platform):
    state = Http(platform)
    yield state
    app.dependency_overrides.clear()


APPLICATION = {
    "legalName": "Example University", "organizationType": "UNIVERSITY", "jurisdiction": "TR",
    "officialContact": "rectorate line", "applicantTitle": "Registrar", "authorityEvidence": "Signed letter",
    "requestedCapabilities": ["ISSUER"], "intendedUse": "Issue diplomas",
}


def test_http_draft_submit_review_and_records(http: Http) -> None:
    draft = http.as_(ALICE).post("/api/v1/organizations/applications", json={**APPLICATION, "submit": False})
    assert draft.status_code == 201 and draft.json()["status"] == "DRAFT"
    org = draft.json()["organizationId"]
    assert http.as_(MALLORY).patch(f"/api/v1/organizations/applications/{org}", json={"legalName": "X Y"}).status_code == 404
    assert http.as_(ALICE).patch(f"/api/v1/organizations/applications/{org}",
                                 json={"legalName": "Example Tech"}).json()["legalName"] == "Example Tech"
    assert http.as_(ALICE).patch(f"/api/v1/organizations/applications/{org}", json={"status": "VERIFIED"}).status_code == 422
    sent = http.as_(ALICE).post(f"/api/v1/organizations/applications/{org}/submit")
    assert sent.status_code == 200 and sent.json()["status"] == "PENDING_MANUAL_REVIEW"
    queue = http.as_(REVIEWER).get("/api/v1/trust-review/organizations")  # default: PENDING_MANUAL_REVIEW
    assert [item["organization"]["organizationId"] for item in queue.json()] == [org]
    approve = {"decision": "APPROVE", "entityVerified": True, "entityEvidence": "official register entry",
               "representativeVerified": True, "representativeEvidence": "confirmed by phone", "note": "ok"}
    first = http.as_(REVIEWER).post(f"/api/v1/trust-review/organizations/{org}/decision", json=approve)
    assert first.json()["status"] == "PENDING_MANUAL_REVIEW" and first.json()["awaitingSecondApproval"] is True
    decided = http.as_(REVIEWER_2).post(f"/api/v1/trust-review/organizations/{org}/decision", json=approve)
    assert decided.status_code == 200 and decided.json()["status"] == "VERIFIED"
    assert decided.json()["verificationExpiresAt"]
    records = http.as_(REVIEWER).get(f"/api/v1/trust-review/organizations/{org}/verifications")
    assert [r["method"] for r in records.json()] == ["AUTOMATED", "MANUAL_REVIEW", "MANUAL_REVIEW"]
    assert http.as_(ALICE).get(f"/api/v1/trust-review/organizations/{org}/verifications").status_code == 403
    assert http.as_(REVIEWER).get("/api/v1/trust-review/organizations?status=ACTIVE").json()[0]["organization"]["status"] == "VERIFIED"


def test_http_legacy_active_is_shown_as_verified(http: Http, platform: Platform) -> None:
    org = platform.verified(issuer=False)
    platform.db[ORGANIZATIONS].update_one({"_id": org}, {"$set": {"status": "ACTIVE"}})
    mine = http.as_(ALICE).get("/api/v1/organizations/mine").json()
    assert mine[0]["organization"]["status"] == "VERIFIED"


def test_http_reverification(http: Http, platform: Platform) -> None:
    org = platform.verified(issuer=False)
    assert http.as_(ALICE).post(f"/api/v1/organizations/{org}/reverification").status_code == 409
    platform.clock.value += timedelta(days=366)
    again = http.as_(ALICE).post(f"/api/v1/organizations/{org}/reverification")
    assert again.status_code == 200 and again.json()["status"] == "PENDING_MANUAL_REVIEW"
    assert http.as_(MALLORY).post(f"/api/v1/organizations/{org}/reverification").status_code == 404


# ------------------------------------------------------------------ prepared migration (in-memory only)
def _legacy_rows(db: MemoryDatabase, now: datetime) -> None:
    base = {"legalName": "L", "organizationType": "UNIVERSITY", "jurisdiction": "TR", "history": [],
            "application": {"applicantUserId": ALICE.id}, "createdAt": now, "updatedAt": now}
    review = {"reviewerId": REVIEWER.id, "decidedAt": now - timedelta(days=400), "entityVerified": True,
              "entityEvidence": "register", "representativeVerified": True, "representativeEvidence": "letter"}
    db[ORGANIZATIONS].insert_one({**base, "_id": "org_active", "status": "ACTIVE", "review": review})
    db[ORGANIZATIONS].insert_one({**base, "_id": "org_submitted", "status": "SUBMITTED", "review": None})
    db[ORGANIZATIONS].insert_one({**base, "_id": "org_rejected", "status": "REJECTED", "review": None})
    db[MEMBERSHIPS].insert_one({"_id": "mem_1", "organizationId": "org_active", "userId": ALICE.id, "status": "ACTIVE"})


def test_migration_is_a_dry_run_by_default_and_never_touches_other_collections() -> None:
    db, now = MemoryDatabase(), datetime.now(UTC)
    _legacy_rows(db, now)
    report = migration.apply(db, valid_days=365, write=False, now=now)
    assert {c["organizationId"]: c["to"] for c in report["changes"]} == {"org_active": "VERIFIED",
                                                                         "org_submitted": "PENDING_MANUAL_REVIEW"}
    assert db[ORGANIZATIONS].find_one({"_id": "org_active"})["status"] == "ACTIVE"
    assert list(db[VERIFICATION_RECORDS].find({})) == []


def test_migration_apply_and_rollback() -> None:
    db, now = MemoryDatabase(), datetime.now(UTC)
    _legacy_rows(db, now)
    memberships_before = list(db[MEMBERSHIPS].find({}))
    report = migration.apply(db, valid_days=365, write=True, now=now)
    active = db[ORGANIZATIONS].find_one({"_id": "org_active"})
    # The expiry counts from the migration, not from the old review, so nothing expires on migration day.
    assert active["status"] == "VERIFIED" and active["verification"]["validUntil"] == now + timedelta(days=365)
    assert db[ORGANIZATIONS].find_one({"_id": "org_submitted"})["status"] == "PENDING_MANUAL_REVIEW"
    assert db[ORGANIZATIONS].find_one({"_id": "org_rejected"})["status"] == "REJECTED"
    assert len(list(db[VERIFICATION_RECORDS].find({}))) == 2
    assert list(db[MEMBERSHIPS].find({})) == memberships_before and list(db[CAPABILITIES].find({})) == []
    assert migration.plan(db) == []  # running it again changes nothing
    undone = migration.rollback(db, report["batch"], write=True)
    assert sorted(undone["restored"]) == ["org_active", "org_submitted"]
    assert db[ORGANIZATIONS].find_one({"_id": "org_active"})["status"] == "ACTIVE"
    assert list(db[VERIFICATION_RECORDS].find({})) == []


def test_migration_rollback_refuses_an_organization_decided_since() -> None:
    db, now = MemoryDatabase(), datetime.now(UTC)
    _legacy_rows(db, now)
    report = migration.apply(db, valid_days=365, write=True, now=now)
    db[ORGANIZATIONS].update_one({"_id": "org_active"}, {"$set": {"status": "REVOKED"}})
    undone = migration.rollback(db, report["batch"], write=True)
    assert undone["refused"] == ["org_active"]
    assert db[ORGANIZATIONS].find_one({"_id": "org_active"})["status"] == "REVOKED"


def test_migration_cli_refuses_to_write_without_confirmation(capsys: pytest.CaptureFixture[str]) -> None:
    assert migration.main(["apply", "--database", "x", "--valid-days", "10"]) == 2
    assert "valid-days" in capsys.readouterr().out
