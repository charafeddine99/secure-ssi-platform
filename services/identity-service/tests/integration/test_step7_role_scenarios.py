"""STEP 7: the fifteen required scenarios of role-based registration and organization verification, one by one.

Each test names its scenario. Several scenarios are also covered in more depth by the STEP 1-6 test files; this
file is the single place that shows all fifteen pass against the in-memory stores (no network, no real
registers: no real registry provider is configured, so register answers are stubbed where a scenario needs one).
"""

from collections.abc import Iterator
from datetime import UTC, datetime
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.api.v1.dependencies import get_current_principal
from app.api.v1.org_scope import IssuerResolver
from app.api.v1.organizations import get_organization_service
from app.application.services import organization_service as module
from app.application.services.organization_service import CAPABILITIES, ORGANIZATIONS, OrganizationService
from app.application.services.organization_verification_adapters import SignalOutcome, default_adapters
from app.domain.organization import (
    OrganizationForbiddenError,
    OrganizationNotFoundError,
    OrganizationStateError,
    OrgPermission,
    OrganizationType,
)
from app.domain.permissions import Role
from app.infrastructure.persistence.memory_db import MemoryDatabase
from app.main import app
from tests.integration.test_step1_role_registration import SignUp
from tests.support.capability_evidence import APPROVAL, DATA_PROTECTION, authorizations
from tests.unit.test_organization_authorization import (
    ALICE,
    BOB,
    CAROL,
    CORP_DID,
    DAVE,
    REVIEWER,
    REVIEWER_2,
    UNI_DID,
    Platform,
    person,
)
from tests.unit.test_step3_country_adapters import Probe, Registry

ISSUE, REVOKE, VERIFY = OrgPermission.CREDENTIAL_ISSUE, OrgPermission.CREDENTIAL_REVOKE, OrgPermission.PRESENTATION_VERIFY
DEGREE, LICENCE = "UniversityDegreeCredential", "MedicalDoctorCredential"
BOTH_CHECKS = {"entity_verified": True, "entity_evidence": "official register entry",
               "representative_verified": True, "representative_evidence": "signed letter confirmed by phone"}
MALLORY = person("6" * 24, "mallory@freemail.example")


@pytest.fixture
def signup(monkeypatch: pytest.MonkeyPatch) -> Iterator[SignUp]:
    monkeypatch.setenv("IDENTITY_SELF_REGISTRATION_ENABLED", "true")
    state = SignUp()
    yield state
    app.dependency_overrides.clear()


@pytest.fixture
def platform() -> Platform:
    return Platform()


def _checked_service(outcome: SignalOutcome | None = None, *, dns: SignalOutcome | None = None) -> OrganizationService:
    """An organization service with a stubbed register (for UNIVERSITY in TR) and DNS probe."""
    module._indexes_ready = False
    providers = {"TR": {OrganizationType.UNIVERSITY: Registry(outcome)}} if outcome else None
    return OrganizationService(MemoryDatabase(), clock=lambda: datetime.now(UTC), record=lambda *a: None,
                               adapters=default_adapters(providers), domain_probe=Probe(dns) if dns else None)


def _apply(svc: OrganizationService, who, *, name: str = "Example University", kind: str = "UNIVERSITY",
           wants: list[str] | None = None, domain: str | None = "uni.example") -> dict[str, Any]:
    return svc.apply(who, legal_name=name, organization_type=kind, jurisdiction="TR", registration_reference="ref",
                     official_domain=domain, website=None, official_contact="switchboard",
                     applicant_title="Registrar", authority_evidence="letter", intended_use="credentials",
                     requested_capabilities=wants if wants is not None else ["ISSUER"])


# ------------------------------------------------------------------ 1, 2: personal accounts
def test_s01_an_individual_signs_up_as_holder_without_issuer_or_verifier(signup: SignUp) -> None:
    assert signup.post("person@example.test", "holder").status_code == 202
    account = signup.account("person@example.test")
    assert account.roles == (Role.HOLDER,)
    for role in ("issuer", "verifier"):
        assert signup.post(f"{role}@example.test", role).status_code == 422
        assert signup.account(f"{role}@example.test") is None


def test_s02_a_holder_account_needs_no_organization_document(signup: SignUp) -> None:
    created = signup.post("holder2@example.test", "holder")  # name, e-mail, password only
    assert created.status_code == 202
    assert signup.world.database["organizations"].find_one({}) is None
    assert signup.world.database["onboarding_requests"].find_one({}) is None


