"""Organization applications, memberships, invitations, capabilities and platform trust review.

The organization a request acts on is always taken from the path and re-checked against the caller's stored
membership (OrganizationService.access); the client never supplies roles, user ids or tenant context that
the server trusts.
"""

import logging
from collections.abc import Mapping
from datetime import UTC, datetime
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Header, Path, Query, Request, Response
from fastapi.responses import JSONResponse
from pydantic import Field

from app.api.v1.dependencies import (
    get_issuer_signing_check,
    get_audit_event_repository,
    get_auth_settings,
    get_clock,
    get_current_principal,
    get_mongo_connection_manager,
    get_step_up_service,
    get_trust_registry_service,
    require_permission,
)
from app.application.ports.repositories import AuditEventRepository
from app.application.services.governance_trust_bridge import GovernanceTrustBridge
from app.application.services.oid4vci_service import CREDENTIAL_PROFILE_METADATA
from app.application.services.trust_registry_service import TrustRegistryService
from app.application.services.organization_service import OrganizationService, SigningCheck
from app.application.services.organization_verification_adapters import default_adapters
from app.application.services.step_up_service import StepUpService
from app.config.environment_policy import is_production_like
from app.config.organization_verification_settings import organization_verification_validity
from app.domain.auth import AuthenticatedPrincipal
from app.domain.organization import OrganizationError, organization_status
from app.domain.permissions import Permission
from app.domain.persistence import AuditEvent, AuditEventType
from app.infrastructure.persistence.mappers import new_object_id
from app.schemas.credential_api import ApiModel

_LOGGER = logging.getLogger(__name__)
router = APIRouter(tags=["organizations"])
_ORG = r"^org_[A-Za-z0-9_-]{8,40}$"
_MEM = r"^mem_[A-Za-z0-9_-]{8,40}$"
_INV = r"^inv_[A-Za-z0-9_-]{8,40}$"
_CAP = r"^cap_[A-Za-z0-9_-]{8,40}$"
_EMAIL = r"^[^@\s]{1,64}@[^@\s]{1,189}\.[^@\s]{2,}$"
Text = Annotated[str, Field(min_length=2, max_length=500)]


async def organization_error_handler(request: Request, error: Exception) -> JSONResponse:
    from app.api.v1.error_handlers import build_error_response

    assert isinstance(error, OrganizationError)
    return build_error_response(request_id=getattr(request.state, "request_id", "unavailable"),
                                status_code=error.status_code, code=error.code, message=error.message,
                                headers={"Cache-Control": "no-store"})


def get_organization_service(
    manager: Any = Depends(get_mongo_connection_manager),
    audit_events: AuditEventRepository = Depends(get_audit_event_repository),
    settings: Any = Depends(get_auth_settings),
    clock: Any = Depends(get_clock),
    signing_check: SigningCheck = Depends(get_issuer_signing_check),
    registry: TrustRegistryService = Depends(get_trust_registry_service),
) -> OrganizationService:
    def record(event_type: str, subject: str, actor: str, metadata: dict[str, str]) -> None:
        now = datetime.now(UTC)
        try:
            audit_events.append(AuditEvent(
                id=new_object_id(), event_type=AuditEventType(event_type), subject_id=subject, actor_id=actor,
                correlation_id=None, metadata=metadata, created_at=now, updated_at=now, version=1))
        except Exception as error:  # noqa: BLE001 - an audit write must not undo the decision
            _LOGGER.warning("Organization audit event was not written (%s)", type(error).__name__)

    return OrganizationService(manager.database, clock=clock, record=record,
                               production=is_production_like(settings.environment),
                               signing_check=signing_check,
                               supported_credential_types=frozenset(CREDENTIAL_PROFILE_METADATA),
                               verification_validity=organization_verification_validity(),
                               # Expiry found on a read removes registry trust like a decision would.
                               trust_hook=GovernanceTrustBridge(registry))


# ------------------------------------------------------------------ response shapes
class MembershipView(ApiModel):
    membership_id: str
    user_id: str
    roles: list[str]
    status: str
    accepted_at: datetime | None = None


