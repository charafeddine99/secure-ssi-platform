"""TASK 27: each organization issuer signs with its own KMS keys; the platform holds only references."""

from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path

import pytest

from app.config.key_management_settings import load_key_management_settings
from app.config.signing_trust_settings import load_signing_trust_settings
from app.domain.persistence import PersistenceConfigurationError
from app.infrastructure.key_management.organization_issuer_keys import (
    RoutingIssuerKeyProvider,
    parse_organization_issuer_keys,
)
from app.infrastructure.key_management.signing_trust import build_signing_trust

PLATFORM = "did:web:platform.example"
UNI = "did:web:university.example"


def entry(**change) -> dict:
    return {"issuerDid": UNI, "credentialKeyReference": "kms-uni-cred", "credentialVerificationMethod": UNI + "#key-1",
            "statusKeyReference": "kms-uni-status", "statusVerificationMethod": UNI + "#status-1",
            "credentialAuthTokenEnv": "ORG_UNI_ISSUER_KMS_TOKEN", "statusAuthTokenEnv": "ORG_UNI_STATUS_KMS_TOKEN",
            **change}


def test_a_complete_entry_parses_to_references_only() -> None:
    (keys,) = parse_organization_issuer_keys([entry()], platform_issuer_did=PLATFORM)
    assert keys.issuer_did == UNI and keys.credential_key_reference == "kms-uni-cred"


@pytest.mark.parametrize("change", [
    {"issuerDid": PLATFORM}, {"issuerDid": "did:key:z6Mk"}, {"credentialKeyReference": ""},
    {"credentialVerificationMethod": "did:web:other.example#key-1"}, {"statusKeyReference": "kms-uni-cred"},
    {"statusVerificationMethod": UNI + "#key-1"}, {"statusAuthTokenEnv": "ORG_UNI_ISSUER_KMS_TOKEN"},
    {"credentialAuthTokenEnv": "lower-case"},
])
def test_unsafe_or_incomplete_entries_are_refused(change: dict) -> None:
    with pytest.raises(PersistenceConfigurationError):
        parse_organization_issuer_keys([entry(**change)], platform_issuer_did=PLATFORM)


def test_the_same_did_twice_is_refused() -> None:
    with pytest.raises(PersistenceConfigurationError):
        parse_organization_issuer_keys([entry(), entry()], platform_issuer_did=PLATFORM)


class Fake:
    def __init__(self, did: str) -> None:
        self.did, self.production_ready = did, True

    def supports_issuer(self, did: str) -> bool:
        return did == self.did

    def get_signing_key(self, did: str) -> str:
        if did != self.did:
            raise LookupError(did)
        return f"key-of:{did}"

    def get_verification_key(self, method: str) -> str:
        if not method.startswith(self.did + "#"):
            raise LookupError(method)
        return f"vk:{method}"

    def is_available(self) -> bool:
        return True

    verification_method = "x"


def test_routing_by_did_and_unknown_dids_fail_closed() -> None:
    router = RoutingIssuerKeyProvider(Fake(PLATFORM), {UNI: Fake(UNI)})
    assert router.supports_issuer(UNI) and router.supports_issuer(PLATFORM)
    assert not router.supports_issuer("did:web:unknown.example")
    assert router.get_signing_key(UNI) == f"key-of:{UNI}"
    assert router.get_verification_key(UNI + "#key-1") == f"vk:{UNI}#key-1"
    with pytest.raises(LookupError):
        router.get_signing_key("did:web:unknown.example")
    assert router.production_ready and router.is_available()


def test_the_development_provider_never_serves_organizations(tmp_path: Path) -> None:
    keys_file = tmp_path / "org-keys.json"
    keys_file.write_text(json.dumps([entry()]))
    settings = replace(load_signing_trust_settings({"IDENTITY_ENVIRONMENT": "development"}),
                       organization_keys_file=str(keys_file))
    with pytest.raises(PersistenceConfigurationError, match="remote KMS"):
        build_signing_trust(settings, load_key_management_settings({"IDENTITY_ENVIRONMENT": "development"}))


def test_settings_read_the_file_path_from_the_environment() -> None:
    loaded = load_signing_trust_settings({"IDENTITY_ORGANIZATION_ISSUER_KEYS_FILE": "/run/secrets/org-keys.json"})
    assert loaded.organization_keys_file == "/run/secrets/org-keys.json"
