"""SEC-01: the OID4VCI ``ldp_vp`` key proof must be verified cryptographically.

Every test goes through ``Oid4vciService.validate_holder_proof`` with ``proof_type`` set to
``ldp_vp`` (the code path SEC-01 named), using freshly generated synthetic Ed25519 keys and
presentations signed here with ``cryptography`` over the eddsa-jcs-2022 signing input.
No real user key or credential is used.
"""

from __future__ import annotations

import copy
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from app.application.services import oid4vci_di_vp_proof
from app.application.services.oid4vci_service import Oid4vciService
from app.domain.oid4vci import InvalidNonceError, InvalidProofError, UnsupportedProofTypeError
from app.infrastructure.crypto.jcs_canonicalizer import JcsCanonicalizer
from app.infrastructure.crypto.multibase import encode_base58_btc

ISSUER = "http://localhost:8001"
VC2 = "https://www.w3.org/ns/credentials/v2"


class Holder:
    def __init__(self, multicodec: bytes = b"\xed\x01") -> None:
        self.key = Ed25519PrivateKey.generate()
        raw = self.key.public_key().public_bytes(
            encoding=serialization.Encoding.Raw, format=serialization.PublicFormat.Raw
        )
        self.multibase = encode_base58_btc(multicodec + raw)
        self.did = f"did:key:{self.multibase}"
        self.vm = f"{self.did}#{self.multibase}"


def _now() -> str:
    return datetime.now(UTC).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def sign_vp(
    holder: Holder,
    challenge: str | None,
    *,
    domain: str = ISSUER,
    signing_key: Ed25519PrivateKey | None = None,
    document: dict[str, Any] | None = None,
    proof_overrides: dict[str, Any] | None = None,
    drop_proof_fields: tuple[str, ...] = (),
) -> dict[str, Any]:
    """Build an ldp_vp signed exactly as eddsa-jcs-2022 requires."""
    vp = document if document is not None else {
        "@context": [VC2],
        "type": ["VerifiablePresentation"],
        "holder": holder.did,
    }
    proof: dict[str, Any] = {
        "type": "DataIntegrityProof",
        "cryptosuite": "eddsa-jcs-2022",
        "created": _now(),
        "verificationMethod": holder.vm,
        "proofPurpose": "authentication",
        "domain": domain,
    }
    if challenge is not None:
        proof["challenge"] = challenge
    proof.update(proof_overrides or {})
    for field in drop_proof_fields:
        proof.pop(field, None)
    options = dict(proof)
    options["@context"] = vp.get("@context")
    signing_input = JcsCanonicalizer().create_signing_input(vp, options)
    proof["proofValue"] = encode_base58_btc((signing_key or holder.key).sign(signing_input))
    return {**vp, "proof": proof}


@pytest.fixture()
def service() -> Oid4vciService:
    return Oid4vciService(
        offer_repository=None,  # type: ignore[arg-type]
        credential_repository=None,  # type: ignore[arg-type]
        audit_repository=None,  # type: ignore[arg-type]
        status_list_service=None,  # type: ignore[arg-type]
        credential_issuance_service=None,  # type: ignore[arg-type]
        base_issuer_url=ISSUER,
    )


@pytest.fixture()
def holder() -> Holder:
    return Holder()


def submit(service: Oid4vciService, vp: Any, nonce: str | None) -> str:
    return service.validate_holder_proof({"proof_type": "ldp_vp", "ldp_vp": vp}, expected_nonce=nonce)


def nonce_of(service: Oid4vciService) -> str:
    return service.generate_c_nonce()["c_nonce"]


def is_unused(service: Oid4vciService, nonce: str) -> bool:
    return service.transient_store.nonce_state(nonce)["consumed"] is False


# 1. valid proof ------------------------------------------------------------------------------
def test_valid_ldp_vp_is_accepted_and_returns_the_verified_holder(service, holder) -> None:
    nonce = nonce_of(service)
    assert submit(service, sign_vp(holder, nonce), nonce) == holder.did
    assert service.transient_store.nonce_state(nonce)["consumed"] is True  # consumed only after verification


def test_holder_field_is_optional_and_binding_comes_from_the_verification_method(service, holder) -> None:
    nonce = nonce_of(service)
    vp = sign_vp(holder, nonce, document={"@context": [VC2], "type": ["VerifiablePresentation"]})
    assert submit(service, vp, nonce) == holder.did


def test_proof_may_be_sent_as_a_single_element_array(service, holder) -> None:
    nonce = nonce_of(service)
    vp = sign_vp(holder, nonce)
    vp["proof"] = [vp["proof"]]
    assert submit(service, vp, nonce) == holder.did