class OrganizationView(ApiModel):
    organization_id: str
    legal_name: str
    organization_type: str
    jurisdiction: str
    registration_reference: str | None
    official_domain: str | None
    website: str | None
    status: str
    requested_capabilities: list[str]
    created_at: datetime
    verified_at: datetime | None = None
    verification_expires_at: datetime | None = None
    #: STEP 5: one reviewer approved; a second, different reviewer must approve before it is verified.
    awaiting_second_approval: bool = False


class MyOrganizationView(ApiModel):
    organization: OrganizationView
    membership: MembershipView


class InvitationView(ApiModel):
    invitation_id: str
    email: str
    roles: list[str]
    status: str
    expires_at: datetime


class InvitationCreated(ApiModel):
    invitation: InvitationView
    invitation_code: str


class ReadinessCheck(ApiModel):
    check: str
    kind: Literal["LEGAL", "TECHNICAL"]
    passed: bool
    detail: str


class IssuerReadiness(ApiModel):
    ready: bool
    checks: list[ReadinessCheck]


class CapabilityView(ApiModel):
    capability_id: str
    organization_id: str
    type: str
    status: str
    credential_types: list[str]
    purpose: str
    issuer_did: str | None = None
    client_id: str | None = None
    redirect_uris: list[str] | None = None
    requested_claims: list[str] | None = None
    readiness: IssuerReadiness | None = None
    authorizations: list[dict[str, str]] | None = None
    data_protection: dict[str, Any] | None = None
    requested_credential_types: list[str] | None = None


class ReviewItem(ApiModel):
    organization: OrganizationView
    applicant_user_id: str
    applicant_title: str
    authority_evidence: str
    official_contact: str
    intended_use: str
    # Manual checks for this organization type in its jurisdiction, from the country adapter.
    entity_evidence_sources: list[str] = Field(default_factory=list)
    representative_evidence_sources: list[str] = Field(default_factory=list)
    jurisdiction_adapter: str = "GENERIC"
    first_approval_by: str | None = None  # who gave the first of the two approvals (STEP 5)


_ADAPTERS = default_adapters()


def _sources(organization_type: str, jurisdiction: str | None) -> Mapping[str, tuple[str, ...]]:
    return _ADAPTERS.resolve(jurisdiction).evidence_sources(organization_type)


def _org(row: dict[str, Any]) -> OrganizationView:
    return OrganizationView(
        organization_id=row["_id"], legal_name=row["legalName"], organization_type=row["organizationType"],
        jurisdiction=row["jurisdiction"], registration_reference=row.get("registrationReference"),
        official_domain=row.get("officialDomain"), website=row.get("website"),
        # Stored legacy values (ACTIVE) are shown with their lifecycle meaning (VERIFIED).
        status=organization_status(row["status"]).value,
        requested_capabilities=row.get("application", {}).get("requestedCapabilities", []),
        created_at=row["createdAt"], verified_at=(row.get("verification") or {}).get("verifiedAt"),
        verification_expires_at=(row.get("verification") or {}).get("validUntil"),
        awaiting_second_approval=bool(row.get("pendingApproval")))


def _mem(row: dict[str, Any]) -> MembershipView:
    return MembershipView(membership_id=row["_id"], user_id=row["userId"], roles=row["roles"],
                          status=row["status"], accepted_at=row.get("acceptedAt"))


def _inv(row: dict[str, Any]) -> InvitationView:
    return InvitationView(invitation_id=row["_id"], email=row["email"], roles=row["roles"], status=row["status"],
                          expires_at=row["expiresAt"])


def _cap(row: dict[str, Any], service: OrganizationService | None = None) -> CapabilityView:
    details = row.get("details", {})
    readiness = (service.issuer_readiness(row) if service is not None and row.get("type") == "ISSUER" else None)
    return CapabilityView(capability_id=row["_id"], organization_id=row["organizationId"], type=row["type"],
                          status=row["status"], credential_types=details.get("credentialTypes", []),
                          purpose=details.get("purpose", ""), issuer_did=details.get("issuerDid"),
                          client_id=details.get("clientId"), redirect_uris=details.get("redirectUris"),
                          requested_claims=details.get("requestedClaims"),
                          readiness=IssuerReadiness.model_validate(readiness) if readiness else None,
                          authorizations=details.get("authorizations"), data_protection=details.get("dataProtection"),
                          requested_credential_types=details.get("requestedCredentialTypes"))


