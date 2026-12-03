"""Whether issuer and verifier operations are authorized through organizations.

IDENTITY_ORGANIZATION_AUTHORIZATION_ENFORCED

- true: issuing, revoking and verifying need an ACTIVE organization, an ACTIVE membership whose role grants the
  operation, and the matching ACTIVE capability. The global ``issuer`` and ``verifier`` account roles grant
  nothing on these operations; there is no fallback to them.
- false (development default): the earlier global-role behaviour, so accounts created before organizations
  keep working until the owner has applied the account-to-organization migration.

Production-like environments are always enforced, whatever the variable says.
"""

import os
from collections.abc import Mapping

from app.config.environment_policy import is_production_like


def organization_authorization_enforced(values: Mapping[str, str] | None = None) -> bool:
    values = os.environ if values is None else values
    if is_production_like(values.get("IDENTITY_ENVIRONMENT", "development")):
        return True
    return values.get("IDENTITY_ORGANIZATION_AUTHORIZATION_ENFORCED", "false").strip().casefold() == "true"
