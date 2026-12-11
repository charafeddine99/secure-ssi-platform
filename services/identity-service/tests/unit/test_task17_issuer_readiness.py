"""TASK 17: an issuer's legal approval and its technical set-up are separate checks; both must pass to issue."""

from __future__ import annotations

import pytest

from app.api.v1 import organizations as routes
from app.application.services.oid4vci_service import CREDENTIAL_PROFILE_METADATA
from app.main import app
from tests.unit.test_organizations import ALICE, APPROVE, REVIEWER, World
from tests.support.capability_evidence import APPROVAL_BODY, DATA_PROTECTION, authorizations

SERVED = "did:web:uni.example"
PROFILE = "UniversityAffiliationCredential"


@pytest.fixture
def world():
    state = World()
    state.service._signing_check = lambda did: did == SERVED  # stands in for the KMS: yes/no, no key material
    state.service._supported_types = frozenset(CREDENTIAL_PROFILE_METADATA)
    yield state
    app.dependency_overrides.clear()


def _request(world: World, org: str, did: str | None = SERVED, types: list[str] | None = None) -> dict:
    body = {"type": "ISSUER", "credentialTypes": types or [PROFILE], "purpose": "Affiliation cards",
            "authorizations": authorizations(types or [PROFILE])}
    if did is not None:
        body["issuerDid"] = did
    answer = world.as_(ALICE).post(f"/api/v1/organizations/{org}/capabilities", json=body)
    assert answer.status_code == 201, answer.text
    return answer.json()


def _checks(capability: dict) -> dict[str, bool]:
    return {item["check"]: item["passed"] for item in capability["readiness"]["checks"]}


def test_a_pending_capability_is_technically_set_up_but_not_legally_approved(world: World) -> None:
    capability = _request(world, world.active_org())
    checks = _checks(capability)
    assert checks == {"LEGAL_APPROVAL": False, "DID_WEB_IDENTIFIER": True, "SIGNING_KEY": True,
                      "CREDENTIAL_PROFILES": True, "STATUS_LIST": True}
    assert capability["readiness"]["ready"] is False
    kinds = {item["check"]: item["kind"] for item in capability["readiness"]["checks"]}
    assert kinds["LEGAL_APPROVAL"] == "LEGAL" and {kinds[k] for k in kinds if k != "LEGAL_APPROVAL"} == {"TECHNICAL"}


def test_approval_completes_the_legal_side_and_the_issuer_is_ready(world: World) -> None:
    org = world.active_org()
    capability = _request(world, org)
    decided = world.as_(REVIEWER).post(f"/api/v1/trust-review/capabilities/{capability['capabilityId']}/decision",
                                       json={**APPROVAL_BODY, "decision": "APPROVE", "note": "checked"})
    assert decided.status_code == 200
    listed = world.as_(ALICE).get(f"/api/v1/organizations/{org}/capabilities").json()[0]
    assert listed["status"] == "ACTIVE" and listed["readiness"]["ready"] is True


def test_legal_approval_does_not_make_a_missing_key_ready(world: World) -> None:
    org = world.active_org()
    capability = _request(world, org, did="did:web:nokey.example")
    world.as_(REVIEWER).post(f"/api/v1/trust-review/capabilities/{capability['capabilityId']}/decision",
                             json={**APPROVAL_BODY, "decision": "APPROVE", "note": "legal checks only"})
    listed = world.as_(ALICE).get(f"/api/v1/organizations/{org}/capabilities").json()[0]
    assert listed["status"] == "ACTIVE" and listed["readiness"]["ready"] is False
    signing = next(i for i in listed["readiness"]["checks"] if i["check"] == "SIGNING_KEY")
    assert signing["passed"] is False and "owner step" in signing["detail"]


def test_unpublished_credential_types_are_named(world: World) -> None:
    capability = _request(world, world.active_org(), types=[PROFILE, "MadeUpCredential"])
    profiles = next(i for i in capability["readiness"]["checks"] if i["check"] == "CREDENTIAL_PROFILES")
    assert profiles["passed"] is False and "MadeUpCredential" in profiles["detail"]


def test_no_identifier_fails_every_technical_check_that_needs_it(world: World) -> None:
    checks = _checks(_request(world, world.active_org(), did=None))
    assert not checks["DID_WEB_IDENTIFIER"] and not checks["SIGNING_KEY"] and not checks["STATUS_LIST"]


def test_unanswered_checks_fail_closed(world: World) -> None:
    world.service._signing_check = None
    world.service._supported_types = None
    checks = _checks(_request(world, world.active_org()))
    assert checks["SIGNING_KEY"] is False and checks["CREDENTIAL_PROFILES"] is False


def test_the_trust_review_queue_shows_readiness_and_verifiers_have_none(world: World) -> None:
    org = world.active_org()
    _request(world, org)
    world.as_(ALICE).post(f"/api/v1/organizations/{org}/capabilities", json={
        "type": "VERIFIER", "credentialTypes": [PROFILE], "dataProtection": DATA_PROTECTION, "purpose": "Door access",
        "clientId": "uni-door", "redirectUris": ["https://door.uni.example/cb"]})
    queue = world.as_(REVIEWER).get("/api/v1/trust-review/capabilities").json()
    by_type = {row["type"]: row for row in queue}
    assert by_type["ISSUER"]["readiness"]["checks"] and by_type["VERIFIER"].get("readiness") is None


def test_readiness_never_carries_key_material() -> None:
    source = routes.__file__
    text = open(source, encoding="utf-8").read()
    assert "get_issuer_signing_check" in text
    from app.api.v1 import dependencies
    check = dependencies.get_issuer_signing_check()
    assert check("did:web:not-served.example") is False  # a bool, not a key handle
