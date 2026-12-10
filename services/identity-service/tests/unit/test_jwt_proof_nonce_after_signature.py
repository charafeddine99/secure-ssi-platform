"""OID4VCI JWT proof: the c_nonce is consumed only after the proof's signature verifies.

Before, the nonce was consumed before the signature was checked, so any proof that carried a
holder's nonce, even one signed with the wrong key, burned it and the holder had to fetch a new
one. Moving consumption after the checks opens no replay window: consumption is still a single
atomic conditional write, so of several valid proofs for one nonce exactly one is accepted, on
one instance or across two instances sharing the store.
"""

from __future__ import annotations

import threading

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from app.application.services.oid4vci_service import build_holder_jwt_proof
from app.domain.oid4vci import InvalidNonceError, InvalidProofError
from app.infrastructure.crypto.multibase import encode_base58_btc
from tests.unit.test_sec02_oid4vci_shared_state import instance, shared_store

AUDIENCE = "https://issuer.example"


def holder() -> tuple[Ed25519PrivateKey, str]:
    key = Ed25519PrivateKey.generate()
    raw = key.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
    return key, "did:key:" + encode_base58_btc(bytes([0xED, 0x01]) + raw)


def proof(key: Ed25519PrivateKey, did: str, nonce: str) -> dict:
    jwt = build_holder_jwt_proof(holder_did=did, private_key=key, audience=AUDIENCE, nonce=nonce)
    return {"proof_type": "jwt", "jwt": jwt}


def test_a_forged_proof_does_not_burn_the_holders_nonce() -> None:
    service = instance(shared_store())
    nonce = service.generate_c_nonce()["c_nonce"]
    key, did = holder()
    attacker_key, _ = holder()

    with pytest.raises(InvalidProofError):  # claims the holder's DID, signed with another key
        service.validate_holder_proof(proof(attacker_key, did, nonce))

    assert service.validate_holder_proof(proof(key, did, nonce)) == did  # nonce still usable


def test_a_tampered_proof_does_not_burn_the_nonce() -> None:
    service = instance(shared_store())
    nonce = service.generate_c_nonce()["c_nonce"]
    key, did = holder()
    good = proof(key, did, nonce)
    header, payload, signature = good["jwt"].split(".")
    bad_signature = ("A" if signature[0] != "A" else "B") + signature[1:]
    with pytest.raises(InvalidProofError):
        service.validate_holder_proof({"proof_type": "jwt", "jwt": f"{header}.{payload}.{bad_signature}"})
    assert service.validate_holder_proof(good) == did


def test_a_valid_proof_is_accepted_once_and_its_replay_is_refused() -> None:
    service = instance(shared_store())
    nonce = service.generate_c_nonce()["c_nonce"]
    key, did = holder()
    accepted = proof(key, did, nonce)
    assert service.validate_holder_proof(accepted) == did
    with pytest.raises(InvalidNonceError):
        service.validate_holder_proof(accepted)
    with pytest.raises(InvalidNonceError):  # a newly signed proof for the used nonce too
        service.validate_holder_proof(proof(key, did, nonce))


def test_an_unknown_nonce_is_still_refused_after_a_valid_signature() -> None:
    service = instance(shared_store())
    key, did = holder()
    with pytest.raises(InvalidNonceError):
        service.validate_holder_proof(proof(key, did, "never-issued-nonce-value-000000000000"))


def test_parallel_valid_proofs_across_two_instances_succeed_once() -> None:
    store = shared_store()
    first, second = instance(store), instance(store)
    nonce = first.generate_c_nonce()["c_nonce"]
    key, did = holder()
    proofs = [proof(key, did, nonce) for _ in range(20)]  # distinct, all valid
    outcomes: list[str] = []
    barrier = threading.Barrier(20, timeout=5)

    def run(index: int) -> None:
        barrier.wait()
        try:
            (first if index % 2 else second).validate_holder_proof(proofs[index])
            outcomes.append("ok")
        except InvalidNonceError:
            outcomes.append("refused")

    threads = [threading.Thread(target=run, args=(i,)) for i in range(20)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(10)
    assert outcomes.count("ok") == 1 and outcomes.count("refused") == 19


def test_a_proof_bound_to_another_access_token_nonce_does_not_burn_it() -> None:
    service = instance(shared_store())
    bound = service.generate_c_nonce()["c_nonce"]
    other = service.generate_c_nonce()["c_nonce"]
    key, did = holder()
    from app.infrastructure.persistence.oid4vci_transient_store import digest

    with pytest.raises(InvalidNonceError):
        service.validate_holder_proof(proof(key, did, other), expected_nonce_sha256=digest(bound))
    # neither nonce was consumed by the refused attempt
    assert service.validate_holder_proof(proof(key, did, bound), expected_nonce_sha256=digest(bound)) == did
    assert service.validate_holder_proof(proof(key, did, other)) == did
