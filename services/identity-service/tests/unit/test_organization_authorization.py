"""Organization-based authorization of issuer and verifier operations (offline, in-memory).

Covers the scope resolver (``OrganizationService.acting_scope``), the identifier rules applied when a
capability is approved, and the enforcement setting. Route-level tests follow below.
"""

from datetime import UTC, datetime
from typing import Any

import pytest

from app.application.services import organization_service as module
from app.application.services.organization_service import CAPABILITIES, MEMBERSHIPS, ORGANIZATIONS, OrganizationService
from app.config.organization_authorization_settings import organization_authorization_enforced
from app.domain.auth import AuthenticatedPrincipal
from app.domain.organization import (
    OrganizationForbiddenError,
    OrganizationNotFoundError,
    OrganizationStateError,
    OrgPermission,
)
from app.domain.permissions import Role, permissions_for_roles
from app.infrastructure.persistence.memory_db import MemoryDatabase
from tests.support.capability_evidence import APPROVAL, DATA_PROTECTION, authorizations

ISSUE, REVOKE, VERIFY = OrgPermission.CREDENTIAL_ISSUE, OrgPermission.CREDENTIAL_REVOKE, OrgPermission.PRESENTATION_VERIFY
UNI_DID, CORP_DID = "did:web:uni.example", "did:web:corp.example"


def person(user_id: str, email: str, *roles: Role) -> AuthenticatedPrincipal:
    roles = roles or (Role.HOLDER,)
    return AuthenticatedPrincipal(id=user_id, username=email, display_name=email, roles=roles,
                                  permissions=permissions_for_roles(roles), authentication_source="test",
                                  session_id=f"s-{user_id}")


ALICE = person("a" * 24, "alice@uni.example")        # ORG_ADMIN of the university
BOB = person("b" * 24, "bob@uni.example")            # member, role varies per test
CAROL = person("c" * 24, "carol@corp.example")       # ORG_ADMIN of the company
DAVE = person("1" * 24, "dave@corp.example")
REVIEWER = person("d" * 24, "reviewer@platform.example", Role.ADMIN)
REVIEWER_2 = person("9" * 24, "second-reviewer@platform.example", Role.ADMIN)  # STEP 5: two approvals
LEGACY_ISSUER = AuthenticatedPrincipal(id="2" * 24, username="legacy@uni.example", display_name="legacy",
                                       roles=(Role.ISSUER,), permissions=permissions_for_roles((Role.ISSUER,)),
                                       authentication_source="test", session_id="s-legacy", issuer_did=UNI_DID)


class Platform:
    def __init__(self) -> None:
        module._indexes_ready = False
        self.db = MemoryDatabase()
        self.service = OrganizationService(self.db, clock=lambda: datetime.now(UTC),
                                           record=lambda *args: None, production=False)

    def org(self, admin: AuthenticatedPrincipal, name: str, *, issuer_did: str | None = None,
            client_id: str | None = None) -> str:
        org = self.service.apply(
            admin, legal_name=name, organization_type="UNIVERSITY", jurisdiction="TR", registration_reference=None,
            official_domain=None, website=None, official_contact="official line", applicant_title="Registrar",
            authority_evidence="authorization letter", requested_capabilities=["ISSUER"], intended_use="diplomas")["_id"]
        self.service.decide_organization(REVIEWER, org, "APPROVE", entity_verified=True, entity_evidence="official register entry",
                                         representative_verified=True, representative_evidence="confirmed by phone call", note="ok")
        self.service.decide_organization(REVIEWER_2, org, "APPROVE", entity_verified=True, entity_evidence="official register entry",
                                         representative_verified=True, representative_evidence="confirmed by phone call", note="ok")
        if issuer_did:
            # STEP 7: offers and signatures are limited to approved types; the sample issuer offers affiliations too.
            issued = ["UniversityAffiliationCredential", "UniversityDegree"]
            self.approve(self.service.request_capability(admin, org, "ISSUER", credential_types=issued,
                                                         purpose="diplomas", issuer_did=issuer_did, authorizations=authorizations(issued))["_id"])
        if client_id:
            self.approve(self.service.request_capability(
                admin, org, "VERIFIER", credential_types=["UniversityDegree", "QualifiedElectronicAttestationCredential"],
                purpose="checks", client_id=client_id, redirect_uris=[f"https://{client_id}/callback"],
                requested_claims=["Sertifika Sahibi", "Unvan", "Yetki Kapsami"], data_protection=DATA_PROTECTION)["_id"])
        return org

    def approve(self, capability_id: str) -> dict[str, Any]:
        return self.service.decide_capability(REVIEWER, capability_id, "APPROVE", "ok", **APPROVAL)

    def join(self, admin: AuthenticatedPrincipal, org: str, member: AuthenticatedPrincipal, roles: list[str]) -> str:
        code, _ = self.service.invite(admin, org, member.username, roles)
        return self.service.accept_invitation(member, code)["_id"]