# The SEC-01 exploit: a structurally perfect proof with a made-up signature used to pass.
def test_structurally_valid_proof_with_a_forged_signature_is_rejected(service, holder) -> None:
    nonce = nonce_of(service)
    vp = sign_vp(holder, nonce)
    vp["proof"]["proofValue"] = encode_base58_btc(b"\x01" * 64)
    with pytest.raises(InvalidProofError, match="signature is invalid"):
        submit(service, vp, nonce)
    assert is_unused(service, nonce)


# 2. signature changed -------------------------------------------------------------------------
def test_changed_signature_bytes_are_rejected(service, holder) -> None:
    nonce = nonce_of(service)
    vp = sign_vp(holder, nonce)
    value = vp["proof"]["proofValue"]
    vp["proof"]["proofValue"] = value[:-3] + ("2" if value[-3] != "2" else "3") + value[-2:]
    with pytest.raises(InvalidProofError):
        submit(service, vp, nonce)


# 3. content changed after signing -------------------------------------------------------------
@pytest.mark.parametrize(
    "mutate",
    [
        lambda vp: vp.__setitem__("id", "urn:uuid:added-after-signing"),
        lambda vp: vp["type"].append("ExtraType"),
        lambda vp: vp["proof"].__setitem__("expires", "2999-01-01T00:00:00Z"),
    ],
    ids=["presentation-field-added", "presentation-type-changed", "proof-option-changed"],
)
def test_content_changed_after_signing_is_rejected(service, holder, mutate) -> None:
    nonce = nonce_of(service)
    vp = sign_vp(holder, nonce)
    mutate(vp)
    with pytest.raises(InvalidProofError):
        submit(service, vp, nonce)


# 4. wrong public key --------------------------------------------------------------------------
def test_proof_signed_by_another_key_is_rejected(service, holder) -> None:
    nonce = nonce_of(service)
    vp = sign_vp(holder, nonce, signing_key=Ed25519PrivateKey.generate())
    with pytest.raises(InvalidProofError, match="signature is invalid"):
        submit(service, vp, nonce)


# 5. wrong holder / controller -----------------------------------------------------------------
def test_holder_that_is_not_the_key_controller_is_rejected(service, holder) -> None:
    other = Holder()
    nonce = nonce_of(service)
    vp = sign_vp(holder, nonce, document={"@context": [VC2], "type": ["VerifiablePresentation"], "holder": other.did})
    with pytest.raises(InvalidProofError, match="controller"):
        submit(service, vp, nonce)


def test_verification_method_of_another_did_is_rejected(service, holder) -> None:
    other = Holder()
    nonce = nonce_of(service)
    # Holder's DID with the other key's fragment: not listed under authentication.
    vp = sign_vp(holder, nonce, proof_overrides={"verificationMethod": f"{holder.did}#{other.multibase}"})
    with pytest.raises(InvalidProofError, match="authentication"):
        submit(service, vp, nonce)


# 6. wrong challenge ---------------------------------------------------------------------------
def test_challenge_that_is_not_the_issued_c_nonce_is_rejected(service, holder) -> None:
    nonce = nonce_of(service)
    other_nonce = nonce_of(service)
    with pytest.raises(InvalidNonceError):
        submit(service, sign_vp(holder, other_nonce), nonce)
    assert is_unused(service, nonce) and is_unused(service, other_nonce)


# 7. missing challenge -------------------------------------------------------------------------
def test_missing_challenge_is_rejected(service, holder) -> None:
    nonce = nonce_of(service)
    with pytest.raises(InvalidNonceError):
        submit(service, sign_vp(holder, None), nonce)


# 8. replay ------------------------------------------------------------------------------------
def test_replayed_proof_is_rejected(service, holder) -> None:
    nonce = nonce_of(service)
    vp = sign_vp(holder, nonce)
    assert submit(service, vp, nonce) == holder.did
    with pytest.raises(InvalidNonceError, match="replay"):
        submit(service, copy.deepcopy(vp), nonce)


def test_challenge_the_issuer_never_issued_is_rejected(service, holder) -> None:
    with pytest.raises(InvalidNonceError):
        submit(service, sign_vp(holder, "made-up-challenge-value-0123456789"), None)


def test_expired_c_nonce_is_rejected(service, holder) -> None:
    nonce = nonce_of(service)
    service.transient_store.put_nonce(nonce + "-expired", expires_at=datetime.now(UTC) - timedelta(seconds=1))
    nonce = nonce + "-expired"
    with pytest.raises(InvalidNonceError, match="expired"):
        submit(service, sign_vp(holder, nonce), nonce)


