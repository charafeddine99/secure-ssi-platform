"""SEC-01 end to end: the OID4VCI credential endpoint with an ``ldp_vp`` key proof.

Offer -> token -> credential request whose proof is an ldp_vp presentation signed with a
synthetic Ed25519 did:key over the eddsa-jcs-2022 signing input. A valid proof issues a
credential bound to that DID; a forged, foreign-key or replayed proof is refused with the
OID4VCI error codes.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from fastapi.testclient import TestClient

from app.infrastructure.crypto.jcs_canonicalizer import JcsCanonicalizer
from app.infrastructure.crypto.multibase import encode_base58_btc
from app.main import app
import pytest

pytestmark = pytest.mark.usefixtures("legacy_accounts_migrated_to_organizations")

client = TestClient(app)
ISSUER_PASSWORD = "Issuer-Prototype-2026!"


def _issuer_headers() -> dict[str, str]:
    res = client.post("/api/v1/auth/token", json={"username": "issuer@example.test", "password": ISSUER_PASSWORD})
    assert res.status_code == 200, res.text
    return {"Authorization": f"Bearer {res.json()['accessToken']}"}


def _offer_and_token() -> tuple[str, str]:
    offer = client.post(
        "/api/v1/oid4vci/offers",
        json={
            "credentialConfigurationIds": ["UniversityAffiliationCredential"],
            "subjectData": {"degree": "Master of Science", "affiliation": "student",
                            "programCode": "SYN-SEC-0101", "graduationYear": 2026},
            "ttlSeconds": 1800,
        },
        headers=_issuer_headers(),
    )
    assert offer.status_code == 201, offer.text
    token = client.post(
        "/api/v1/oid4vci/token",
        data={"grant_type": "urn:ietf:params:oauth:grant-type:pre-authorized_code",
              "pre-authorized_code": offer.json()["preAuthorizedCode"]},
    )
    assert token.status_code == 200, token.text
    return token.json()["access_token"], token.json()["c_nonce"]


def _holder() -> tuple[Ed25519PrivateKey, str, str]:
    key = Ed25519PrivateKey.generate()
    raw = key.public_key().public_bytes(encoding=serialization.Encoding.Raw, format=serialization.PublicFormat.Raw)
    multibase = encode_base58_btc(b"\xed\x01" + raw)
    did = f"did:key:{multibase}"
    return key, did, f"{did}#{multibase}"


def _ldp_vp(key: Ed25519PrivateKey, did: str, vm: str, challenge: str, *, domain: str) -> dict[str, Any]:
    vp = {"@context": ["https://www.w3.org/ns/credentials/v2"], "type": ["VerifiablePresentation"], "holder": did}
    proof = {
        "type": "DataIntegrityProof", "cryptosuite": "eddsa-jcs-2022",
        "created": datetime.now(UTC).replace(microsecond=0).isoformat().replace("+00:00", "Z"),
        "verificationMethod": vm, "proofPurpose": "authentication", "domain": domain, "challenge": challenge,
    }
    signing_input = JcsCanonicalizer().create_signing_input(vp, {**proof, "@context": vp["@context"]})
    return {**vp, "proof": {**proof, "proofValue": encode_base58_btc(key.sign(signing_input))}}


def _credential(token: str, ldp_vp: dict[str, Any]):
    return client.post(
        "/api/v1/oid4vci/credential",
        json={"credential_configuration_id": "UniversityAffiliationCredential",
              "proof": {"proof_type": "ldp_vp", "ldp_vp": ldp_vp}},
        headers={"Authorization": f"Bearer {token}"},
    )


def _issuer_identifier() -> str:
    return client.get("/api/v1/oid4vci/.well-known/openid-credential-issuer").json()["credential_issuer"]


def test_valid_ldp_vp_proof_issues_a_credential_bound_to_the_proven_did() -> None:
    token, nonce = _offer_and_token()
    key, did, vm = _holder()
    res = _credential(token, _ldp_vp(key, did, vm, nonce, domain=_issuer_identifier()))
    assert res.status_code == 200, res.text
    assert res.json()["credential"]["credentialSubject"]["id"] == did


def test_forged_ldp_vp_signature_is_refused_by_the_endpoint() -> None:
    token, nonce = _offer_and_token()
    key, did, vm = _holder()
    vp = _ldp_vp(key, did, vm, nonce, domain=_issuer_identifier())
    vp["proof"]["proofValue"] = encode_base58_btc(b"\x07" * 64)
    res = _credential(token, vp)
    assert res.status_code == 400
    assert res.json()["error"] == "invalid_proof"


def test_ldp_vp_signed_by_a_key_the_holder_does_not_control_is_refused() -> None:
    token, nonce = _offer_and_token()
    _, did, vm = _holder()
    res = _credential(token, _ldp_vp(Ed25519PrivateKey.generate(), did, vm, nonce, domain=_issuer_identifier()))
    assert res.status_code == 400
    assert res.json()["error"] == "invalid_proof"


def test_ldp_vp_for_another_audience_is_refused() -> None:
    token, nonce = _offer_and_token()
    key, did, vm = _holder()
    res = _credential(token, _ldp_vp(key, did, vm, nonce, domain="https://other-issuer.example"))
    assert res.status_code == 400
    assert res.json()["error"] == "invalid_proof"


def test_replayed_ldp_vp_proof_is_refused() -> None:
    token, nonce = _offer_and_token()
    key, did, vm = _holder()
    vp = _ldp_vp(key, did, vm, nonce, domain=_issuer_identifier())
    assert _credential(token, vp).status_code == 200
    token2, _ = _offer_and_token()
    replay = _credential(token2, vp)
    assert replay.status_code == 400
    assert replay.json()["error"] == "invalid_nonce"