# ------------------------------------------------------------------ requests
class ApplicationRequest(ApiModel):
    legal_name: str = Field(min_length=2, max_length=300)
    organization_type: Literal["UNIVERSITY", "GOVERNMENT", "COMPANY", "NONPROFIT", "CERTIFICATION_BODY",
                               "OTHER_INSTITUTION"]
    jurisdiction: str = Field(min_length=2, max_length=100)
    registration_reference: str | None = Field(default=None, max_length=200)
    official_domain: str | None = Field(default=None, max_length=253, pattern=r"^[A-Za-z0-9.-]+\.[A-Za-z]{2,}$")
    website: str | None = Field(default=None, max_length=500, pattern=r"^https?://\S+$")
    official_contact: Text
    applicant_title: Text
    authority_evidence: Text
    requested_capabilities: list[Literal["ISSUER", "VERIFIER"]] = Field(default_factory=list, max_length=2)
    intended_use: Text
    #: False keeps the application as a DRAFT the applicant can still change and submit later.
    submit: bool = True


class DraftUpdate(ApiModel):
    """Changes to a DRAFT application; fields left out stay as they are."""

    legal_name: str | None = Field(default=None, min_length=2, max_length=300)
    organization_type: Literal["UNIVERSITY", "GOVERNMENT", "COMPANY", "NONPROFIT", "CERTIFICATION_BODY",
                               "OTHER_INSTITUTION"] | None = None
    jurisdiction: str | None = Field(default=None, min_length=2, max_length=100)
    registration_reference: str | None = Field(default=None, max_length=200)
    official_domain: str | None = Field(default=None, max_length=253, pattern=r"^[A-Za-z0-9.-]+\.[A-Za-z]{2,}$")
    website: str | None = Field(default=None, max_length=500, pattern=r"^https?://\S+$")
    official_contact: str | None = Field(default=None, min_length=2, max_length=500)
    applicant_title: str | None = Field(default=None, min_length=2, max_length=500)
    authority_evidence: str | None = Field(default=None, min_length=2, max_length=500)
    requested_capabilities: list[Literal["ISSUER", "VERIFIER"]] | None = Field(default=None, max_length=2)
    intended_use: str | None = Field(default=None, min_length=2, max_length=500)


class InviteRequest(ApiModel):
    email: str = Field(pattern=_EMAIL, max_length=254)
    roles: list[str] = Field(min_length=1, max_length=6)


class AcceptRequest(ApiModel):
    invitation_code: str = Field(min_length=20, max_length=200)


class RolesRequest(ApiModel):
    roles: list[str] = Field(min_length=1, max_length=6)


class CredentialAuthorization(ApiModel):
    """Why the issuer may issue one credential type, and where a reviewer can check it."""

    credential_type: str = Field(min_length=1, max_length=100)
    basis: Literal["ACCREDITATION", "STATUTORY_MANDATE", "LICENCE", "OWN_RECORDS"]
    reference: str = Field(min_length=3, max_length=300)


class DataProtectionStatement(ApiModel):
    legal_basis: Literal["CONSENT", "CONTRACT", "LEGAL_OBLIGATION", "LEGITIMATE_INTEREST", "PUBLIC_TASK",
                         "VITAL_INTEREST"]
    retention_days: int = Field(ge=0, le=3650)
    privacy_policy_url: str = Field(max_length=500, pattern=r"^https://\S+$")
    controller_contact: str = Field(min_length=3, max_length=300)
    scope: str = Field(min_length=10, max_length=1000)


