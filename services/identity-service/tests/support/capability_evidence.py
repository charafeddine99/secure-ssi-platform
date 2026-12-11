"""Valid STEP 4 evidence for tests that request and approve capabilities but test something else."""

from collections.abc import Iterable
from typing import Any

DATA_PROTECTION: dict[str, Any] = {
    "legalBasis": "CONSENT", "retentionDays": 30, "privacyPolicyUrl": "https://verifier.example/privacy",
    "controllerContact": "privacy@verifier.example", "scope": "Checks credentials presented for this test only.",
}
#: Keyword arguments for ``OrganizationService.decide_capability`` on APPROVE.
APPROVAL: dict[str, Any] = {"authority_verified": True, "authority_evidence": "checked the stated references"}
#: The same for the HTTP decision body.
APPROVAL_BODY: dict[str, Any] = {"authorityVerified": True, "authorityEvidence": "checked the stated references"}


def authorizations(credential_types: Iterable[str]) -> list[dict[str, str]]:
    return [{"credentialType": kind, "basis": "OWN_RECORDS", "reference": "test register entry"}
            for kind in sorted(set(credential_types))]