# ------------------------------------------------------------------ 3, 4: fake institutions
def test_s03_a_fake_university_name_does_not_make_anyone_an_issuer() -> None:
    svc = _checked_service(SignalOutcome.NO_MATCH)  # the register does not know the name
    org = _apply(svc, MALLORY, name="Totally Real University of Istanbul")
    assert org["status"] == "PENDING_MANUAL_REVIEW"
    assert svc.verification_records(org["_id"])[0]["outcome"] == "ENTITY_NOT_MATCHED"
    with pytest.raises((OrganizationForbiddenError, OrganizationNotFoundError, OrganizationStateError)):
        svc.acting_scope(MALLORY, ISSUE)
    with pytest.raises((OrganizationNotFoundError, OrganizationStateError)):  # nor request a capability
        svc.request_capability(MALLORY, org["_id"], "ISSUER", credential_types=[DEGREE], purpose="diplomas",
                               issuer_did="did:web:fake.example", authorizations=authorizations([DEGREE]))


def test_s04_a_fake_company_name_does_not_make_anyone_a_verifier() -> None:
    svc = _checked_service()
    org = _apply(svc, MALLORY, name="Global Mega Corp Ltd", kind="COMPANY", wants=["VERIFIER"], domain=None)
    assert org["status"] == "PENDING_MANUAL_REVIEW"
    with pytest.raises((OrganizationForbiddenError, OrganizationNotFoundError, OrganizationStateError)):
        svc.acting_scope(MALLORY, VERIFY)


# ------------------------------------------------------------------ 5, 6: weak signals
def test_s05_an_institutional_email_alone_does_not_approve() -> None:
    svc = _checked_service()
    staff = person("7" * 24, "registrar@uni.example")  # e-mail domain matches the official domain
    org = _apply(svc, staff)
    record = svc.verification_records(org["_id"])[0]
    signals = {s["kind"]: s for s in record["evidence"]["signals"]}
    assert signals["EMAIL_DOMAIN"]["outcome"] == "MATCH" and signals["EMAIL_DOMAIN"]["strength"] == "SUPPORTING"
    assert org["status"] == "PENDING_MANUAL_REVIEW"


def test_s06_a_completed_dns_challenge_alone_does_not_verify() -> None:
    svc = _checked_service(dns=SignalOutcome.MATCH)
    org = _apply(svc, person("8" * 24, "it@uni.example"))
    signals = {s["kind"]: s for s in svc.verification_records(org["_id"])[0]["evidence"]["signals"]}
    assert signals["DNS"]["outcome"] == "MATCH" and signals["DNS"]["strength"] == "SUPPORTING"
    assert org["status"] == "PENDING_MANUAL_REVIEW"


# ------------------------------------------------------------------ 7: real institution, unauthorized person
def test_s07_a_real_institution_with_an_unauthorized_representative_is_not_approved() -> None:
    svc = _checked_service(SignalOutcome.MATCH)  # the register confirms the university exists
    org = _apply(svc, MALLORY)
    assert org["status"] == "PENDING_MANUAL_REVIEW"
    assert svc.verification_records(org["_id"])[0]["outcome"] == "ENTITY_MATCHED"
    for reviewer in (REVIEWER, REVIEWER_2):  # neither reviewer can approve without the representative check
        with pytest.raises(OrganizationStateError):
            svc.decide_organization(reviewer, org["_id"], "APPROVE", **{**BOTH_CHECKS, "representative_verified": False},
                                    note="no letter of authority")
    rejected = svc.decide_organization(REVIEWER, org["_id"], "REJECT", entity_verified=True,
                                       entity_evidence="register entry", representative_verified=False,
                                       representative_evidence="", note="applicant may not act for it")
    assert rejected["status"] == "REJECTED"


# ------------------------------------------------------------------ 8: authorization per credential type
def test_s08_a_real_university_issues_only_types_with_a_checked_authorization(platform: Platform) -> None:
    org = platform.org(ALICE, "Uni")
    platform.join(ALICE, org, BOB, ["ISSUER_OPERATOR"])
    with pytest.raises(OrganizationStateError):  # every type needs its own authorization
        platform.service.request_capability(ALICE, org, "ISSUER", credential_types=[DEGREE, LICENCE], purpose="x",
                                            issuer_did=UNI_DID, authorizations=authorizations([DEGREE]))
    cap = platform.service.request_capability(ALICE, org, "ISSUER", credential_types=[DEGREE, LICENCE],
                                              purpose="diplomas", issuer_did=UNI_DID,
                                              authorizations=authorizations([DEGREE, LICENCE]))["_id"]
    with pytest.raises(OrganizationStateError):  # the reviewer must write the authority check down
        platform.service.decide_capability(REVIEWER, cap, "APPROVE", "ok")
    platform.service.decide_capability(REVIEWER, cap, "APPROVE", "licence not shown",
                                       approved_credential_types=[DEGREE], **APPROVAL)
    scope = IssuerResolver(BOB, None, platform.service).resolve(ISSUE)
    assert scope.approved_types == (DEGREE,) and LICENCE not in scope.approved_types


