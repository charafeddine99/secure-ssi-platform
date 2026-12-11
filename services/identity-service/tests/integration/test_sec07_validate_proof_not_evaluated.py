"""SEC-07: /credentials/validate checks the profile only, so it must never report a proof as valid.

Before the fix, checks.proofValid was true for every credential that passed the profile, including
unsigned ones and ones whose signature does not match, while the signature was never evaluated.
An integration reading that field would take an unverified credential for a verified one.
"""

from __future__ import annotations

import copy

from fastapi.testclient import TestClient

from tests.integration.test_credential_api import (  # noqa: F401  (client is a fixture)
    SIGNED_PATH,
    UNSIGNED_PATH,
    client,
    load_json,
    sign,
)
import pytest

pytestmark = pytest.mark.usefixtures("legacy_accounts_migrated_to_organizations")


def validate(client: TestClient, credential: dict) -> dict:
    response = client.post("/api/v1/credentials/validate", json={"credential": credential})
    assert response.status_code == 200
    return response.json()


def verify(client: TestClient, credential: dict) -> dict:
    response = client.post("/api/v1/credentials/verify", json={"credential": credential})
    assert response.status_code == 200
    return response.json()


def test_unsigned_credential_is_never_reported_with_a_valid_proof(client: TestClient) -> None:
    body = validate(client, load_json(UNSIGNED_PATH))
    assert body["valid"] is True  # the profile is fine
    assert body["checks"]["proofValid"] is None  # not evaluated, never true
    assert body["checks"]["proofStructureValid"] is None  # there is no proof
    assert body["cryptographicVerificationPerformed"] is False


def test_forged_signature_is_not_reported_valid_by_validate_and_still_fails_verify(client: TestClient) -> None:
    forged = copy.deepcopy(sign(client))
    forged["credentialSubject"]["degree"] = "Doctor of Philosophy"  # proof no longer matches the content

    body = validate(client, forged)
    assert body["valid"] is True  # profile and proof structure are fine...
    assert body["checks"]["proofValid"] is None  # ...but the signature was not evaluated
    assert body["checks"]["proofStructureValid"] is True
    assert body["cryptographicVerificationPerformed"] is False

    verified = verify(client, forged)  # /verify behaviour is unchanged: it rejects the forgery
    assert verified["valid"] is False


def test_genuine_signed_credential_still_verifies_and_validate_still_does_not_claim_it(client: TestClient) -> None:
    signed = sign(client)
    assert validate(client, signed)["checks"]["proofValid"] is None
    verified = verify(client, signed)
    assert verified["valid"] is True and all(verified["checks"].values())


def test_malformed_proof_is_reported_as_a_structure_failure(client: TestClient) -> None:
    credential = load_json(SIGNED_PATH)
    credential["proof"]["proofValue"] = "not-multibase"
    body = validate(client, credential)
    assert body["valid"] is False
    assert "INVALID_PROOF_VALUE" in body["errors"]
    assert body["checks"]["proofValid"] is None
    assert body["checks"]["proofStructureValid"] is False


def test_another_profile_failure_does_not_vouch_for_the_proof_structure(client: TestClient) -> None:
    credential = load_json(SIGNED_PATH)
    credential["@context"] = ["invalid"]
    body = validate(client, credential)
    assert body["valid"] is False and "UNSUPPORTED_CONTEXT" in body["errors"]
    assert body["checks"]["proofValid"] is None
    assert body["checks"]["proofStructureValid"] is None  # not looked at, so not claimed


def test_no_check_in_a_validate_response_is_true_for_the_proof() -> None:
    """Schema-level guard: the validate response cannot carry proofValid=true at all."""
    from app.schemas.credential_api import CredentialValidationChecksResponse

    fields = CredentialValidationChecksResponse.model_fields
    assert fields["proof_valid"].annotation is type(None)
