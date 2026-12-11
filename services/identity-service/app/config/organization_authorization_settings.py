"""Issuer and verifier operations are always authorized through organizations.

Issuing, revoking and verifying need an ACTIVE organization, an ACTIVE membership whose role grants the
operation, and the matching ACTIVE capability. The global ``issuer`` and ``verifier`` account roles grant
nothing on these operations, in every environment, development included; there is no fallback to them.

IDENTITY_ORGANIZATION_AUTHORIZATION_ENFORCED is no longer read: it used to switch development back to the
global-role behaviour, and choosing a role must never be enough to act as an issuer or a verifier.
Accounts created before organizations get their access through the reviewed migration plan
(``app.tools.organization_migration_plan``), not through their old role.
"""

from collections.abc import Mapping


def organization_authorization_enforced(values: Mapping[str, str] | None = None) -> bool:
    """Kept for callers such as the production preflight; the answer no longer depends on configuration."""
    del values
    return True
