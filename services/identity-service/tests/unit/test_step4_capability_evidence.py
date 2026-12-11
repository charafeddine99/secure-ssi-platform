"""STEP 4: issuer and verifier applications carry the evidence trust review needs, checked on the server.

An organization that exists may still not issue every credential type (scenario 8): each type needs its own
authorization, and the reviewer approves only what was checked. A verifier states its legal basis, retention,
privacy policy, contact and scope before it can be approved.
"""

import pytest

from app.domain.organization import OrganizationStateError, OrgPermission
from tests.support.capability_evidence import APPROVAL, DATA_PROTECTION, authorizations
from tests.unit.test_organization_authorization import ALICE, BOB, CAROL, REVIEWER, UNI_DID, Platform

ISSUE = OrgPermission.CREDENTIAL_ISSUE
DEGREE, TRANSCRIPT, LICENCE = "UniversityDegree", "UniversityTranscript", "MedicalLicenceCredential"


@pytest.fixture
def platform() -> Platform:
    return Platform()


def _issuer_request(platform: Platform, org: str, types: list[str], auths: list[dict] | None):
    return platform.service.request_capability(ALICE, org, "ISSUER", credential_types=types, purpose="diplomas",
                                               issuer_did=UNI_DID, authorizations=auths)


# ------------------------------------------------------------------ issuer
def test_an_issuer_request_without_authorizations_is_refused(platform: Platform) -> None:
    org = platform.org(ALICE, "Uni")
    with pytest.raises(OrganizationStateError, match="exactly one authorization"):
        _issuer_request(platform, org, [DEGREE], None)


def test_every_credential_type_needs_its_own_authorization(platform: Platform) -> None:
    org = platform.org(ALICE, "Uni")
    with pytest.raises(OrganizationStateError, match=f"missing: {LICENCE}"):
        _issuer_request(platform, org, [DEGREE, LICENCE], authorizations([DEGREE]))
    with pytest.raises(OrganizationStateError, match="not requested"):
        _issuer_request(platform, org, [DEGREE], authorizations([DEGREE, LICENCE]))


@pytest.mark.parametrize("bad", [
    {"credentialType": DEGREE, "basis": "WE_EXIST", "reference": "trade register"},
    {"credentialType": DEGREE, "basis": "ACCREDITATION", "reference": "x"},
    {"credentialType": DEGREE, "basis": "ACCREDITATION", "reference": " "},
])
def test_authorization_basis_and_reference_are_checked(platform: Platform, bad: dict) -> None:
    org = platform.org(ALICE, "Uni")
    with pytest.raises(OrganizationStateError):
        _issuer_request(platform, org, [DEGREE], [bad])


def test_a_duplicated_authorization_is_refused(platform: Platform) -> None:
    org = platform.org(ALICE, "Uni")
    with pytest.raises(OrganizationStateError, match="twice"):
        _issuer_request(platform, org, [DEGREE], authorizations([DEGREE]) * 2)


def test_approval_needs_the_authority_check_written_down(platform: Platform) -> None:
    org = platform.org(ALICE, "Uni")
    cap = _issuer_request(platform, org, [DEGREE], authorizations([DEGREE]))["_id"]
    with pytest.raises(OrganizationStateError, match="authorization behind each credential type"):
        platform.service.decide_capability(REVIEWER, cap, "APPROVE", "ok")
    with pytest.raises(OrganizationStateError):
        platform.service.decide_capability(REVIEWER, cap, "APPROVE", "ok", authority_verified=True,
                                           authority_evidence="ok")
    approved = platform.service.decide_capability(REVIEWER, cap, "APPROVE", "ok", **APPROVAL)
    assert approved["status"] == "ACTIVE" and approved["approval"]["reviewerId"] == REVIEWER.id


def test_a_real_university_issues_only_the_types_the_reviewer_approved(platform: Platform) -> None:
    """Scenario 8: existing is not enough; an unchecked credential type stays out."""
    org = platform.org(ALICE, "Uni")
    platform.join(ALICE, org, BOB, ["ISSUER_OPERATOR"])
    cap = _issuer_request(platform, org, [DEGREE, LICENCE], authorizations([DEGREE, LICENCE]))["_id"]
    approved = platform.service.decide_capability(REVIEWER, cap, "APPROVE", "medical licences not shown",
                                                  approved_credential_types=[DEGREE], **APPROVAL)
    assert approved["details"]["credentialTypes"] == [DEGREE]
    assert approved["details"]["requestedCredentialTypes"] == sorted([DEGREE, LICENCE])
    assert [a["credentialType"] for a in approved["details"]["authorizations"]] == [DEGREE]
    _organization, capability = platform.service.acting_scope(BOB, ISSUE)
    assert capability["details"]["credentialTypes"] == [DEGREE]