# 9. unsupported proof type --------------------------------------------------------------------
@pytest.mark.parametrize("proof_type", ["Ed25519Signature2020", "JsonWebSignature2020", None])
def test_unsupported_data_integrity_proof_type_is_rejected(service, holder, proof_type) -> None:
    nonce = nonce_of(service)
    vp = sign_vp(holder, nonce, proof_overrides={"type": proof_type})
    with pytest.raises(InvalidProofError, match="proof type"):
        submit(service, vp, nonce)


def test_unknown_top_level_proof_type_is_rejected(service, holder) -> None:
    nonce = nonce_of(service)
    with pytest.raises(UnsupportedProofTypeError):
        service.validate_holder_proof({"proof_type": "di_vp_unknown", "ldp_vp": sign_vp(holder, nonce)}, expected_nonce=nonce)


# 10. unsupported cryptosuite / algorithm ------------------------------------------------------
@pytest.mark.parametrize("suite", ["eddsa-rdfc-2022", "ecdsa-jcs-2019", "eddsa-2022", None])
def test_unsupported_cryptosuite_is_rejected(service, holder, suite) -> None:
    nonce = nonce_of(service)
    vp = sign_vp(holder, nonce, proof_overrides={"cryptosuite": suite})
    with pytest.raises(InvalidProofError, match="cryptosuite"):
        submit(service, vp, nonce)


def test_non_ed25519_did_key_is_rejected(service) -> None:
    secp = Holder(multicodec=b"\xe7\x01")  # secp256k1 multicodec prefix around a 32-byte value
    nonce = nonce_of(service)
    with pytest.raises(InvalidProofError):
        submit(service, sign_vp(secp, nonce), nonce)


# 11. missing or broken proof ------------------------------------------------------------------
@pytest.mark.parametrize(
    "breaker",
    [
        lambda vp: vp.pop("proof"),
        lambda vp: vp.__setitem__("proof", "not-an-object"),
        lambda vp: vp.__setitem__("proof", [vp["proof"], vp["proof"]]),
        lambda vp: vp["proof"].pop("proofValue"),
        lambda vp: vp["proof"].__setitem__("proofValue", "u" + vp["proof"]["proofValue"][1:]),
        lambda vp: vp["proof"].__setitem__("proofValue", "z0OIl"),
        lambda vp: vp["proof"].__setitem__("proofValue", encode_base58_btc(b"\x00" * 10)),
        lambda vp: vp["proof"].pop("verificationMethod"),
    ],
    ids=["no-proof", "proof-not-object", "two-proofs", "no-proofValue", "not-base58btc", "invalid-base58",
         "short-signature", "no-verificationMethod"],
)
def test_missing_or_broken_proof_is_rejected(service, holder, breaker) -> None:
    nonce = nonce_of(service)
    vp = sign_vp(holder, nonce)
    breaker(vp)
    with pytest.raises(InvalidProofError):
        submit(service, vp, nonce)
    assert is_unused(service, nonce)


@pytest.mark.parametrize("payload", [None, "a string", ["list"], 42])
def test_non_object_ldp_vp_is_rejected(service, payload) -> None:
    with pytest.raises(InvalidProofError):
        submit(service, payload, nonce_of(service))


# 12. verification method cannot be resolved ---------------------------------------------------
@pytest.mark.parametrize(
    "vm",
    ["did:key:zNotBase58OIl0#zNotBase58OIl0", "did:web:issuer.example#key-1", "did:key:z6Mk", "no-fragment-here"],
)
def test_unresolvable_verification_method_is_rejected(service, holder, vm) -> None:
    nonce = nonce_of(service)
    vp = sign_vp(holder, nonce, proof_overrides={"verificationMethod": vm},
                 document={"@context": [VC2], "type": ["VerifiablePresentation"]})
    with pytest.raises(InvalidProofError):
        submit(service, vp, nonce)


# 13. wrong proof purpose ----------------------------------------------------------------------
@pytest.mark.parametrize("purpose", ["assertionMethod", "capabilityInvocation", None])
def test_wrong_proof_purpose_is_rejected(service, holder, purpose) -> None:
    nonce = nonce_of(service)
    vp = sign_vp(holder, nonce, proof_overrides={"proofPurpose": purpose})
    with pytest.raises(InvalidProofError, match="proofPurpose"):
        submit(service, vp, nonce)


# 14. JSON-LD context and canonicalization -----------------------------------------------------
@pytest.mark.parametrize(
    "context",
    [[VC2, "https://example.invalid/unknown-context/v1"], ["https://www.w3.org/2018/credentials/v1"], VC2, None],
)
def test_unsupported_context_is_rejected(service, holder, context) -> None:
    nonce = nonce_of(service)
    document = {"type": ["VerifiablePresentation"], "holder": holder.did}
    if context is not None:
        document["@context"] = context
    vp = sign_vp(holder, nonce, document=document)
    with pytest.raises(InvalidProofError, match="@context"):
        submit(service, vp, nonce)