class CapabilityRequest(ApiModel):
    type: Literal["ISSUER", "VERIFIER"]
    credential_types: list[str] = Field(min_length=1, max_length=20)
    purpose: Text
    issuer_did: str | None = Field(default=None, max_length=2048)
    client_id: str | None = Field(default=None, max_length=200)
    redirect_uris: list[str] | None = Field(default=None, max_length=10)
    requested_claims: list[str] | None = Field(default=None, max_length=30)
    authorizations: list[CredentialAuthorization] | None = Field(default=None, max_length=20)
    data_protection: DataProtectionStatement | None = None


class OrganizationDecision(ApiModel):
    decision: Literal["APPROVE", "REJECT", "SUSPEND", "REINSTATE", "REVOKE"]
    entity_verified: bool = False
    entity_evidence: str = Field(default="", max_length=1000)
    representative_verified: bool = False
    representative_evidence: str = Field(default="", max_length=1000)
    note: Text


class CapabilityDecision(ApiModel):
    decision: Literal["APPROVE", "REJECT", "SUSPEND", "REINSTATE", "REVOKE"]
    note: Text
    # APPROVE only: the capability-specific checks (authorization per type, or data protection) were done.
    authority_verified: bool = False
    authority_evidence: str = Field(default="", max_length=1000)
    approved_credential_types: list[str] | None = Field(default=None, max_length=20)


Principal = Annotated[AuthenticatedPrincipal, Depends(get_current_principal)]
Service = Annotated[OrganizationService, Depends(get_organization_service)]
OrgId = Annotated[str, Path(pattern=_ORG)]


# ------------------------------------------------------------------ member-facing routes
@router.post("/organizations/applications", response_model=OrganizationView, status_code=201)
def apply_for_organization(payload: ApplicationRequest, principal: Principal, service: Service) -> OrganizationView:
    return _org(service.apply(principal, **payload.model_dump(by_alias=False)))


@router.patch("/organizations/applications/{organization_id}", response_model=OrganizationView)
def update_draft_application(organization_id: OrgId, payload: DraftUpdate, principal: Principal,
                             service: Service) -> OrganizationView:
    return _org(service.update_draft(principal, organization_id, **payload.model_dump(exclude_unset=True, by_alias=False)))


@router.post("/organizations/applications/{organization_id}/submit", response_model=OrganizationView)
def submit_application(organization_id: OrgId, principal: Principal, service: Service) -> OrganizationView:
    return _org(service.submit(principal, organization_id))


@router.post("/organizations/{organization_id}/reverification", response_model=OrganizationView)
def request_reverification(organization_id: OrgId, principal: Principal, service: Service) -> OrganizationView:
    return _org(service.request_reverification(principal, organization_id))


@router.get("/organizations/mine", response_model=list[MyOrganizationView])
def my_organizations(principal: Principal, service: Service, response: Response) -> list[MyOrganizationView]:
    response.headers["Cache-Control"] = "no-store"
    return [MyOrganizationView(organization=_org(item["organization"]), membership=_mem(item["membership"]))
            for item in service.my_organizations(principal)]


@router.get("/organizations/{organization_id}", response_model=OrganizationView)
def read_organization(organization_id: OrgId, principal: Principal, service: Service) -> OrganizationView:
    return _org(service.get(principal, organization_id))


@router.get("/organizations/{organization_id}/members", response_model=list[MembershipView])
def list_members(organization_id: OrgId, principal: Principal, service: Service) -> list[MembershipView]:
    return [_mem(row) for row in service.members(principal, organization_id)]


@router.put("/organizations/{organization_id}/members/{membership_id}/roles", response_model=MembershipView)
def change_roles(organization_id: OrgId, membership_id: Annotated[str, Path(pattern=_MEM)],
                 payload: RolesRequest, principal: Principal, service: Service) -> MembershipView:
    return _mem(service.set_roles(principal, organization_id, membership_id, payload.roles))


@router.delete("/organizations/{organization_id}/members/{membership_id}", status_code=204)
def remove_member(organization_id: OrgId, membership_id: Annotated[str, Path(pattern=_MEM)],
                  principal: Principal, service: Service) -> Response:
    service.remove_member(principal, organization_id, membership_id)
    return Response(status_code=204)


