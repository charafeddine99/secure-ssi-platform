"""How long an organization's verification stays valid.

IDENTITY_ORGANIZATION_VERIFICATION_VALIDITY_DAYS: whole days, 30 to 1095, default 365. After that the
organization is EXPIRED: its members cannot issue or verify, and its issuer DID loses trust in the registry,
until a trust reviewer verifies it again.
"""

import os
from collections.abc import Mapping
from datetime import timedelta

from app.domain.organization import (
    DEFAULT_VERIFICATION_VALIDITY_DAYS,
    MAXIMUM_VERIFICATION_VALIDITY_DAYS,
    MINIMUM_VERIFICATION_VALIDITY_DAYS,
)
from app.domain.persistence import PersistenceConfigurationError


def organization_verification_validity(values: Mapping[str, str] | None = None) -> timedelta:
    values = os.environ if values is None else values
    raw = values.get("IDENTITY_ORGANIZATION_VERIFICATION_VALIDITY_DAYS", "").strip()
    if not raw:
        return timedelta(days=DEFAULT_VERIFICATION_VALIDITY_DAYS)
    if not raw.isdigit() or not (MINIMUM_VERIFICATION_VALIDITY_DAYS <= int(raw) <= MAXIMUM_VERIFICATION_VALIDITY_DAYS):
        raise PersistenceConfigurationError(
            "IDENTITY_ORGANIZATION_VERIFICATION_VALIDITY_DAYS must be whole days from "
            f"{MINIMUM_VERIFICATION_VALIDITY_DAYS} to {MAXIMUM_VERIFICATION_VALIDITY_DAYS}.")
    return timedelta(days=int(raw))