def test_proof_context_that_differs_from_the_document_is_rejected(service, holder) -> None:
    nonce = nonce_of(service)
    vp = sign_vp(holder, nonce, proof_overrides={"@context": ["https://example.invalid/other"]})
    with pytest.raises(InvalidProofError, match="@context"):
        submit(service, vp, nonce)


def test_document_that_cannot_be_canonicalized_is_rejected(service, holder) -> None:
    nonce = nonce_of(service)
    vp = sign_vp(holder, nonce)
    vp["note"] = float("nan")  # not representable in RFC 8785
    with pytest.raises(InvalidProofError, match="canonicalized"):
        submit(service, vp, nonce)


# 15. verification library failure ------------------------------------------------------------
class Exploding:
    def __getattr__(self, name: str):
        def boom(*args: Any, **kwargs: Any):
            raise RuntimeError("library failure")
        return boom


@pytest.mark.parametrize("part", ["_di_canonicalizer", "_di_signer", "_di_resolver"])
def test_library_failure_fails_closed_and_keeps_the_nonce(service, holder, part) -> None:
    nonce = nonce_of(service)
    vp = sign_vp(holder, nonce)
    setattr(service, part, Exploding())
    with pytest.raises(InvalidProofError):
        submit(service, vp, nonce)
    assert is_unused(service, nonce)


def test_signer_that_cannot_confirm_the_signature_rejects(service, holder) -> None:
    class Refusing:
        def verify(self, *args: Any) -> bool:
            return False
    service._di_signer = Refusing()
    nonce = nonce_of(service)
    with pytest.raises(InvalidProofError, match="signature is invalid"):
        submit(service, sign_vp(holder, nonce), nonce)


# Protocol context: domain, timestamps, credentials ---------------------------------------------
@pytest.mark.parametrize("domain", ["https://attacker.example", "did:web:issuer.example", ""])
def test_domain_that_is_not_the_credential_issuer_is_rejected(service, holder, domain) -> None:
    nonce = nonce_of(service)
    with pytest.raises(InvalidProofError, match="domain"):
        submit(service, sign_vp(holder, nonce, domain=domain), nonce)


def test_missing_domain_is_rejected(service, holder) -> None:
    nonce = nonce_of(service)
    with pytest.raises(InvalidProofError, match="domain"):
        submit(service, sign_vp(holder, nonce, drop_proof_fields=("domain",)), nonce)


def test_domain_with_trailing_slash_matches_the_issuer(service, holder) -> None:
    nonce = nonce_of(service)
    assert submit(service, sign_vp(holder, nonce, domain=ISSUER + "/"), nonce) == holder.did


@pytest.mark.parametrize("created", ["2020-01-01T00:00:00Z", "2999-01-01T00:00:00Z", "yesterday", "2026-01-01T00:00:00"])
def test_stale_future_or_malformed_created_is_rejected(service, holder, created) -> None:
    nonce = nonce_of(service)
    with pytest.raises(InvalidProofError):
        submit(service, sign_vp(holder, nonce, proof_overrides={"created": created}), nonce)


def test_expired_proof_is_rejected(service, holder) -> None:
    nonce = nonce_of(service)
    with pytest.raises(InvalidProofError, match="expired"):
        submit(service, sign_vp(holder, nonce, proof_overrides={"expires": "2020-01-01T00:00:00Z"}), nonce)


def test_key_proof_carrying_credentials_is_rejected(service, holder) -> None:
    nonce = nonce_of(service)
    document = {"@context": [VC2], "type": ["VerifiablePresentation"], "holder": holder.did,
                "verifiableCredential": [{"id": "urn:uuid:x"}]}
    with pytest.raises(InvalidProofError, match="credentials"):
        submit(service, sign_vp(holder, nonce, document=document), nonce)


def test_the_ldp_vp_branch_uses_the_data_integrity_verifier(service, holder, monkeypatch) -> None:
    calls: list[str] = []
    real = oid4vci_di_vp_proof.verify_ldp_vp_key_proof

    def spy(*args: Any, **kwargs: Any):
        calls.append(kwargs["credential_issuer"])
        return real(*args, **kwargs)

    monkeypatch.setattr("app.application.services.oid4vci_service.verify_ldp_vp_key_proof", spy)
    nonce = nonce_of(service)
    assert submit(service, sign_vp(holder, nonce), nonce) == holder.did
    assert calls == [ISSUER]


def test_metadata_advertises_only_the_verified_cryptosuite(service) -> None:
    configs = service.get_issuer_metadata()["credential_configurations_supported"]
    for config in configs.values():
        assert config["proof_types_supported"]["ldp_vp"]["proof_signing_alg_values_supported"] == ["eddsa-jcs-2022"]