@router.post("/organizations/{organization_id}/invitations", response_model=InvitationCreated, status_code=201)
def invite_member(organization_id: OrgId, payload: InviteRequest, principal: Principal, service: Service,
                  response: Response) -> InvitationCreated:
    """The code is shown once and only its digest is stored; send it to the person yourself."""
    code, invitation = service.invite(principal, organization_id, payload.email, payload.roles)
    response.headers["Cache-Control"] = "no-store"
    return InvitationCreated(invitation=_inv(invitation), invitation_code=code)


@router.get("/organizations/{organization_id}/invitations", response_model=list[InvitationView])
def list_invitations(organization_id: OrgId, principal: Principal, service: Service) -> list[InvitationView]:
    return [_inv(row) for row in service.invitations(principal, organization_id)]


@router.delete("/organizations/{organization_id}/invitations/{invitation_id}", status_code=204)
def revoke_invitation(organization_id: OrgId, invitation_id: Annotated[str, Path(pattern=_INV)],
                      principal: Principal, service: Service) -> Response:
    service.revoke_invitation(principal, organization_id, invitation_id)
    return Response(status_code=204)


@router.post("/organization-invitations/accept", response_model=MembershipView)
def accept_invitation(payload: AcceptRequest, principal: Principal, service: Service) -> MembershipView:
    return _mem(service.accept_invitation(principal, payload.invitation_code))


@router.post("/organizations/{organization_id}/capabilities", response_model=CapabilityView, status_code=201)
def request_capability(organization_id: OrgId, payload: CapabilityRequest, principal: Principal,
                       service: Service) -> CapabilityView:
    data = payload.model_dump(by_alias=True, exclude={"type"})
    kind = payload.type
    plain = payload.model_dump(by_alias=False, exclude={"type", "authorizations", "data_protection"})
    return _cap(service.request_capability(principal, organization_id, kind, **plain,
                                           authorizations=data.get("authorizations"),
                                           data_protection=data.get("dataProtection")), service)


@router.get("/organizations/{organization_id}/capabilities", response_model=list[CapabilityView])
def list_capabilities(organization_id: OrgId, principal: Principal, service: Service) -> list[CapabilityView]:
    return [_cap(row, service) for row in service.capabilities(principal, organization_id)]


# ------------------------------------------------------------------ platform trust review
Reviewer = Annotated[AuthenticatedPrincipal, Depends(require_permission(Permission.TRUST_REVIEW_DECIDE))]


@router.get("/trust-review/organizations", response_model=list[ReviewItem])
def organization_queue(reviewer: Reviewer, service: Service,
                       state: Annotated[Literal["DRAFT", "SUBMITTED", "PENDING_VERIFICATION", "PENDING_MANUAL_REVIEW",
                                                "VERIFIED", "REJECTED", "SUSPENDED", "EXPIRED", "REVOKED",
                                                "ACTIVE"],  # ACTIVE: the pre-lifecycle name of VERIFIED
                                        Query(alias="status")] = "PENDING_MANUAL_REVIEW") -> list[ReviewItem]:
    return [ReviewItem(organization=_org(row), applicant_user_id=row["application"]["applicantUserId"],
                       applicant_title=row["application"]["applicantTitle"],
                       authority_evidence=row["application"]["authorityEvidence"],
                       official_contact=row["officialContact"], intended_use=row["application"]["intendedUse"],
                       entity_evidence_sources=list(_sources(row["organizationType"], row.get("jurisdiction"))["entity"]),
                       representative_evidence_sources=list(
                           _sources(row["organizationType"], row.get("jurisdiction"))["representative"]),
                       jurisdiction_adapter=_ADAPTERS.resolve(row.get("jurisdiction")).code,
                       first_approval_by=(row.get("pendingApproval") or {}).get("reviewerId"))
            for row in service.review_queue(organization_status(state).value)]