def test_s08_offers_for_unapproved_types_are_refused_over_http(platform: Platform) -> None:
    org = platform.org(ALICE, "Uni", issuer_did=UNI_DID)  # approved for UniversityDegree only
    platform.join(ALICE, org, BOB, ["ISSUER_OPERATOR"])
    app.dependency_overrides.update({get_current_principal: lambda: BOB,
                                     get_organization_service: lambda: platform.service})
    try:
        client = TestClient(app, raise_server_exceptions=False)
        refused = client.post("/api/v1/oid4vci/offers", json={
            "credentialConfigurationIds": ["UniversityAffiliationCredential"], "subjectData": {}})
        assert refused.status_code == 403, refused.text
        signed = client.post("/api/v1/credentials/sign", json={"credential": {
            "type": ["VerifiableCredential", LICENCE], "issuer": UNI_DID}})
        assert signed.status_code == 403, signed.text
    finally:
        app.dependency_overrides.clear()


# ------------------------------------------------------------------ 9, 10: not approved yet
def test_s09_an_issuer_without_an_approved_capability_cannot_issue(platform: Platform) -> None:
    org = platform.org(ALICE, "Uni")
    platform.service.request_capability(ALICE, org, "ISSUER", credential_types=[DEGREE], purpose="diplomas",
                                        issuer_did=UNI_DID, authorizations=authorizations([DEGREE]))  # pending
    platform.join(ALICE, org, BOB, ["ISSUER_MANAGER"])
    with pytest.raises(OrganizationStateError):
        platform.service.acting_scope(BOB, ISSUE)


def test_s09_an_unverified_organization_cannot_issue(platform: Platform) -> None:
    org = _apply(platform.service, CAROL)
    platform.service.decide_organization(REVIEWER, org["_id"], "APPROVE", **BOTH_CHECKS, note="one of two")
    with pytest.raises((OrganizationForbiddenError, OrganizationNotFoundError, OrganizationStateError)):
        platform.service.acting_scope(CAROL, ISSUE)


def test_s10_a_verifier_without_an_approved_capability_cannot_request_presentations(platform: Platform) -> None:
    org = platform.org(CAROL, "Corp")
    platform.service.request_capability(
        CAROL, org, "VERIFIER", credential_types=[DEGREE], purpose="hiring checks", client_id="verify.corp.example",
        redirect_uris=["https://verify.corp.example/cb"], requested_claims=["degree"], data_protection=DATA_PROTECTION)
    platform.join(CAROL, org, DAVE, ["VERIFIER_OPERATOR"])
    with pytest.raises(OrganizationStateError, match="verifier capability"):
        platform.service.acting_scope(DAVE, VERIFY)


# ------------------------------------------------------------------ 11: organization isolation
def test_s11_a_member_cannot_use_another_organizations_rights(platform: Platform) -> None:
    uni = platform.org(ALICE, "Uni", issuer_did=UNI_DID)
    corp = platform.org(CAROL, "Corp", issuer_did=CORP_DID)
    platform.join(ALICE, uni, BOB, ["ISSUER_MANAGER"])
    with pytest.raises(OrganizationNotFoundError):
        platform.service.acting_scope(BOB, ISSUE, corp)
    with pytest.raises(OrganizationNotFoundError):  # not even its own admin rights reach the other organization
        platform.service.invite(ALICE, corp, "x@corp.example", ["ISSUER_OPERATOR"])
    assert IssuerResolver(BOB, uni, platform.service).resolve(ISSUE).issuer_did == UNI_DID


# ------------------------------------------------------------------ 12: suspension
def test_s12_a_suspended_organization_loses_its_rights(platform: Platform) -> None:
    org = platform.org(ALICE, "Uni", issuer_did=UNI_DID, client_id="verify.uni.example")
    platform.join(ALICE, org, BOB, ["ISSUER_MANAGER", "VERIFIER_MANAGER"])
    platform.service.acting_scope(BOB, ISSUE)
    suspended = platform.service.decide_organization(REVIEWER, org, "SUSPEND", entity_verified=False,
                                                     entity_evidence="", representative_verified=False,
                                                     representative_evidence="", note="incident")
    assert suspended["status"] == "SUSPENDED"
    for permission in (ISSUE, REVOKE, VERIFY):
        with pytest.raises(OrganizationStateError):
            platform.service.acting_scope(BOB, permission)


