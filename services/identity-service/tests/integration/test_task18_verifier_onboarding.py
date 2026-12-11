"""TASK 18: a verifier organization asks holders only for the types and claims its trust review approved."""

from __future__ import annotations

from collections.abc import Iterator

import pytest

from app.application.services.verifier_policy import request_outside_approval
from app.application.services.dcql_engine import build_dcql_query_from_types_and_fields
from app.domain.dcql import DcqlQuery
from app.domain.organization import OrganizationStateError
from app.main import app
from tests.integration.test_organization_verifier_routes import LEGACY_VERIFIER, REQUEST, Enforced
from tests.unit.test_organization_authorization import BOB, CAROL, Platform
from tests.support.capability_evidence import DATA_PROTECTION

QEAA = "QualifiedElectronicAttestationCredential"


@pytest.fixture
def world() -> Iterator[Enforced]:
    state = Enforced()
    yield state
    app.dependency_overrides.clear()


def _dcql(claims: list[list[str]] | None, types: list[str] | None = None) -> dict:
    credential: dict = {"id": "q1", "format": "ldp_vc", "meta": {"type_values": [QEAA] if types is None else types}}
    if claims is not None:
        credential["claims"] = [{"id": f"c{i}", "path": path} for i, path in enumerate(claims)]
    return {"credentials": [credential]}


def test_a_request_inside_the_approval_is_accepted(world: Enforced) -> None:
    made = world.as_(BOB).post("/api/v1/oid4vp/requests", json=REQUEST)
    assert made.status_code == 201, made.text


@pytest.mark.parametrize(("change", "reason"), [
    ({"requestedCredentialTypes": ["NationalIdCredential"]}, "Not approved for this verifier: NationalIdCredential"),
    ({"requestedFields": ["Sertifika Sahibi", "TC Kimlik No"]}, "Claim not approved"),
    ({"dcqlQuery": _dcql(None)}, "asks for the whole credential"),
    ({"dcqlQuery": _dcql([["credentialSubject", "Unvan"]], types=[])}, "names no credential type"),
    ({"dcqlQuery": _dcql([["credentialSubject", "nested", "Unvan"]])}, "Claim not approved"),
    ({"dcqlQuery": _dcql([["issuer"]])}, "Claim not approved"),
])
def test_requests_beyond_the_approval_are_refused_before_a_session_exists(world: Enforced, change: dict,
                                                                          reason: str) -> None:
    before = len(world.as_(BOB).get("/api/v1/oid4vp/requests").json()["items"])
    refused = world.as_(BOB).post("/api/v1/oid4vp/requests", json={**REQUEST, **change})
    assert refused.status_code == 403 and reason in refused.text
    assert len(world.as_(BOB).get("/api/v1/oid4vp/requests").json()["items"]) == before


def test_an_explicit_dcql_query_inside_the_approval_is_accepted(world: Enforced) -> None:
    made = world.as_(BOB).post("/api/v1/oid4vp/requests", json={
        **REQUEST, "dcqlQuery": _dcql([["credentialSubject", "Unvan"]])})
    assert made.status_code == 201, made.text


def test_a_global_verifier_role_has_no_unchecked_scope(world: Enforced) -> None:
    # STEP 1: there is no legacy account scope to fall back to, so nothing outside an approval gets through.
    refused = world.as_(LEGACY_VERIFIER).post("/api/v1/oid4vp/requests", json={
        **REQUEST, "requestedFields": ["anything"]})
    assert refused.status_code == 403


def test_a_verifier_capability_records_claims_and_needs_them_to_be_approved() -> None:
    platform = Platform()
    org = platform.org(CAROL, "Corp")
    bare = platform.service.request_capability(CAROL, org, "VERIFIER", credential_types=[QEAA], purpose="hiring",
                                               client_id="verify.corp.example",
                                               redirect_uris=["https://verify.corp.example/cb"], data_protection=DATA_PROTECTION)
    assert bare["details"]["requestedClaims"] == []
    with pytest.raises(OrganizationStateError, match="claim minimization"):
        platform.approve(bare["_id"])


@pytest.mark.parametrize("claims", [["a/b"], ["$.x"], ["-lead"], ["x" * 101], [f"c{i}" for i in range(31)]])
def test_claim_names_are_checked(claims: list[str]) -> None:
    platform = Platform()
    org = platform.org(CAROL, "Corp")
    with pytest.raises(OrganizationStateError):
        platform.service.request_capability(CAROL, org, "VERIFIER", credential_types=[QEAA], purpose="p",
                                            client_id="verify.corp.example",
                                            redirect_uris=["https://verify.corp.example/cb"], requested_claims=claims, data_protection=DATA_PROTECTION)


def test_the_policy_fails_closed_without_an_approval() -> None:
    query = build_dcql_query_from_types_and_fields([QEAA], ["Unvan"])
    assert request_outside_approval(query, [], []) != ""
    assert request_outside_approval(query, [QEAA], ["Unvan"]) == ""
    assert request_outside_approval(DcqlQuery.from_dict(_dcql([["credentialSubject", "Unvan"]])), [QEAA], ["Unvan"]) == ""