@pytest.fixture
def platform() -> Platform:
    return Platform()


# ------------------------------------------------------------------ scope resolver
def test_issuer_operator_acts_for_the_organization_and_its_did(platform: Platform) -> None:
    org = platform.org(ALICE, "Uni", issuer_did=UNI_DID)
    platform.join(ALICE, org, BOB, ["ISSUER_OPERATOR"])
    organization, capability = platform.service.acting_scope(BOB, ISSUE)
    assert organization["_id"] == org and capability["details"]["issuerDid"] == UNI_DID


def test_verifier_operator_acts_for_the_organization_and_its_client(platform: Platform) -> None:
    org = platform.org(ALICE, "Uni", client_id="verify.uni.example")
    platform.join(ALICE, org, BOB, ["VERIFIER_OPERATOR"])
    organization, capability = platform.service.acting_scope(BOB, VERIFY)
    assert organization["_id"] == org and capability["details"]["clientId"] == "verify.uni.example"


def test_no_issuer_capability_means_no_issuing(platform: Platform) -> None:
    org = platform.org(ALICE, "Uni", client_id="verify.uni.example")  # verifier only
    platform.join(ALICE, org, BOB, ["ISSUER_MANAGER"])
    with pytest.raises(OrganizationStateError, match="issuer capability"):
        platform.service.acting_scope(BOB, ISSUE)


def test_no_verifier_capability_means_no_verifying(platform: Platform) -> None:
    org = platform.org(ALICE, "Uni", issuer_did=UNI_DID)  # issuer only
    platform.join(ALICE, org, BOB, ["VERIFIER_MANAGER"])
    with pytest.raises(OrganizationStateError, match="verifier capability"):
        platform.service.acting_scope(BOB, VERIFY)


def test_pending_capability_does_not_count(platform: Platform) -> None:
    org = platform.org(ALICE, "Uni")
    platform.service.request_capability(ALICE, org, "ISSUER", credential_types=["UniversityDegree"],
                                        purpose="diplomas", issuer_did=UNI_DID, authorizations=authorizations(["UniversityDegree"]))
    platform.join(ALICE, org, BOB, ["ISSUER_OPERATOR"])
    with pytest.raises(OrganizationStateError):
        platform.service.acting_scope(BOB, ISSUE)


# ------------------------------------------------------------------ verifier profile (QR relay defence)
def test_a_registered_verifier_is_named_with_its_official_domain(platform: Platform) -> None:
    org = platform.org(ALICE, "Uni", client_id="verify.uni.example")
    platform.db[ORGANIZATIONS].update_one({"_id": org}, {"$set": {"officialDomain": "uni.example"}})
    assert platform.service.verifier_profile(org) == {
        "status": "REGISTERED", "name": "Uni", "officialDomain": "uni.example", "organizationId": org}


def test_the_website_host_stands_in_for_a_missing_official_domain(platform: Platform) -> None:
    org = platform.org(ALICE, "Uni", client_id="verify.uni.example")
    platform.db[ORGANIZATIONS].update_one({"_id": org}, {"$set": {"website": "https://www.Uni.example/about"}})
    assert platform.service.verifier_profile(org)["officialDomain"] == "www.uni.example"


def test_an_organization_without_an_active_verifier_capability_is_not_active(platform: Platform) -> None:
    org = platform.org(ALICE, "Uni", issuer_did=UNI_DID)
    assert platform.service.verifier_profile(org)["status"] == "NOT_ACTIVE"


@pytest.mark.parametrize("status", ["SUSPENDED", "REVOKED"])
def test_a_suspended_or_revoked_verifier_is_not_active(platform: Platform, status: str) -> None:
    org = platform.org(ALICE, "Uni", client_id="verify.uni.example")
    platform.db[ORGANIZATIONS].update_one({"_id": org}, {"$set": {"status": status}})
    assert platform.service.verifier_profile(org)["status"] == "NOT_ACTIVE"