# ------------------------------------------------------------------ 13: no open admin sign-up
def test_s13_an_administrator_cannot_be_created_by_open_sign_up(signup: SignUp) -> None:
    assert signup.post("admin@platform.example", "admin").status_code in {403, 422}
    assert signup.post("admin@platform.example", "admin", invitationCode="z" * 40).status_code == 403
    for role in ("trust_reviewer", "platform_auditor", "ADMIN"):
        assert signup.post("admin@platform.example", role).status_code == 422
    assert signup.account("admin@platform.example") is None


# ------------------------------------------------------------------ 14: several organizations
def test_s14_multiple_memberships_with_different_roles_stay_separate(platform: Platform) -> None:
    uni = platform.org(ALICE, "Uni", issuer_did=UNI_DID, client_id="verify.uni.example")
    corp = platform.org(CAROL, "Corp", issuer_did=CORP_DID, client_id="verify.corp.example")
    platform.join(ALICE, uni, BOB, ["ISSUER_OPERATOR"])
    platform.join(CAROL, corp, BOB, ["VERIFIER_OPERATOR"])
    assert platform.service.acting_scope(BOB, ISSUE)[0]["_id"] == uni  # only one place where Bob issues
    assert platform.service.acting_scope(BOB, VERIFY)[0]["_id"] == corp  # only one place where Bob verifies
    with pytest.raises(OrganizationForbiddenError):  # the role from one organization does not carry over
        platform.service.acting_scope(BOB, VERIFY, uni)
    with pytest.raises(OrganizationForbiddenError):
        platform.service.acting_scope(BOB, ISSUE, corp)


# ------------------------------------------------------------------ 15: escalation and impersonation
def test_s15_privilege_escalation_and_impersonation_are_refused_by_the_backend(platform: Platform) -> None:
    uni = platform.org(ALICE, "Uni", issuer_did=UNI_DID)
    corp = platform.org(CAROL, "Corp")
    membership = platform.join(ALICE, uni, BOB, ["ISSUER_OPERATOR"])
    with pytest.raises((OrganizationForbiddenError, OrganizationStateError)):  # an operator cannot promote itself
        platform.service.set_roles(BOB, uni, membership, ["ORG_ADMIN"])
    with pytest.raises((OrganizationForbiddenError, OrganizationStateError)):  # a member cannot approve its own org
        platform.service.decide_organization(BOB, uni, "SUSPEND", entity_verified=False, entity_evidence="",
                                             representative_verified=False, representative_evidence="", note="x")
    claimed = platform.service.request_capability(CAROL, corp, "ISSUER", credential_types=[DEGREE], purpose="diplomas",
                                                  issuer_did=UNI_DID, authorizations=authorizations([DEGREE]))
    with pytest.raises(OrganizationStateError, match="Another organization"):  # another organization's DID
        platform.approve(claimed["_id"])
    platform.db[CAPABILITIES].update_one({"organizationId": uni, "type": "ISSUER"},
                                         {"$set": {"status": "SUSPENDED"}})  # tampering cannot be undone by the user
    with pytest.raises(OrganizationStateError):
        platform.service.acting_scope(BOB, ISSUE)
    assert platform.db[ORGANIZATIONS].find_one({"_id": uni})["status"] == "VERIFIED"


def test_s15_a_holder_cannot_reach_trust_review_or_admin_routes_over_http() -> None:
    holder = person("5e" * 12, "holder@example.test")
    app.dependency_overrides.update({get_current_principal: lambda: holder})
    try:
        client = TestClient(app, raise_server_exceptions=False)
        assert client.get("/api/v1/trust-review/organizations").status_code == 403
        assert client.post("/api/v1/trust-review/organizations/org_x/decision", json={
            "decision": "APPROVE", "entityVerified": True, "entityEvidence": "self-approved",
            "representativeVerified": True, "representativeEvidence": "self-approved", "note": "x"}).status_code == 403
        assert client.post("/api/v1/admin/invitations", json={"email": "me@example.test"}).status_code == 403
        assert client.post("/api/v1/trust-registry/issuers", json={
            "issuerDid": "did:web:me.example", "organizationName": "Me"}).status_code == 403
    finally:
        app.dependency_overrides.clear()