class VerificationRecordView(ApiModel):
    record_id: str
    method: str
    outcome: str
    actor: str
    detail: str
    evidence: dict[str, Any]
    valid_from: datetime | None
    valid_until: datetime | None
    created_at: datetime


@router.get("/trust-review/organizations/{organization_id}/verifications",
            response_model=list[VerificationRecordView])
def verification_records(organization_id: OrgId, reviewer: Reviewer, service: Service,
                         response: Response) -> list[VerificationRecordView]:
    """Every automated check and review decision for one organization, oldest first (trust reviewers only)."""
    response.headers["Cache-Control"] = "no-store"
    return [VerificationRecordView(record_id=row["_id"], method=row["method"], outcome=row["outcome"],
                                   actor=row["actor"], detail=row["detail"], evidence=row.get("evidence") or {},
                                   valid_from=row.get("validFrom"), valid_until=row.get("validUntil"),
                                   created_at=row["createdAt"])
            for row in service.verification_records(organization_id)]


@router.post("/trust-review/organizations/{organization_id}/decision", response_model=OrganizationView)
def decide_organization(organization_id: OrgId, payload: OrganizationDecision, reviewer: Reviewer,
                        service: Service, step_up: StepUpService = Depends(get_step_up_service),
                        registry: TrustRegistryService = Depends(get_trust_registry_service),
                        step_up_token: Annotated[str | None, Header(alias="X-Step-Up-Token")] = None,
                        ) -> OrganizationView:
    step_up.require(reviewer, step_up_token, action="trust-review.decide", resource=organization_id)
    data = payload.model_dump(by_alias=False)
    decision = data.pop("decision")
    return _org(service.decide_organization(reviewer, organization_id, decision, **data,
                                            trust_hook=GovernanceTrustBridge(registry)))


@router.get("/trust-review/capabilities", response_model=list[CapabilityView])
def capability_queue(reviewer: Reviewer, service: Service,
                     state: Annotated[Literal["PENDING", "ACTIVE", "REJECTED", "SUSPENDED", "REVOKED"],
                                      Query(alias="status")] = "PENDING") -> list[CapabilityView]:
    return [_cap(row, service) for row in service.capability_queue(state)]


@router.post("/trust-review/capabilities/{capability_id}/decision", response_model=CapabilityView)
def decide_capability(capability_id: Annotated[str, Path(pattern=_CAP)], payload: CapabilityDecision,
                      reviewer: Reviewer, service: Service, step_up: StepUpService = Depends(get_step_up_service),
                      registry: TrustRegistryService = Depends(get_trust_registry_service),
                      step_up_token: Annotated[str | None, Header(alias="X-Step-Up-Token")] = None,
                      ) -> CapabilityView:
    step_up.require(reviewer, step_up_token, action="trust-review.decide", resource=capability_id)
    return _cap(service.decide_capability(reviewer, capability_id, payload.decision, payload.note,
                                          trust_hook=GovernanceTrustBridge(registry),
                                          authority_verified=payload.authority_verified,
                                          authority_evidence=payload.authority_evidence,
                                          approved_credential_types=payload.approved_credential_types), service)


# ------------------------------------------------------------------ TASK 20: governance view of the registry
class RegistryHistoryEntry(ApiModel):
    status: str
    at: datetime


class EvidenceReference(ApiModel):
    """Which kinds of source the reviewer was pointed to and whether both checks were recorded. The evidence
    notes themselves stay with trust review: they may name people."""

    entity_sources: list[str]
    representative_sources: list[str]
    entity_verified: bool
    representative_verified: bool
    decided_at: datetime | None


class RegistryIssuer(ApiModel):
    capability_id: str
    issuer_did: str | None
    status: str
    credential_types: list[str]
    registry_status: str  # the trust registry record verification uses: active, suspended, revoked or NONE
    history: list[RegistryHistoryEntry]


class RegistryVerifier(ApiModel):
    capability_id: str
    client_id: str | None
    status: str
    credential_types: list[str]
    requested_claims: list[str]
    redirect_uris: list[str]
    history: list[RegistryHistoryEntry]


