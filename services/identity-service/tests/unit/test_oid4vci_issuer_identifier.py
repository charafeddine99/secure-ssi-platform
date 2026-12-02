"""The OID4VCI Credential Issuer Identifier is configured, and key proofs bind only to it.

Before: the identifier was always http://localhost:8001, and a JWT proof was also accepted
with aud set to http://testserver, http://localhost:8001, did:web:issuer.example or the
identifier without its scheme. Synthetic keys only.
"""

from __future__ import annotations

from typing import Any

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from app.application.services.oid4vci_service import Oid4vciService, build_holder_jwt_proof
from app.config.oid4vci_issuer_settings import DEVELOPMENT_CREDENTIAL_ISSUER, load_oid4vci_issuer_settings
from app.domain.oid4vci import InvalidProofError
from app.domain.persistence import PersistenceConfigurationError
from app.infrastructure.crypto.multibase import encode_base58_btc

ISSUER = "https://ssi.example.org"


# ---------------------------------------------------------------- settings
def test_development_without_setting_keeps_the_local_identifier() -> None:
    assert load_oid4vci_issuer_settings({"IDENTITY_ENVIRONMENT": "development"}).credential_issuer == DEVELOPMENT_CREDENTIAL_ISSUER


def test_configured_identifier_is_used_and_trailing_slash_removed() -> None:
    settings = load_oid4vci_issuer_settings(
        {"IDENTITY_ENVIRONMENT": "production", "IDENTITY_OID4VCI_CREDENTIAL_ISSUER": ISSUER + "/"}
    )
    assert settings.credential_issuer == ISSUER


def test_identifier_may_carry_a_path() -> None:
    settings = load_oid4vci_issuer_settings(
        {"IDENTITY_ENVIRONMENT": "production", "IDENTITY_OID4VCI_CREDENTIAL_ISSUER": ISSUER + "/issuers/uni"}
    )
    assert settings.credential_issuer == ISSUER + "/issuers/uni"


@pytest.mark.parametrize("environment", ["production", "staging", "", "prd"])
def test_production_like_environment_must_set_the_identifier(environment) -> None:
    with pytest.raises(PersistenceConfigurationError, match="must be set"):
        load_oid4vci_issuer_settings({"IDENTITY_ENVIRONMENT": environment})


@pytest.mark.parametrize(
    "value",
    ["http://ssi.example.org", "https://localhost:8001", "https://127.0.0.1", "https://identity-service",
     "https://ssi.localhost"],
)
def test_production_refuses_plain_http_and_internal_hosts(value) -> None:
    with pytest.raises(PersistenceConfigurationError):
        load_oid4vci_issuer_settings({"IDENTITY_ENVIRONMENT": "production", "IDENTITY_OID4VCI_CREDENTIAL_ISSUER": value})


@pytest.mark.parametrize(
    "value",
    ["ssi.example.org", "ftp://ssi.example.org", "https://ssi.example.org/?x=1", "https://ssi.example.org/#f",
     "https://user:pw@ssi.example.org", "https://"],
)
def test_malformed_identifier_is_refused_in_every_environment(value) -> None:
    for environment in ("development", "production"):
        with pytest.raises(PersistenceConfigurationError):
            load_oid4vci_issuer_settings({"IDENTITY_ENVIRONMENT": environment, "IDENTITY_OID4VCI_CREDENTIAL_ISSUER": value})


# ---------------------------------------------------------------- JWT proof audience
def _service() -> Oid4vciService:
    Oid4vciService.reset_shared_state()
    return Oid4vciService(
        offer_repository=None,  # type: ignore[arg-type]
        credential_repository=None,  # type: ignore[arg-type]
        audit_repository=None,  # type: ignore[arg-type]
        status_list_service=None,  # type: ignore[arg-type]
        credential_issuance_service=None,  # type: ignore[arg-type]
        base_issuer_url=ISSUER,
    )


def _proof(service: Oid4vciService, audience: Any) -> tuple[dict[str, Any], str, str]:
    key = Ed25519PrivateKey.generate()
    raw = key.public_key().public_bytes(encoding=serialization.Encoding.Raw, format=serialization.PublicFormat.Raw)
    did = "did:key:" + encode_base58_btc(bytes([0xED, 0x01]) + raw)
    nonce = service.generate_c_nonce()["c_nonce"]
    jwt = build_holder_jwt_proof(holder_did=did, private_key=key, audience=audience, nonce=nonce)
    return {"proof_type": "jwt", "jwt": jwt}, nonce, did


@pytest.mark.parametrize("audience", [ISSUER, ISSUER + "/", [ISSUER], ["https://other.example", ISSUER]])
def test_jwt_proof_for_the_configured_issuer_is_accepted(audience) -> None:
    service = _service()
    proof, nonce, did = _proof(service, audience)
    assert service.validate_holder_proof(proof, expected_nonce=nonce) == did


@pytest.mark.parametrize(
    "audience",
    [
        "http://testserver",
        "http://localhost:8001",
        "did:web:issuer.example",
        "ssi.example.org",  # the identifier without its scheme
        "http://ssi.example.org",
        "https://ssi.example.org.attacker.example",
        "https://ssi.example.org/other",
        ["http://testserver", "did:web:issuer.example"],
        [],
        None,
        42,
    ],
)
def test_jwt_proof_for_any_other_audience_is_refused(audience) -> None:
    service = _service()
    proof, nonce, _ = _proof(service, audience)
    with pytest.raises(InvalidProofError, match="audience"):
        service.validate_holder_proof(proof, expected_nonce=nonce)
    assert service._nonces[nonce][1] is False  # a refused proof does not use up the nonce


def test_metadata_names_the_configured_identifier() -> None:
    metadata = _service().get_issuer_metadata()
    assert metadata["credential_issuer"] == ISSUER
    assert metadata["credential_endpoint"] == ISSUER + "/api/v1/oid4vci/credential"
