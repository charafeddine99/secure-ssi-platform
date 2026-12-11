"""TASK 20: trust review decisions reach the trust registry that verification uses, in a fail-safe order."""

from __future__ import annotations

import pytest

from app.api.v1.dependencies import get_trust_registry_service
from app.application.services.governance_trust_bridge import GOVERNANCE_SOURCE, GovernanceTrustBridge
from app.application.services.trust_registry_service import TrustRegistryService
from app.domain.permissions import Role
from app.domain.trust_registry import TrustStatus
from app.infrastructure.persistence.trust_registry_repository import InMemoryTrustRegistryRepository
from app.main import app
from tests.unit.test_organizations import ALICE, APPLICATION, APPROVE, REVIEWER, World, person
from tests.support.capability_evidence import APPROVAL_BODY, authorizations

DID = "did:web:uni.example"
AUDITOR = person("9" * 24, "auditor@platform.example", Role.PLATFORM_AUDITOR)


@pytest.fixture
def world():
    state = World()
    state.registry = TrustRegistryService(InMemoryTrustRegistryRepository())
    app.dependency_overrides[get_trust_registry_service] = lambda: state.registry
    yield state
    app.dependency_overrides.clear()


def _decide_cap(world: World, cap: str, decision: str):
    return world.as_(REVIEWER).post(f"/api/v1/trust-review/capabilities/{cap}/decision",
                                    json={**APPROVAL_BODY, "decision": decision, "note": "reviewed"})


def _decide_org(world: World, org: str, decision: str):
    return world.as_(REVIEWER).post(f"/api/v1/trust-review/organizations/{org}/decision",
                                    json={**APPROVE, "decision": decision})


def _issuer(world: World) -> tuple[str, str]:
    org = world.active_org()
    cap = world.as_(ALICE).post(f"/api/v1/organizations/{org}/capabilities", json={
        "type": "ISSUER", "credentialTypes": ["UniversityAffiliationCredential"], "authorizations": authorizations(["UniversityAffiliationCredential"]), "purpose": "Cards",
        "issuerDid": DID}).json()["capabilityId"]
    return org, cap


def _status(world: World) -> TrustStatus | None:
    record = world.registry.get_trust_record(DID)
    return record.trust_status if record else None


def test_approval_registers_the_issuer_with_the_approved_types(world: World) -> None:
    org, cap = _issuer(world)
    assert _status(world) is None  # pending: nothing in the registry
    assert _decide_cap(world, cap, "APPROVE").status_code == 200
    record = world.registry.get_trust_record(DID)
    assert record.trust_status == TrustStatus.ACTIVE and record.trust_source == GOVERNANCE_SOURCE
    assert record.permitted_credential_types == ("UniversityAffiliationCredential",)
    assert dict(record.audit_metadata)["organizationId"] == org
    assert world.registry.evaluate_issuer_trust(issuer_did=DID, credential_types=["UniversityAffiliationCredential"]).is_trusted


def test_suspending_and_reinstating_follow_capability_and_organization(world: World) -> None:
    org, cap = _issuer(world)
    _decide_cap(world, cap, "APPROVE")
    _decide_cap(world, cap, "SUSPEND")
    assert _status(world) == TrustStatus.SUSPENDED
    _decide_cap(world, cap, "REINSTATE")
    assert _status(world) == TrustStatus.ACTIVE
    _decide_org(world, org, "SUSPEND")
    assert _status(world) == TrustStatus.SUSPENDED
    _decide_org(world, org, "REINSTATE")
    assert _status(world) == TrustStatus.ACTIVE
    _decide_org(world, org, "REVOKE")
    assert _status(world) == TrustStatus.REVOKED


def test_if_the_registry_cannot_be_updated_trust_is_not_kept(world: World) -> None:
    _, cap = _issuer(world)
    _decide_cap(world, cap, "APPROVE")

    def broken(*_args, **_kwargs):
        raise RuntimeError("registry down")

    world.registry.suspend_issuer = broken
    refused = _decide_cap(world, cap, "SUSPEND")
    assert refused.status_code >= 500
    # The decision was not stored either, so the reviewer sees ACTIVE and can retry.
    assert world.service._db["organization_capabilities"].find_one({"_id": cap})["status"] == "ACTIVE"


def test_a_rejection_changes_no_trust_and_a_manual_record_is_not_activated(world: World) -> None:
    world.registry.register_trusted_issuer(actor_id="admin", issuer_did=DID, organization_name="Hand made",
                                           permitted_credential_types=("X",))
    _, cap = _issuer(world)
    _decide_cap(world, cap, "REJECT")
    assert _status(world) == TrustStatus.ACTIVE
    bridge = GovernanceTrustBridge(world.registry)
    capability = world.service._db["organization_capabilities"].find_one({"_id": cap})
    organization = world.service._db["organizations"].find_one({"_id": capability["organizationId"]})
    assert bridge({**capability, "status": "ACTIVE"}, organization, "r") == "MANUAL_RECORD_LEFT"
    assert world.registry.get_trust_record(DID).permitted_credential_types == ("X",)
    assert bridge({**capability, "status": "SUSPENDED"}, organization, "r") == "SUSPENDED"  # narrowing is safe


def test_the_governance_view_lists_verified_organizations_without_evidence_text(world: World) -> None:
    org, cap = _issuer(world)
    _decide_cap(world, cap, "APPROVE")
    view = world.as_(AUDITOR).get("/api/v1/trust-registry/organizations")
    assert view.status_code == 200, view.text
    entry = next(item for item in view.json() if item["organizationId"] == org)
    assert entry["status"] == "VERIFIED" and entry["evidence"]["entityVerified"] is True
    assert entry["evidence"]["entitySources"] and entry["issuers"][0]["registryStatus"] == "active"
    assert [h["status"] for h in entry["issuers"][0]["history"]] == ["PENDING", "ACTIVE"]
    assert APPROVE["entityEvidence"] not in view.text and "by" not in entry["history"][0]
    assert world.as_(ALICE).get("/api/v1/trust-registry/organizations").status_code == 403


def test_unreviewed_applications_stay_out_of_the_view(world: World) -> None:
    made = world.as_(ALICE).post("/api/v1/organizations/applications", json={**APPLICATION, "legalName": "Pending Org"})
    assert made.status_code == 201
    names = [item["legalName"] for item in world.as_(AUDITOR).get("/api/v1/trust-registry/organizations").json()]
    assert "Pending Org" not in names