class RegistryOrganization(ApiModel):
    organization_id: str
    legal_name: str
    organization_type: str
    jurisdiction: str
    status: str
    evidence: EvidenceReference
    history: list[RegistryHistoryEntry]
    issuers: list[RegistryIssuer]
    verifiers: list[RegistryVerifier]


def _history(row: dict[str, Any]) -> list[RegistryHistoryEntry]:
    # Who decided stays out: the audit trail has it for those allowed to read it.
    return [RegistryHistoryEntry(status=h["status"], at=h["at"]) for h in row.get("history", [])]


@router.get("/trust-registry/organizations", response_model=list[RegistryOrganization])
def governance_registry(
    principal: Annotated[AuthenticatedPrincipal, Depends(require_permission(Permission.TRUST_REGISTRY_READ))],
    service: Service, registry: TrustRegistryService = Depends(get_trust_registry_service),
) -> list[RegistryOrganization]:
    """Verified organizations, their issuer and verifier capabilities, trust state and approval history.

    Read-only. Extensible: each entry maps onto an OpenID Federation entity statement later; nothing here
    needs that yet.
    """
    answer = []
    for organization, capabilities in service.registry_entries():
        review = organization.get("review") or {}
        sources = _sources(organization["organizationType"], organization.get("jurisdiction"))
        issuers, verifiers = [], []
        for cap in capabilities:
            details = cap.get("details") or {}
            if cap["type"] == "ISSUER":
                did = details.get("issuerDid")
                record = registry.get_trust_record(did) if isinstance(did, str) and did else None
                issuers.append(RegistryIssuer(
                    capability_id=cap["_id"], issuer_did=did, status=cap["status"],
                    credential_types=details.get("credentialTypes", []),
                    registry_status=record.trust_status.value if record else "NONE", history=_history(cap)))
            else:
                verifiers.append(RegistryVerifier(
                    capability_id=cap["_id"], client_id=details.get("clientId"), status=cap["status"],
                    credential_types=details.get("credentialTypes", []),
                    requested_claims=details.get("requestedClaims") or [],
                    redirect_uris=details.get("redirectUris") or [], history=_history(cap)))
        answer.append(RegistryOrganization(
            organization_id=organization["_id"], legal_name=organization["legalName"],
            organization_type=organization["organizationType"], jurisdiction=organization["jurisdiction"],
            status=organization_status(organization["status"]).value,
            evidence=EvidenceReference(
                entity_sources=list(sources["entity"]), representative_sources=list(sources["representative"]),
                entity_verified=bool(review.get("entityVerified")),
                representative_verified=bool(review.get("representativeVerified")),
                decided_at=review.get("decidedAt")),
            history=_history(organization), issuers=issuers, verifiers=verifiers))
    return answer


# ------------------------------------------------------------------ P-03: the organization's own audit trail
#: Events an organization's audit view can list. Each carries metadata.organizationId (OrganizationService).
ORGANIZATION_EVENT_TYPES = (
    "ORGANIZATION_APPLIED", "ORGANIZATION_DECIDED", "MEMBERSHIP_INVITED", "MEMBERSHIP_JOINED",
    "MEMBERSHIP_CHANGED", "CAPABILITY_REQUESTED", "CAPABILITY_DECIDED",
    # TASK 13: reached through the organization's own did:web and verification sessions.
    "VC_SIGNED", "VC_VERIFIED", "PRESENTATION_REJECTED",
)
_PROTOCOL_EVENTS = frozenset({"VC_SIGNED", "VC_VERIFIED", "PRESENTATION_REJECTED"})
#: The only detail keys shown; everything else in an event's metadata stays out of the response.
_SHOWN_DETAILS = ("decision", "capability", "claim_profile", "policy_result")
_MAX_RANGE_DAYS = 366


class OrgAuditActor(ApiModel):
    kind: Literal["MEMBER", "FORMER_MEMBER", "PLATFORM", "ORGANIZATION", "UNKNOWN"]
    reference: str | None = None
    roles: list[str] = Field(default_factory=list)


