"""Organization-specific issuer signing keys in the remote KMS (TASK 27).

The platform's own issuer DID keeps its keys (``IDENTITY_ISSUER_*``). Each approved organization issuer signs
under its own did:web with its own KMS keys, listed in a JSON file named by
``IDENTITY_ORGANIZATION_ISSUER_KEYS_FILE``::

    [{"issuerDid": "did:web:university.example",
      "credentialKeyReference": "<KMS key id>", "credentialVerificationMethod": "did:web:university.example#key-1",
      "statusKeyReference": "<KMS key id>",     "statusVerificationMethod": "did:web:university.example#status-1",
      "credentialAuthTokenEnv": "ORG_UNI_ISSUER_KMS_TOKEN", "statusAuthTokenEnv": "ORG_UNI_STATUS_KMS_TOKEN"}]

The file holds key *references* and the names of environment variables that hold KMS client tokens; never key
material or token values. Keys are created, rotated and retired in the KMS by the owner (custody and access
control live there; each organization gets its own KMS client credentials); the platform only asks the KMS to
sign and checks every signature against the KMS public key. The development key provider never serves an
organization: with it configured, organization keys are refused.

``RoutingIssuerKeyProvider`` picks the provider by issuer DID for signing and by the DID part of the
verification method for verifying; an unknown DID fails closed. The trust-review readiness check
(``SIGNING_KEY``) turns green for an organization once its DID is routed here.
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from app.domain.persistence import PersistenceConfigurationError

_DID_WEB = re.compile(r"^did:web:[A-Za-z0-9._:%-]{1,2000}$")
_ENV_NAME = re.compile(r"^[A-Z][A-Z0-9_]{2,100}$")


@dataclass(frozen=True)
class OrganizationIssuerKeys:
    issuer_did: str
    credential_key_reference: str
    credential_verification_method: str
    status_key_reference: str
    status_verification_method: str
    credential_auth_token_env: str
    status_auth_token_env: str


def parse_organization_issuer_keys(entries: Any, *, platform_issuer_did: str) -> tuple[OrganizationIssuerKeys, ...]:
    if not isinstance(entries, list):
        raise PersistenceConfigurationError("Organization issuer keys: the file must hold a JSON list.")
    parsed: list[OrganizationIssuerKeys] = []
    seen: set[str] = set()
    for index, entry in enumerate(entries, start=1):
        if not isinstance(entry, Mapping):
            raise PersistenceConfigurationError(f"Organization issuer keys: entry {index} is not an object.")
        did = str(entry.get("issuerDid", ""))
        if not _DID_WEB.fullmatch(did) or did == platform_issuer_did or did in seen:
            raise PersistenceConfigurationError(
                f"Organization issuer keys: entry {index} needs its own did:web (not the platform's, not twice).")
        seen.add(did)
        fields = {name: str(entry.get(name, "")).strip() for name in (
            "credentialKeyReference", "credentialVerificationMethod", "statusKeyReference",
            "statusVerificationMethod", "credentialAuthTokenEnv", "statusAuthTokenEnv")}
        if any(not value for value in fields.values()):
            raise PersistenceConfigurationError(f"Organization issuer keys: entry {index} is incomplete.")
        for method in (fields["credentialVerificationMethod"], fields["statusVerificationMethod"]):
            if not method.startswith(did + "#"):
                raise PersistenceConfigurationError(
                    f"Organization issuer keys: entry {index}: verification methods belong to {did}.")
        if fields["credentialVerificationMethod"] == fields["statusVerificationMethod"] or (
            fields["credentialKeyReference"] == fields["statusKeyReference"]):
            raise PersistenceConfigurationError(
                f"Organization issuer keys: entry {index}: credential and status keys must differ.")
        tokens = (fields["credentialAuthTokenEnv"], fields["statusAuthTokenEnv"])
        if any(not _ENV_NAME.fullmatch(t) for t in tokens) or tokens[0] == tokens[1]:
            raise PersistenceConfigurationError(
                f"Organization issuer keys: entry {index}: two different KMS token variable names.")
        parsed.append(OrganizationIssuerKeys(
            issuer_did=did, credential_key_reference=fields["credentialKeyReference"],
            credential_verification_method=fields["credentialVerificationMethod"],
            status_key_reference=fields["statusKeyReference"],
            status_verification_method=fields["statusVerificationMethod"],
            credential_auth_token_env=tokens[0], status_auth_token_env=tokens[1]))
    return tuple(parsed)


def load_organization_issuer_keys(path: str | None, *, platform_issuer_did: str) -> tuple[OrganizationIssuerKeys, ...]:
    if not path:
        return ()
    try:
        entries = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise PersistenceConfigurationError(
            f"Organization issuer keys file not readable ({type(error).__name__}).") from error
    return parse_organization_issuer_keys(entries, platform_issuer_did=platform_issuer_did)


def _did_of(verification_method: str) -> str:
    return verification_method.split("#", 1)[0]


class RoutingIssuerKeyProvider:
    """Routes to the platform provider or an organization's provider by issuer DID. Unknown DIDs fail closed."""

    def __init__(self, default: Any, organizations: Mapping[str, Any]) -> None:
        self._default = default
        self._organizations = dict(organizations)

    def _for(self, issuer_did: str) -> Any:
        return self._organizations.get(issuer_did, self._default)

    @property
    def providers(self) -> Iterable[Any]:
        return (self._default, *self._organizations.values())

    @property
    def verification_method(self) -> str:
        return self._default.verification_method

    @property
    def production_ready(self) -> bool:
        return all(getattr(p, "production_ready", False) for p in self.providers)

    def is_available(self) -> bool:
        return all(p.is_available() for p in self.providers)

    def supports_issuer(self, issuer_did: str) -> bool:
        return self._for(issuer_did).supports_issuer(issuer_did)

    def get_signing_key(self, issuer_did: str) -> Any:
        return self._for(issuer_did).get_signing_key(issuer_did)

    def get_verification_key(self, verification_method: str) -> Any:
        return self._for(_did_of(verification_method)).get_verification_key(verification_method)