def test_the_reviewer_cannot_approve_types_that_were_not_asked_for(platform: Platform) -> None:
    org = platform.org(ALICE, "Uni")
    cap = _issuer_request(platform, org, [DEGREE], authorizations([DEGREE]))["_id"]
    for types in ([TRANSCRIPT], [], [DEGREE, TRANSCRIPT]):
        with pytest.raises(OrganizationStateError, match="asked for"):
            platform.service.decide_capability(REVIEWER, cap, "APPROVE", "ok", approved_credential_types=types,
                                               **APPROVAL)


def test_a_legacy_request_without_authorizations_cannot_be_approved(platform: Platform) -> None:
    org = platform.org(ALICE, "Uni")
    cap = _issuer_request(platform, org, [DEGREE], authorizations([DEGREE]))["_id"]
    platform.db["organization_capabilities"].update_one({"_id": cap}, {"$set": {"details.authorizations": []}})
    with pytest.raises(OrganizationStateError, match="requested again"):
        platform.service.decide_capability(REVIEWER, cap, "APPROVE", "ok", **APPROVAL)


# ------------------------------------------------------------------ verifier
def _verifier_request(platform: Platform, org: str, statement: dict | None):
    return platform.service.request_capability(
        CAROL, org, "VERIFIER", credential_types=[DEGREE], purpose="hiring checks", client_id="verify.corp.example",
        redirect_uris=["https://verify.corp.example/cb"], requested_claims=["degree"], data_protection=statement)


def test_a_verifier_without_a_data_protection_statement_is_refused(platform: Platform) -> None:
    org = platform.org(CAROL, "Corp")
    with pytest.raises(OrganizationStateError, match="legal basis"):
        _verifier_request(platform, org, None)


@pytest.mark.parametrize(("field", "value", "message"), [
    ("legalBasis", "BECAUSE", "legal basis"),
    ("retentionDays", -1, "days"),
    ("retentionDays", 99999, "days"),
    ("retentionDays", "30", "days"),
    ("privacyPolicyUrl", "http://verifier.example/privacy", "privacy policy"),
    ("privacyPolicyUrl", "javascript:alert(1)", "privacy policy"),
    ("controllerContact", "", "contact"),
    ("scope", "short", "scope"),
])
def test_each_part_of_the_statement_is_checked(platform: Platform, field: str, value: object, message: str) -> None:
    org = platform.org(CAROL, "Corp")
    with pytest.raises(OrganizationStateError, match=message):
        _verifier_request(platform, org, {**DATA_PROTECTION, field: value})


def test_a_verifier_approval_records_the_statement_and_the_check(platform: Platform) -> None:
    org = platform.org(CAROL, "Corp")
    cap = _verifier_request(platform, org, DATA_PROTECTION)
    assert cap["details"]["dataProtection"]["retentionDays"] == 30
    with pytest.raises(OrganizationStateError, match="data protection"):
        platform.service.decide_capability(REVIEWER, cap["_id"], "APPROVE", "ok")
    approved = platform.service.decide_capability(REVIEWER, cap["_id"], "APPROVE", "ok", **APPROVAL)
    assert approved["status"] == "ACTIVE" and approved["approval"]["authorityVerified"] is True


# ------------------------------------------------------------------ HTTP shape
def test_http_capability_request_validates_the_new_fields() -> None:
    from fastapi.testclient import TestClient

    from app.api.v1.dependencies import get_current_principal
    from app.api.v1.organizations import get_organization_service
    from app.main import app

    platform = Platform()
    org = platform.org(ALICE, "Uni")
    app.dependency_overrides.update({get_organization_service: lambda: platform.service,
                                     get_current_principal: lambda: ALICE})
    try:
        client = TestClient(app, raise_server_exceptions=False)
        url = f"/api/v1/organizations/{org}/capabilities"
        base = {"type": "ISSUER", "credentialTypes": [DEGREE], "purpose": "Diplomas", "issuerDid": "did:web:x.example"}
        assert client.post(url, json=base).status_code == 409  # no authorizations
        bad_basis = {**base, "authorizations": [{"credentialType": DEGREE, "basis": "EXISTS", "reference": "abc"}]}
        assert client.post(url, json=bad_basis).status_code == 422
        good = client.post(url, json={**base, "authorizations": authorizations([DEGREE])})
        assert good.status_code == 201, good.text
        assert good.json()["authorizations"][0]["basis"] == "OWN_RECORDS"
    finally:
        app.dependency_overrides.clear()
