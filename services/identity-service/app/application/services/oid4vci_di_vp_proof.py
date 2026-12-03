"""Verification of the OID4VCI ``ldp_vp`` key proof (SEC-01).

OpenID for Verifiable Credential Issuance 1.0 (Appendix F, called ``di_vp`` in the Final
text and ``ldp_vp`` in the drafts this issuer advertises) lets a wallet prove possession of
its key with a W3C Verifiable Presentation secured by a Data Integrity proof. The issuer
MUST check that the presentation is actually signed, that ``proofPurpose`` is
``authentication``, that ``domain`` is the Credential Issuer Identifier, that ``challenge``
is the issuer's ``c_nonce``, and that ``holder`` (when present) is the controller of the
``verificationMethod``.

This module verifies exactly one profile, the one the platform already uses for its own
presentations and credentials:

* proof ``type`` ``DataIntegrityProof`` with ``cryptosuite`` ``eddsa-jcs-2022``
  (W3C Data Integrity EdDSA Cryptosuites v1.0): signing input is
  SHA-256(JCS(proof options)) || SHA-256(JCS(document)), with RFC 8785 canonicalization
  through the ``rfc8785`` package and Ed25519 verification through ``cryptography``;
* ``verificationMethod`` resolved from a ``did:key`` (Ed25519 Multikey) whose DID document
  lists the method under ``authentication``.

Every other value is refused. Any error, including an exception from the canonicalizer,
the resolver or the signature library, rejects the proof (fail closed). Nothing here
consumes the nonce; the caller does that only after this check succeeds.
"""

from __future__ import annotations

import copy
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from app.application.ports.canonicalizer import CredentialCanonicalizer
from app.application.ports.credential_signer import CredentialSigner
from app.domain.crypto import ED25519_SIGNATURE_LENGTH, VerificationKey
from app.domain.oid4vci import InvalidNonceError, InvalidProofError
from app.domain.presentation import PRESENTATION_TYPE, VC_V2_CONTEXT
from app.infrastructure.crypto.multibase import decode_base58_btc
from app.services.did_resolver import DidResolver

DATA_INTEGRITY_PROOF_TYPE = "DataIntegrityProof"
SUPPORTED_CRYPTOSUITE = "eddsa-jcs-2022"
REQUIRED_PROOF_PURPOSE = "authentication"
ED25519_MULTICODEC_PREFIX = b"\xed\x01"
# Key proofs are small: a holder field and one proof, no credentials.
MAX_KEY_PROOF_BYTES = 16_384
# Optional proof timestamps must be recent; the single-use c_nonce is the real freshness bound.
MAX_PROOF_AGE = timedelta(minutes=5)
MAX_CLOCK_SKEW = timedelta(seconds=60)


@dataclass(frozen=True)
class VerifiedKeyProof:
    holder_did: str
    verification_method: str
    challenge: str


def verify_ldp_vp_key_proof(
    presentation: Any,
    *,
    credential_issuer: str,
    expected_challenge: str | None,
    canonicalizer: CredentialCanonicalizer,
    signer: CredentialSigner,
    did_resolver: DidResolver,
    now: Callable[[], datetime] = lambda: datetime.now(UTC),
) -> VerifiedKeyProof:
    """Return the verified holder DID, or raise InvalidProofError / InvalidNonceError."""
    try:
        return _verify(
            presentation,
            credential_issuer=credential_issuer,
            expected_challenge=expected_challenge,
            canonicalizer=canonicalizer,
            signer=signer,
            did_resolver=did_resolver,
            now=now,
        )
    except (InvalidProofError, InvalidNonceError):
        raise
    except Exception as error:  # noqa: BLE001 - any unexpected failure must reject the proof
        raise InvalidProofError(
            f"ldp_vp proof could not be verified ({type(error).__name__})."
        ) from error


