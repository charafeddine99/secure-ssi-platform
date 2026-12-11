"""Keeps the trust registry in step with organization governance (TASK 20).

Verification trusts an issuer through the trust registry. Organization governance (trust review of the
organization and of its issuer capability) decides who should be trusted. This bridge applies those
decisions to the registry:

- an issuer capability that is ACTIVE in a VERIFIED organization gets an active registry record for its
  did:web, with the approved credential types (source ``ORGANIZATION_GOVERNANCE``, linked to the
  organization and capability ids), valid no longer than the organization's verification;
- suspending the capability or the organization, or the organization's verification expiring, suspends that
  record; revoking either revokes it.

Order matters, so a failure never leaves more trust than governance allows: ``OrganizationService`` calls the
bridge *before* it stores a decision that removes trust (if the registry cannot be updated, the decision is not
stored and the reviewer can retry) and *after* it stores one that grants trust (if the registry cannot be
updated, the issuer is simply not trusted yet).

Records an administrator registered by hand are narrowed (suspended/revoked) like the others, because removing
trust is always safe, but never activated or rewritten from here. A revoked record stays revoked.
"""

from __future__ import annotations

import logging
from typing import Any

from app.application.services.trust_registry_service import TrustRegistryService
from app.domain.organization import OrganizationStatus, organization_status
from app.domain.trust_registry import TrustRole, TrustStatus

GOVERNANCE_SOURCE = "ORGANIZATION_GOVERNANCE"
_LOGGER = logging.getLogger(__name__)


class GovernanceTrustBridge:
    def __init__(self, registry: TrustRegistryService) -> None:
        self._registry = registry

    def __call__(self, capability: dict[str, Any], organization: dict[str, Any], actor_id: str) -> str:
        return self.sync_issuer(capability, organization, actor_id)

    def sync_issuer(self, capability: dict[str, Any], organization: dict[str, Any], actor_id: str) -> str:
        """Apply the (new) state of one issuer capability to the registry. Returns what was done."""
        if capability.get("type") != "ISSUER":
            return "NOT_AN_ISSUER"
        details = capability.get("details") or {}
        did = details.get("issuerDid")
        if not isinstance(did, str) or not did.startswith("did:web:"):
            return "NO_IDENTIFIER"
        org_status = organization_status(organization["status"]) if organization.get("status") else None
        want_active = org_status is OrganizationStatus.VERIFIED and capability.get("status") == "ACTIVE"
        final = org_status is OrganizationStatus.REVOKED or capability.get("status") == "REVOKED"
        # The registry record runs out with the organization's verification, even if nothing else happens.
        valid_until = (organization.get("verification") or {}).get("validUntil")
        reason = f"governance: organization {organization.get('status')}, capability {capability.get('status')}"
        record = self._registry.get_trust_record(did)
        types = tuple(details.get("credentialTypes") or ())
        if record is None:
            if not want_active:
                return "NOTHING_TO_DO"
            self._registry.register_trusted_issuer(
                actor_id=actor_id, issuer_did=did, organization_name=organization.get("legalName") or did,
                roles=(TrustRole.ISSUER,), permitted_credential_types=types, trust_source=GOVERNANCE_SOURCE,
                valid_until=valid_until, audit_metadata={"organizationId": organization["_id"], "capabilityId": capability["_id"]})
            return "REGISTERED"
        if not want_active:
            if record.trust_status == TrustStatus.REVOKED:
                return "ALREADY_REVOKED"
            if final:
                self._registry.revoke_issuer(actor_id=actor_id, issuer_did=did, reason=reason)
                return "REVOKED"
            if record.trust_status == TrustStatus.ACTIVE:
                self._registry.suspend_issuer(actor_id=actor_id, issuer_did=did, reason=reason)
                return "SUSPENDED"
            return "ALREADY_SUSPENDED"
        linked = (record.trust_source == GOVERNANCE_SOURCE
                  and dict(record.audit_metadata).get("organizationId") == organization["_id"])
        if not linked:
            _LOGGER.warning("Trust record for an approved issuer was registered by hand; left unchanged.")
            return "MANUAL_RECORD_LEFT"
        if record.trust_status == TrustStatus.REVOKED:
            return "REVOKED_RECORD_KEPT"
        if (record.trust_status == TrustStatus.ACTIVE and record.permitted_credential_types == types
                and (valid_until is None or record.valid_until == valid_until)):
            return "ALREADY_ACTIVE"
        self._registry.update_trust_record(
            actor_id=actor_id, record_id=record.id, trust_status=TrustStatus.ACTIVE, permitted_credential_types=types,
            valid_until=valid_until,
            audit_metadata={"capabilityId": capability["_id"], "reinstatedBy": "governance"})
        return "ACTIVATED"
