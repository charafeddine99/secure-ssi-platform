"""Who an issuer or verifier request acts for: an organization (enforced) or the legacy account scope.

Always (every environment, development included):
- the caller needs an ACTIVE membership in an ACTIVE organization whose role grants the operation, and the
  organization's matching capability must be ACTIVE (``OrganizationService.acting_scope``);
- an issuer acts as its organization's approved did:web, so a credential, offer or reissuance request of
  another organization (another DID) is refused by the existing DID comparisons;
- verifier sessions are owned by the organization, so every member allowed to verify sees them and nobody
  outside does;
- the global ``issuer`` and ``verifier`` account roles grant nothing here: no fallback.

There is no legacy mode: a global ``issuer`` or ``verifier`` role, chosen at sign-up or kept from before
organizations existed, authorizes none of these operations.

The optional ``organizationId`` query parameter only selects among the caller's own organizations; it is
validated against the stored membership like any path id. Context headers (X-Organization-*) never reach
this service: the gateway strips them.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Annotated

from fastapi import Depends, Query

from app.api.v1.dependencies import get_current_principal
from app.api.v1.organizations import get_organization_service
from app.application.services.organization_service import OrganizationService
from app.domain.auth import AuthenticatedPrincipal
from app.domain.organization import OrganizationStateError, OrgPermission

OrganizationSelector = Annotated[
    str | None,
    Query(alias="organizationId", pattern=r"^org_[A-Za-z0-9_-]{8,40}$",
          description="Only when you act for several organizations: which one. Checked against your membership."),
]


@dataclass(frozen=True)
class IssuerScope:
    principal: AuthenticatedPrincipal
    issuer_did: str
    organization_id: str
    # STEP 7 (scenario 8): the credential types the trust review approved; nothing else is offered.
    approved_types: tuple[str, ...] = ()


@dataclass(frozen=True)
class VerifierScope:
    principal: AuthenticatedPrincipal
    # The owner key verification sessions are stored and looked up under.
    owner_id: str
    organization_id: str
    client_id: str | None
    # TASK 18: what the trust review approved this organization to ask for.
    approved_types: tuple[str, ...] = ()
    approved_claims: tuple[str, ...] = ()


@dataclass(frozen=True)
class IssuerResolver:
    """For routes that need an issuer scope only on some paths (offer lookups, audit history)."""

    principal: AuthenticatedPrincipal
    organization_id: str | None
    organizations: OrganizationService

    def resolve(self, org_permission: OrgPermission) -> IssuerScope:
        organization, capability = self.organizations.acting_scope(
            self.principal, org_permission, self.organization_id)
        details = capability.get("details") or {}
        issuer_did = details.get("issuerDid")
        if not isinstance(issuer_did, str) or not issuer_did.startswith("did:web:"):
            raise OrganizationStateError("The organization's issuer capability has no did:web identifier.")
        return IssuerScope(self.principal, issuer_did, organization["_id"],
                           tuple(details.get("credentialTypes") or ()))


def get_issuer_resolver(
    organization_id: OrganizationSelector = None,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
    organizations: OrganizationService = Depends(get_organization_service),
) -> IssuerResolver:
    return IssuerResolver(principal, organization_id, organizations)


def issuer_scope(org_permission: OrgPermission) -> Callable[..., IssuerScope]:
    def resolve(resolver: IssuerResolver = Depends(get_issuer_resolver)) -> IssuerScope:
        return resolver.resolve(org_permission)

    return resolve


@dataclass(frozen=True)
class VerifierResolver:
    principal: AuthenticatedPrincipal
    organization_id: str | None
    organizations: OrganizationService

    def resolve(self) -> VerifierScope:
        organization, capability = self.organizations.acting_scope(
            self.principal, OrgPermission.PRESENTATION_VERIFY, self.organization_id)
        details = capability.get("details") or {}
        return VerifierScope(self.principal, organization["_id"], organization["_id"], details.get("clientId"),
                             tuple(details.get("credentialTypes") or ()), tuple(details.get("requestedClaims") or ()))


def get_verifier_resolver(
    organization_id: OrganizationSelector = None,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
    organizations: OrganizationService = Depends(get_organization_service),
) -> VerifierResolver:
    return VerifierResolver(principal, organization_id, organizations)


def verifier_scope() -> Callable[..., VerifierScope]:
    def resolve(resolver: VerifierResolver = Depends(get_verifier_resolver)) -> VerifierScope:
        return resolver.resolve()

    return resolve
