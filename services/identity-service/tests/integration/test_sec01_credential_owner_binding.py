"""SEC-01 (second part): the OID4VCI credential endpoint must not let the caller choose the owner.

The bearer of an OID4VCI access token is not an authenticated platform user. Before the fix,
the endpoint passed ``owner_user_id`` / ``ownerUserId`` from the request body to
``_build_and_persist_credential``, which stores it as the owner when no wallet is bound to the
proven holder DID. In the default wiring the persistent issuance service stores the credential
first, so that branch did not run; without it (proof-service fallback) the body value would
reach the record. The endpoint now refuses the field and the service never takes an owner from
the caller. Synthetic keys and offers only.
"""

from __future__ import annotations

import time
from typing import Any

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from fastapi.testclient import TestClient

from app.application.services.oid4vci_service import build_holder_jwt_proof
from app.infrastructure.crypto.multibase import encode_base58_btc
from app.main import app

pytestmark = pytest.mark.usefixtures("legacy_accounts_migrated_to_organizations")

client = TestClient(app)
VICTIM = "user-sec01-victim"


def _login(role: str) -> dict[str, str]:
    password = {"issuer": "Issuer-Prototype-2026!", "holder": "Holder-Prototype-2026!"}[role]
    res = client.post("/api/v1/auth/token", json={"username": f"{role}@example.test", "password": password})
    assert res.status_code == 200, res.text
    return {"Authorization": f"Bearer {res.json()['accessToken']}"}


def _offer_and_token() -> tuple[str, str]:
    offer = client.post(
        "/api/v1/oid4vci/offers",
        json={
            "credentialConfigurationIds": ["UniversityAffiliationCredential"],
            "subjectData": {"degree": "Master of Science", "affiliation": "student",
                            "programCode": "SYN-SEC-0102", "graduationYear": 2026},
            "ttlSeconds": 1800,
        },
        headers=_login("issuer"),
    )
    assert offer.status_code == 201, offer.text
    token = client.post(
        "/api/v1/oid4vci/token",
        data={"grant_type": "urn:ietf:params:oauth:grant-type:pre-authorized_code",
              "pre-authorized_code": offer.json()["preAuthorizedCode"]},
    )
    assert token.status_code == 200, token.text
    return token.json()["access_token"], token.json()["c_nonce"]


def _own_key_proof(nonce: str) -> tuple[str, str]:
    """A valid JWT proof for a fresh did:key that has no platform wallet."""
    key = Ed25519PrivateKey.generate()
    raw = key.public_key().public_bytes(encoding=serialization.Encoding.Raw, format=serialization.PublicFormat.Raw)
    did = "did:key:" + encode_base58_btc(bytes([0xED, 0x01]) + raw)
    issuer = client.get("/api/v1/oid4vci/.well-known/openid-credential-issuer").json()["credential_issuer"]
    return did, build_holder_jwt_proof(holder_did=did, private_key=key, audience=issuer, nonce=nonce)


def _request(token: str, jwt: str, **extra: Any):
    return client.post(
        "/api/v1/oid4vci/credential",
        json={"credential_configuration_id": "UniversityAffiliationCredential",
              "proof": {"proof_type": "jwt", "jwt": jwt}, **extra},
        headers={"Authorization": f"Bearer {token}"},
    )


def _stored(manager: Any, credential_id: str) -> dict[str, Any] | None:
    return manager.database["credentials"].find_one({"credentialId": credential_id})


def _owned_by(manager: Any, owner: str) -> list[dict[str, Any]]:
    return list(manager.database["credentials"].find({"ownerUserId": owner}))


@pytest.mark.parametrize("field", ["owner_user_id", "ownerUserId"])
def test_client_supplied_owner_is_refused_and_nothing_is_stored(test_persistence_manager, field) -> None:
    token, nonce = _offer_and_token()
    _, jwt = _own_key_proof(nonce)
    res = _request(token, jwt, **{field: VICTIM})
    assert res.status_code == 400, res.text
    assert res.json()["error"] == "invalid_request"
    assert _owned_by(test_persistence_manager, VICTIM) == []


def test_refused_owner_attempt_does_not_burn_the_token(test_persistence_manager) -> None:
    token, nonce = _offer_and_token()
    _, jwt = _own_key_proof(nonce)
    assert _request(token, jwt, ownerUserId=VICTIM).status_code == 400
    retry = _request(token, jwt)
    assert retry.status_code == 200, retry.text


def test_credential_for_a_wallet_less_did_has_no_owner(test_persistence_manager) -> None:
    token, nonce = _offer_and_token()
    did, jwt = _own_key_proof(nonce)
    res = _request(token, jwt)
    assert res.status_code == 200, res.text
    credential = res.json()["credential"]
    assert credential["credentialSubject"]["id"] == did
    stored = _stored(test_persistence_manager, credential["id"])
    assert stored is not None
    assert stored.get("ownerUserId") in (None, "")
    assert stored.get("walletId") in (None, "")


def test_owner_follows_the_wallet_bound_to_the_proven_did(test_persistence_manager) -> None:
    token, nonce = _offer_and_token()
    holder = _login("holder")
    wallet = client.post("/api/v1/wallets", json={}, headers=holder)
    if wallet.status_code == 401 and "ACCESS_TOKEN_REVOKED" in wallet.text:
        # An earlier test ended the fixture holder's sessions; revocation compares whole
        # seconds, so a token issued in that same second counts as revoked. Sign in again.
        time.sleep(1.5)
        holder = _login("holder")
        wallet = client.post("/api/v1/wallets", json={}, headers=holder)
    assert wallet.status_code == 201, wallet.text
    wallet_id, holder_did = wallet.json()["walletId"], wallet.json()["holderDid"]
    issuer = client.get("/api/v1/oid4vci/.well-known/openid-credential-issuer").json()["credential_issuer"]
    proof = client.post("/api/v1/oid4vci/holder-proof",
                        json={"walletId": wallet_id, "audience": issuer, "nonce": nonce}, headers=holder)
    assert proof.status_code == 200, proof.text
    res = _request(token, proof.json()["jwt"], wallet_id=wallet_id)
    assert res.status_code == 200, res.text
    stored = _stored(test_persistence_manager, res.json()["credential"]["id"])
    assert stored is not None
    assert stored["walletId"] == wallet_id
    owner = test_persistence_manager.database["holder_wallets"].find_one({"walletId": wallet_id})
    expected_owner = (owner or {}).get("ownerUserId")
    assert expected_owner and stored["ownerUserId"] == expected_owner
    assert res.json()["credential"]["credentialSubject"]["id"] == holder_did
