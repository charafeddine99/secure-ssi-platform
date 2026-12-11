"""TASK 16: the trust review checks two separate facts by hand, from sources that fit the organization type."""

from __future__ import annotations

import pytest

from app.domain.organization import EVIDENCE_SOURCES, MINIMUM_EVIDENCE_LENGTH, OrganizationType
from app.main import app
from tests.unit.test_organizations import ALICE, APPLICATION, APPROVE, REVIEWER, REVIEWER_2, World
from tests.support.capability_evidence import authorizations


@pytest.fixture
def world():
    state = World()
    yield state
    app.dependency_overrides.clear()


def test_every_organization_type_names_sources_for_both_checks() -> None:
    assert set(EVIDENCE_SOURCES) == set(OrganizationType)
    for sources in EVIDENCE_SOURCES.values():
        assert sources["entity"] and sources["representative"]
    joined = str(EVIDENCE_SOURCES)
    for source in ("YÖK", "MERSİS", "Ticaret Sicili", "mevzuat", "DERBİS"):
        assert source in joined


def test_the_review_queue_shows_the_sources_for_the_type(world: World) -> None:
    world.as_(ALICE).post("/api/v1/organizations/applications", json={**APPLICATION, "organizationType": "COMPANY"})
    queue = world.as_(REVIEWER).get("/api/v1/trust-review/organizations").json()
    assert any("MERSİS" in s for s in queue[0]["entityEvidenceSources"])
    assert queue[0]["representativeEvidenceSources"]


@pytest.mark.parametrize("field", ["entityEvidence", "representativeEvidence"])
def test_approval_needs_real_evidence_for_each_check(world: World, field: str) -> None:
    org = world.as_(ALICE).post("/api/v1/organizations/applications", json=APPLICATION).json()["organizationId"]
    thin = world.as_(REVIEWER).post(f"/api/v1/trust-review/organizations/{org}/decision",
                                    json={**APPROVE, field: "x" * (MINIMUM_EVIDENCE_LENGTH - 1)})
    assert thin.status_code == 409 and thin.json()["error"]["code"] == "ORGANIZATION_STATE_CONFLICT"
    assert world.as_(ALICE).get("/api/v1/organizations/mine").json()[0]["organization"]["status"] == "PENDING_MANUAL_REVIEW"
    world.as_(REVIEWER).post(f"/api/v1/trust-review/organizations/{org}/decision", json=APPROVE)
    assert world.as_(REVIEWER_2).post(f"/api/v1/trust-review/organizations/{org}/decision", json=APPROVE).json()["status"] == "VERIFIED"


def test_rejection_does_not_need_evidence(world: World) -> None:
    org = world.as_(ALICE).post("/api/v1/organizations/applications", json=APPLICATION).json()["organizationId"]
    rejected = world.as_(REVIEWER).post(f"/api/v1/trust-review/organizations/{org}/decision", json={
        "decision": "REJECT", "entityVerified": False, "entityEvidence": "", "representativeVerified": False,
        "representativeEvidence": "", "note": "not found in any register"})
    assert rejected.status_code == 200 and rejected.json()["status"] == "REJECTED"


def test_organization_and_capability_status_stay_separate(world: World) -> None:
    org = world.active_org()
    cap = world.as_(ALICE).post(f"/api/v1/organizations/{org}/capabilities", json={
        "type": "ISSUER", "credentialTypes": ["UniversityDegree"], "authorizations": authorizations(["UniversityDegree"]), "purpose": "Diplomas",
        "issuerDid": "did:web:uni.example"}).json()
    assert cap["status"] == "PENDING"
    world.as_(REVIEWER).post(f"/api/v1/trust-review/organizations/{org}/decision", json={**APPROVE, "decision": "SUSPEND"})
    caps = world.as_(ALICE).get(f"/api/v1/organizations/{org}/capabilities").json()
    assert caps[0]["status"] == "PENDING"  # suspending the organization does not rewrite its capabilities
