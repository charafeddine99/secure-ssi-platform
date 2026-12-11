"""Test support: give older test principals the organization they would get from the reviewed migration.

Since STEP 1 a global ``issuer`` or ``verifier`` account role authorizes nothing: issuing, revoking and
verifying need an ACTIVE organization, an ACTIVE membership whose role grants the operation and the matching
ACTIVE capability. Many older tests exercise signing, offers, presentation and verification mechanics with
principals that only carry those global roles. For those tests, and only where a module opts in, this helper
does what the owner's migration plan (``app.tools.organization_migration_plan``) does for real accounts: it
creates an approved organization, an active membership and an approved capability for the principal,
through the real ``OrganizationService`` calls (application, trust review, invitation, capability review).

It changes no authorization logic: ``acting_scope`` then runs unchanged on those records. Tests that check
that a global role alone is refused (``tests/integration/test_step1_role_registration.py``, the organization
route tests) do not use it.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from typing import Any

from app.application.services.organization_service import CAPABILITIES, MEMBERSHIPS, OrganizationService
from app.domain.auth import AuthenticatedPrincipal
from app.domain.organization import MembershipStatus
from app.domain.permissions import Role, permissions_for_roles
from tests.support.capability_evidence import APPROVAL, DATA_PROTECTION, authorizations

#: Test-only side record: which synthetic administrator founded each migrated organization.
_FOUNDERS = "test_migration_founders"
_REVIEWER = AuthenticatedPrincipal(
    id="f" * 24, username="migration-reviewer@platform.example", display_name="Migration reviewer",
    roles=(Role.ADMIN,), permissions=permissions_for_roles((Role.ADMIN,)), authentication_source="test",
    session_id="s-migration-reviewer")
#: STEP 5: verifying an organization takes two different reviewers.
_REVIEWER_2 = AuthenticatedPrincipal(
    id="e" * 24, username="migration-reviewer-2@platform.example", display_name="Second migration reviewer",
    roles=(Role.ADMIN,), permissions=permissions_for_roles((Role.ADMIN,)), authentication_source="test",
    session_id="s-migration-reviewer-2")


def _founder(principal: AuthenticatedPrincipal) -> AuthenticatedPrincipal:
    """A separate organization administrator, so the migrated account holds only its working role."""
    suffix = principal.id[-12:].rjust(12, "0")
    return AuthenticatedPrincipal(
        id="e" * 12 + suffix, username=f"org-admin-{suffix}@migrated.example", display_name="Organization admin",
        roles=(Role.HOLDER,), permissions=permissions_for_roles((Role.HOLDER,)), authentication_source="test",
        session_id=f"s-founder-{suffix}")


def _member_of(db: Any, user_id: str) -> bool:
    return db[MEMBERSHIPS].find_one({"userId": user_id, "status": MembershipStatus.ACTIVE.value}) is not None


def back_with_organization(service: OrganizationService, principal: AuthenticatedPrincipal, *,
                           credential_types: Iterable[str], claims: Iterable[str]) -> None:
    """Create, through the real review flow, the organization a migrated legacy account would belong to."""
    db = service._db  # noqa: SLF001 - test support reads the same in-memory store the service writes
    if _member_of(db, principal.id):
        return
    is_issuer = Role.ISSUER in principal.roles and bool(principal.issuer_did)
    is_verifier = Role.VERIFIER in principal.roles
    if not (is_issuer or is_verifier):
        return
    if is_issuer and not is_verifier:
        # Accounts that shared one issuer DID become members of the one organization that holds it, as the
        # migration plan groups them; the DID is unique to one organization once approved.
        holder = db[CAPABILITIES].find_one({"type": "ISSUER", "status": "ACTIVE",
                                            "details.issuerDid": principal.issuer_did})
        record = db[_FOUNDERS].find_one({"_id": holder["organizationId"]}) if holder else None
        if record is not None:
            founder = AuthenticatedPrincipal(**record["principal"])
            code, _ = service.invite(founder, holder["organizationId"], principal.username, ["ISSUER_MANAGER"])
            service.accept_invitation(principal, code)
            return
    founder = _founder(principal)
    organization = service.apply(
        founder, legal_name=f"Migrated organization of {principal.username}", organization_type="UNIVERSITY",
        jurisdiction="TR", registration_reference=None, official_domain=None, website=None,
        official_contact="official switchboard", applicant_title="Registrar",
        authority_evidence="signed letter of authority",
        requested_capabilities=[kind for kind, wanted in (("ISSUER", is_issuer), ("VERIFIER", is_verifier)) if wanted],
        intended_use="migrated legacy account")["_id"]
    service.decide_organization(_REVIEWER, organization, "APPROVE", entity_verified=True,
                                entity_evidence="official register entry checked",
                                representative_verified=True, representative_evidence="letter of authority checked",
                                note="migration")
    service.decide_organization(_REVIEWER_2, organization, "APPROVE", entity_verified=True,
                                entity_evidence="official register entry checked",
                                representative_verified=True, representative_evidence="letter of authority checked",
                                note="migration")
    db[_FOUNDERS].insert_one({"_id": organization, "principal": {
        "id": founder.id, "username": founder.username, "display_name": founder.display_name, "roles": founder.roles,
        "permissions": founder.permissions, "authentication_source": founder.authentication_source,
        "session_id": founder.session_id}})
    types = sorted(set(credential_types))
    roles: list[str] = []
    if is_issuer:
        capability = service.request_capability(founder, organization, "ISSUER", credential_types=types,
                                                purpose="migrated legacy issuer", issuer_did=principal.issuer_did, authorizations=authorizations(types))
        service.decide_capability(_REVIEWER, capability["_id"], "APPROVE", "migration", **APPROVAL)
        roles.append("ISSUER_MANAGER")
    if is_verifier:
        claim_names = sorted(set(claims))
        capability = service.request_capability(
            founder, organization, "VERIFIER", credential_types=types, purpose="migrated legacy verifier",
            client_id=f"verifier.{principal.id}.example", redirect_uris=[f"https://verifier.{principal.id}.example/cb"],
            requested_claims=claim_names[:30], data_protection=DATA_PROTECTION)
        service.decide_capability(_REVIEWER, capability["_id"], "APPROVE", "migration", **APPROVAL)
        if len(claim_names) > 30:  # the review form caps one request at 30 fields; older tests ask for more
            db[CAPABILITIES].update_one({"_id": capability["_id"]}, {"$set": {"details.requestedClaims": claim_names}})
        roles.append("VERIFIER_MANAGER")
    code, _ = service.invite(founder, organization, principal.username, roles)
    service.accept_invitation(principal, code)


def migrating_acting_scope(original: Callable[..., Any], *, credential_types: Iterable[str],
                           claims: Iterable[str]) -> Callable[..., Any]:
    types, claim_names = tuple(credential_types), tuple(claims)

    def acting_scope(self: OrganizationService, principal: AuthenticatedPrincipal, *args: Any, **kwargs: Any) -> Any:
        back_with_organization(self, principal, credential_types=types, claims=claim_names)
        return original(self, principal, *args, **kwargs)

    return acting_scope