@pytest.mark.parametrize("owner", [None, "a" * 24, "org_doesnotexist01"])
def test_a_personal_or_unknown_owner_is_not_registered(platform: Platform, owner: str | None) -> None:
    assert platform.service.verifier_profile(owner) == {
        "status": "NOT_REGISTERED", "name": None, "officialDomain": None, "organizationId": None}


@pytest.mark.parametrize("status", ["SUBMITTED", "REJECTED", "SUSPENDED", "REVOKED"])
def test_only_an_active_organization_issues_or_verifies(platform: Platform, status: str) -> None:
    org = platform.org(ALICE, "Uni", issuer_did=UNI_DID, client_id="verify.uni.example")
    platform.join(ALICE, org, BOB, ["ISSUER_MANAGER", "VERIFIER_MANAGER"])
    platform.db[ORGANIZATIONS].update_one({"_id": org}, {"$set": {"status": status}})
    for permission in (ISSUE, REVOKE, VERIFY):
        with pytest.raises(OrganizationStateError):
            platform.service.acting_scope(BOB, permission)


@pytest.mark.parametrize("status", ["PENDING", "REMOVED"])
def test_an_inactive_membership_authorizes_nothing(platform: Platform, status: str) -> None:
    org = platform.org(ALICE, "Uni", issuer_did=UNI_DID)
    membership = platform.join(ALICE, org, BOB, ["ISSUER_MANAGER"])
    platform.db[MEMBERSHIPS].update_one({"_id": membership}, {"$set": {"status": status}})
    with pytest.raises(OrganizationForbiddenError):
        platform.service.acting_scope(BOB, ISSUE)
    with pytest.raises(OrganizationNotFoundError):  # selecting it explicitly: not visible either
        platform.service.acting_scope(BOB, ISSUE, org)


@pytest.mark.parametrize("roles,allowed", [
    (["ISSUER_MANAGER"], {ISSUE, REVOKE}),
    (["ISSUER_OPERATOR"], {ISSUE}),
    (["VERIFIER_MANAGER"], {VERIFY}),
    (["VERIFIER_OPERATOR"], {VERIFY}),
    (["ORG_AUDITOR"], set()),
    (["ORG_ADMIN"], set()),  # runs the organization; does not issue or verify
])
def test_roles_decide_which_operations_a_member_may_run(platform: Platform, roles: list[str], allowed: set) -> None:
    org = platform.org(ALICE, "Uni", issuer_did=UNI_DID, client_id="verify.uni.example")
    member = ALICE if roles == ["ORG_ADMIN"] else BOB
    if member is BOB:
        platform.join(ALICE, org, BOB, roles)
    for permission in (ISSUE, REVOKE, VERIFY):
        if permission in allowed:
            assert platform.service.acting_scope(member, permission)[0]["_id"] == org
        else:
            with pytest.raises(OrganizationForbiddenError):
                platform.service.acting_scope(member, permission)


def test_two_organizations_need_a_choice_and_the_choice_is_checked(platform: Platform) -> None:
    uni = platform.org(ALICE, "Uni", issuer_did=UNI_DID)
    corp = platform.org(CAROL, "Corp", issuer_did=CORP_DID)
    platform.join(ALICE, uni, BOB, ["ISSUER_OPERATOR"])
    platform.join(CAROL, corp, BOB, ["ISSUER_OPERATOR"])
    with pytest.raises(OrganizationStateError, match="choose one"):
        platform.service.acting_scope(BOB, ISSUE)
    assert platform.service.acting_scope(BOB, ISSUE, corp)[1]["details"]["issuerDid"] == CORP_DID
    assert platform.service.acting_scope(BOB, ISSUE, uni)[1]["details"]["issuerDid"] == UNI_DID


def test_a_suspended_second_organization_does_not_force_a_choice(platform: Platform) -> None:
    uni = platform.org(ALICE, "Uni", issuer_did=UNI_DID)
    corp = platform.org(CAROL, "Corp", issuer_did=CORP_DID)
    platform.join(ALICE, uni, BOB, ["ISSUER_OPERATOR"])
    platform.join(CAROL, corp, BOB, ["ISSUER_OPERATOR"])
    platform.db[ORGANIZATIONS].update_one({"_id": corp}, {"$set": {"status": "SUSPENDED"}})
    assert platform.service.acting_scope(BOB, ISSUE)[0]["_id"] == uni
    with pytest.raises(OrganizationStateError):
        platform.service.acting_scope(BOB, ISSUE, corp)