def _verify(
    presentation: Any,
    *,
    credential_issuer: str,
    expected_challenge: str | None,
    canonicalizer: CredentialCanonicalizer,
    signer: CredentialSigner,
    did_resolver: DidResolver,
    now: Callable[[], datetime],
) -> VerifiedKeyProof:
    if not isinstance(presentation, Mapping):
        raise InvalidProofError("Missing or malformed ldp_vp presentation in proof.")
    document = copy.deepcopy(dict(presentation))

    try:
        size = len(canonicalizer.canonicalize_document(document))
    except Exception as error:
        raise InvalidProofError("ldp_vp presentation cannot be canonicalized (RFC 8785).") from error
    if size > MAX_KEY_PROOF_BYTES:
        raise InvalidProofError("ldp_vp presentation is too large.")

    # Only the context this issuer can process: the JCS suite signs the JSON as it stands,
    # so an unknown context cannot silently change the meaning of signed terms.
    context = document.get("@context")
    if context != [VC_V2_CONTEXT]:
        raise InvalidProofError("ldp_vp presentation @context must be exactly the VC 2.0 context.")
    types = document.get("type")
    if not (types == PRESENTATION_TYPE or (isinstance(types, list) and PRESENTATION_TYPE in types)):
        raise InvalidProofError("ldp_vp document is not a VerifiablePresentation.")
    if document.get("verifiableCredential") not in (None, []):
        raise InvalidProofError("An ldp_vp key proof must not carry credentials.")

    raw_proof = document.pop("proof", None)
    if isinstance(raw_proof, list):
        if len(raw_proof) != 1:
            raise InvalidProofError("ldp_vp presentation must carry exactly one proof.")
        raw_proof = raw_proof[0]
    if not isinstance(raw_proof, Mapping):
        raise InvalidProofError("Missing proof in ldp_vp presentation.")
    proof = copy.deepcopy(dict(raw_proof))

    if proof.get("type") != DATA_INTEGRITY_PROOF_TYPE:
        raise InvalidProofError(
            f"Unsupported ldp_vp proof type {proof.get('type')!r}; only DataIntegrityProof is accepted."
        )
    if proof.get("cryptosuite") != SUPPORTED_CRYPTOSUITE:
        raise InvalidProofError(
            f"Unsupported ldp_vp cryptosuite {proof.get('cryptosuite')!r}; only {SUPPORTED_CRYPTOSUITE} is accepted."
        )
    if proof.get("proofPurpose") != REQUIRED_PROOF_PURPOSE:
        raise InvalidProofError("ldp_vp proofPurpose must be 'authentication'.")
    if "@context" in proof and proof["@context"] != context:
        raise InvalidProofError("ldp_vp proof @context does not match the presentation @context.")

    domain = proof.get("domain")
    if not isinstance(domain, str) or domain.rstrip("/") != credential_issuer.rstrip("/"):
        raise InvalidProofError("ldp_vp proof domain must be the Credential Issuer Identifier.")

    challenge = proof.get("challenge")
    if not isinstance(challenge, str) or not challenge:
        raise InvalidNonceError("Missing challenge (c_nonce) in ldp_vp proof.")
    if expected_challenge is not None and challenge != expected_challenge:
        raise InvalidNonceError("ldp_vp challenge does not match the issued c_nonce.")

    current = now().astimezone(UTC)
    created = _optional_timestamp(proof, "created")
    if created is not None and not (current - MAX_PROOF_AGE <= created <= current + MAX_CLOCK_SKEW):
        raise InvalidProofError("ldp_vp proof timestamp is outside the acceptable window.")
    expires = _optional_timestamp(proof, "expires")
    if expires is not None and expires <= current:
        raise InvalidProofError("ldp_vp proof has expired.")

    verification_method = proof.get("verificationMethod")
    if not isinstance(verification_method, str) or "#" not in verification_method:
        raise InvalidProofError("ldp_vp proof verificationMethod is missing or malformed.")
    controller = verification_method.split("#", 1)[0]
    if not controller.startswith("did:key:"):
        raise InvalidProofError("ldp_vp verificationMethod must be a did:key method.")
    holder = document.get("holder")
    if holder is not None:
        holder_id = holder.get("id") if isinstance(holder, Mapping) else holder
        if holder_id != controller:
            raise InvalidProofError("ldp_vp holder is not the controller of the verificationMethod.")
    key = _resolve_authentication_key(did_resolver, controller, verification_method)

    proof_value = proof.get("proofValue")
    if not isinstance(proof_value, str) or not proof_value.startswith("z"):
        raise InvalidProofError("ldp_vp proofValue must be a base58-btc multibase string.")
    try:
        signature = decode_base58_btc(proof_value)
    except (TypeError, ValueError) as error:
        raise InvalidProofError("ldp_vp proofValue is not valid base58-btc.") from error
    if len(signature) != ED25519_SIGNATURE_LENGTH:
        raise InvalidProofError("ldp_vp proofValue is not an Ed25519 signature.")

    # eddsa-jcs-2022: the proof options carry the document's @context.
    proof_options = {k: v for k, v in proof.items() if k != "proofValue"}
    proof_options["@context"] = context
    try:
        signing_input = canonicalizer.create_signing_input(document, proof_options)
    except Exception as error:
        raise InvalidProofError("ldp_vp proof cannot be canonicalized (RFC 8785).") from error
    if not signer.verify(signing_input, signature, key):
        raise InvalidProofError("ldp_vp proof signature is invalid.")
    return VerifiedKeyProof(holder_did=controller, verification_method=verification_method, challenge=challenge)


def _resolve_authentication_key(
    did_resolver: DidResolver,
    controller: str,
    verification_method: str,
) -> VerificationKey:
    try:
        did_document = did_resolver.resolve(controller).did_document
    except Exception as error:
        raise InvalidProofError("ldp_vp verificationMethod cannot be resolved.") from error
    authentication = did_document.get("authentication")
    if not isinstance(authentication, list) or verification_method not in authentication:
        raise InvalidProofError("ldp_vp key is not authorized for authentication.")
    methods = did_document.get("verificationMethod")
    method = next(
        (m for m in methods if isinstance(m, Mapping) and m.get("id") == verification_method),
        None,
    ) if isinstance(methods, list) else None
    if method is None or method.get("controller") != controller or method.get("type") != "Multikey":
        raise InvalidProofError("ldp_vp verificationMethod is not a Multikey controlled by the holder.")
    raw_key = decode_base58_btc(method.get("publicKeyMultibase", ""))
    if not raw_key.startswith(ED25519_MULTICODEC_PREFIX) or len(raw_key) != 34:
        raise InvalidProofError("ldp_vp verificationMethod is not an Ed25519 key.")
    return VerificationKey(
        verification_method=verification_method,
        controller=controller,
        key_type="Multikey",
        public_key_bytes=raw_key[2:],
    )


def _optional_timestamp(proof: Mapping[str, Any], field: str) -> datetime | None:
    if field not in proof:
        return None
    value = proof[field]
    if not isinstance(value, str):
        raise InvalidProofError(f"ldp_vp proof {field} must be an XML datetime string.")
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as error:
        raise InvalidProofError(f"ldp_vp proof {field} is not a valid datetime.") from error
    if parsed.tzinfo is None:
        raise InvalidProofError(f"ldp_vp proof {field} must carry a time zone.")
    return parsed.astimezone(UTC)
