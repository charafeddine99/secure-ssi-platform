"""What an organization's verifier may ask a holder for (TASK 18: claim minimization).

The trust review approves a verifier capability for named credential types and named claims. Every
verification request made for the organization is checked against that approval before a session exists:
each credential query must name approved types only and list claims (asking for a whole credential is not
minimal), and every claim must be an approved field of ``credentialSubject``. A request that cannot be
checked counts as outside the approval.

``client_id`` names the request signer; it does not prove who the organization is. That comes from the
authenticated member, the ACTIVE organization and the ACTIVE capability, all checked on the server.
"""

from __future__ import annotations

from collections.abc import Iterable

from app.domain.dcql import DcqlQuery


def request_outside_approval(query: DcqlQuery, approved_types: Iterable[str], approved_claims: Iterable[str]) -> str:
    """Return why the request goes beyond the approval, or "" when it stays inside it."""
    types, claims = frozenset(approved_types), frozenset(approved_claims)
    if not types or not claims:
        return "The organization's verifier approval lists no credential types or claims."
    for credential in query.credentials:
        requested = set(credential.type_values)
        if not requested:
            return f"Credential query '{credential.id}' names no credential type."
        outside = sorted(requested - types)
        if outside:
            return "Not approved for this verifier: " + ", ".join(outside) + "."
        if not credential.claims:
            return f"Credential query '{credential.id}' asks for the whole credential; list the claims."
        for claim in credential.claims:
            if len(claim.path) != 2 or claim.path[0] != "credentialSubject" or claim.path[1] not in claims:
                return "Claim not approved for this verifier: " + ".".join(claim.path) + "."
    return ""