def test_selecting_another_organization_is_invisible(platform: Platform) -> None:
    platform.org(ALICE, "Uni", issuer_did=UNI_DID)
    corp = platform.org(CAROL, "Corp", issuer_did=CORP_DID)
    platform.join(CAROL, corp, DAVE, ["ISSUER_MANAGER"])
    uni_member = person("3" * 24, "eve@uni.example")
    with pytest.raises(OrganizationNotFoundError):
        platform.service.acting_scope(uni_member, ISSUE, corp)
    with pytest.raises(OrganizationNotFoundError):  # even a platform administrator does not act for it
        platform.service.acting_scope(REVIEWER, ISSUE, corp)


def test_global_issuer_role_alone_grants_nothing(platform: Platform) -> None:
    platform.org(ALICE, "Uni", issuer_did=UNI_DID)
    with pytest.raises(OrganizationForbiddenError):
        platform.service.acting_scope(LEGACY_ISSUER, ISSUE)
    with pytest.raises(OrganizationForbiddenError):
        platform.service.acting_scope(REVIEWER, VERIFY)


def test_a_capability_revoked_meanwhile_stops_the_next_request(platform: Platform) -> None:
    org = platform.org(ALICE, "Uni", issuer_did=UNI_DID)
    platform.join(ALICE, org, BOB, ["ISSUER_OPERATOR"])
    platform.service.acting_scope(BOB, ISSUE)
    capability = platform.db[CAPABILITIES].find_one({"organizationId": org, "type": "ISSUER"})
    platform.service.decide_capability(REVIEWER, capability["_id"], "SUSPEND", "check")
    with pytest.raises(OrganizationStateError):
        platform.service.acting_scope(BOB, ISSUE)


# ------------------------------------------------------------------ approval-time identifier rules
@pytest.mark.parametrize("did", [None, "did:key:z6Mk", "did:web:"])
def test_issuer_capability_needs_a_did_web_to_be_approved(platform: Platform, did: str | None) -> None:
    org = platform.org(ALICE, "Uni")
    requested = platform.service.request_capability(ALICE, org, "ISSUER", credential_types=["UniversityDegree"],
                                                    purpose="diplomas", issuer_did=did if did != "did:web:" else None, authorizations=authorizations(["UniversityDegree"]))
    if did == "did:web:":
        platform.db[CAPABILITIES].update_one({"_id": requested["_id"]}, {"$set": {"details.issuerDid": did}})
    with pytest.raises(OrganizationStateError, match="did:web"):
        platform.approve(requested["_id"])


def test_one_did_and_one_client_id_belong_to_one_organization(platform: Platform) -> None:
    platform.org(ALICE, "Uni", issuer_did=UNI_DID, client_id="verify.uni.example")
    corp = platform.org(CAROL, "Corp")
    same_did = platform.service.request_capability(CAROL, corp, "ISSUER", credential_types=["X"], purpose="p",
                                                   issuer_did=UNI_DID, authorizations=authorizations(["X"]))
    with pytest.raises(OrganizationStateError, match="Another organization"):
        platform.approve(same_did["_id"])
    same_client = platform.service.request_capability(CAROL, corp, "VERIFIER", credential_types=["X"], purpose="p",
                                                      client_id="verify.uni.example",
                                                      redirect_uris=["https://corp.example/cb"], requested_claims=["Unvan"], data_protection=DATA_PROTECTION)
    with pytest.raises(OrganizationStateError, match="Another organization"):
        platform.approve(same_client["_id"])


# ------------------------------------------------------------------ setting
def test_enforcement_cannot_be_switched_off() -> None:
    assert organization_authorization_enforced({}) is True
    assert organization_authorization_enforced({"IDENTITY_ORGANIZATION_AUTHORIZATION_ENFORCED": "true"}) is True
    for production in ("development", "test", "production", "prd", "staging", ""):
        assert organization_authorization_enforced({
            "IDENTITY_ENVIRONMENT": production, "IDENTITY_ORGANIZATION_AUTHORIZATION_ENFORCED": "false"}) is True