class OrgAuditEntry(ApiModel):
    event_id: str
    event_type: str
    created_at: datetime
    actor: OrgAuditActor
    subject: OrgAuditActor | None = None
    details: dict[str, str] = Field(default_factory=dict)


class OrgAuditPage(ApiModel):
    items: list[OrgAuditEntry]
    page: int
    page_size: int
    has_more: bool
    event_types: list[str]


def _reference(organization_id: str, user_id: str) -> str:
    """A short label that stays the same for one person within one organization; not the account id."""
    from hashlib import sha256

    return "m-" + sha256(f"{organization_id}:{user_id}".encode()).hexdigest()[:8]


def _who(organization_id: str, user_id: str | None, members: dict[str, dict[str, Any]], decided: bool) -> OrgAuditActor:
    member = members.get(user_id or "")
    if member is not None:
        kind = "FORMER_MEMBER" if member.get("status") == "REMOVED" else "MEMBER"
        return OrgAuditActor(kind=kind, reference=_reference(organization_id, user_id or ""),
                             roles=list(member.get("roles", [])))
    return OrgAuditActor(kind="PLATFORM" if decided else "UNKNOWN")


def _aware(value: datetime | None) -> datetime | None:
    return value if value is None or value.tzinfo else value.replace(tzinfo=UTC)


@router.get("/organizations/{organization_id}/audit", response_model=OrgAuditPage)
def organization_audit(
    organization_id: OrgId,
    principal: Principal,
    service: Service,
    response: Response,
    audit_events: AuditEventRepository = Depends(get_audit_event_repository),
    event_type: Annotated[list[Literal[ORGANIZATION_EVENT_TYPES]] | None, Query(alias="eventType")] = None,  # type: ignore[valid-type]
    since: Annotated[datetime | None, Query(alias="from")] = None,
    until: Annotated[datetime | None, Query(alias="to")] = None,
    page: Annotated[int, Query(ge=1, le=1000)] = 1,
    page_size: Annotated[int, Query(alias="pageSize", ge=1, le=100)] = 25,
) -> OrgAuditPage:
    """Read-only. Tenant scope is decided here from the stored membership: a non-member gets 404, a member
    without ``audit:read`` 403. Account ids, e-mail addresses and free-text notes are never returned."""
    members = service.audit_scope(principal, organization_id)
    since, until = _aware(since), _aware(until)
    if since and until and (until <= since or (until - since).days > _MAX_RANGE_DAYS):
        raise OrganizationError(f"Choose a date range of at most {_MAX_RANGE_DAYS} days, ending after it starts.")
    types = tuple(AuditEventType(value) for value in (event_type or ORGANIZATION_EVENT_TYPES))
    issuer_windows, session_ids = service.audit_links(organization_id)
    rows = audit_events.list_by_organization(
        organization_id, event_types=types, since=since, until=until,
        limit=page_size + 1, skip=(page - 1) * page_size,
        issuer_windows=issuer_windows, session_ids=session_ids,
    )
    items = []
    for event in rows[:page_size]:
        decided = event.event_type.value.endswith("_DECIDED")
        subject = None
        if event.subject_id and event.subject_id != organization_id and event.subject_id in members:
            subject = _who(organization_id, event.subject_id, members, False)
        # Issue and verify events: the actor is the organization's own identifier, not a person.
        actor = (OrgAuditActor(kind="ORGANIZATION") if event.event_type.value in _PROTOCOL_EVENTS
                 else _who(organization_id, event.actor_id, members, decided))
        if event.event_type.value in _PROTOCOL_EVENTS:
            subject = None  # credential and presentation ids stay out of the view
        items.append(OrgAuditEntry(
            event_id=str(event.id), event_type=event.event_type.value, created_at=event.created_at,
            actor=actor, subject=subject,
            details={key: str(event.metadata[key]) for key in _SHOWN_DETAILS if key in event.metadata},
        ))
    response.headers["Cache-Control"] = "no-store"
    return OrgAuditPage(items=items, page=page, page_size=page_size, has_more=len(rows) > page_size,
                        event_types=list(ORGANIZATION_EVENT_TYPES))
