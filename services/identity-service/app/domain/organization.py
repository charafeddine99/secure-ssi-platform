"""Organizations, memberships and capabilities, kept apart from user accounts.

User account != Organization != Membership != Issuer/Verifier capability != Holder.

- A user account is a person (``users`` collection, unchanged).
- An Organization is the institution: its legal name, type and verification status.
- A Membership links one account to one organization with organization roles; a person can belong to
  several organizations with different roles and is still a personal Holder at the same time.
- A Capability (ISSUER or VERIFIER) is what an organization may do in the SSI ecosystem. It is applied
  for and approved separately: a verified organization is not automatically an issuer or a verifier.
- Holder stays a property of the person's own wallet, not an organization role or a login type.

The W3C VC Data Model 2.0 names holder, issuer and verifier as roles any entity can play; how a
platform authorizes an organization to play them is its own decision, made here.
"""

from enum import StrEnum
from types import MappingProxyType


class OrganizationType(StrEnum):
    UNIVERSITY = "UNIVERSITY"
    GOVERNMENT = "GOVERNMENT"
    COMPANY = "COMPANY"
    NONPROFIT = "NONPROFIT"
    CERTIFICATION_BODY = "CERTIFICATION_BODY"
    OTHER_INSTITUTION = "OTHER_INSTITUTION"


#: Where a trust reviewer checks, by hand, (1) that the organization exists and (2) that the applicant may act
#: for it. No registry is queried automatically: there is no API access to these sources, and none is pretended.
EVIDENCE_SOURCES: dict[OrganizationType, dict[str, tuple[str, ...]]] = {
    OrganizationType.UNIVERSITY: {
        "entity": ("YÖK university list (yok.gov.tr)", "Founding law or decree in the Resmî Gazete"),
        "representative": ("Letter of authority signed by the rector or secretary general",
                           "Confirmation through the university's official e-mail domain or KEP address"),
    },
    OrganizationType.COMPANY: {
        "entity": ("MERSİS record (mersis.gtb.gov.tr)", "Türkiye Ticaret Sicili Gazetesi entry"),
        "representative": ("İmza sirküleri or signature declaration",
                           "Board resolution or power of attorney naming the applicant"),
    },
    OrganizationType.GOVERNMENT: {
        "entity": ("Founding law, decree or regulation (mevzuat.gov.tr)", "Official website under gov.tr"),
        "representative": ("Official letter (EBYS/KEP) assigning the applicant",
                           "Call-back through the institution's published switchboard"),
    },
    OrganizationType.NONPROFIT: {
        "entity": ("Association register (DERBİS) or foundation register (VGM)", "Charter (tüzük / vakıf senedi)"),
        "representative": ("Board decision naming the applicant", "Confirmation through the registered address"),
    },
    OrganizationType.CERTIFICATION_BODY: {
        "entity": ("TÜRKAK accreditation record", "MERSİS or founding record of the legal person"),
        "representative": ("Letter of authority from the accredited body's management",
                           "Confirmation through the accreditation contact"),
    },
    OrganizationType.OTHER_INSTITUTION: {
        "entity": ("The official register that applies to its legal form",),
        "representative": ("A signed letter of authority, confirmed through an independent official channel",),
    },
}
#: An approval must say what was checked; a word or two is not evidence.
MINIMUM_EVIDENCE_LENGTH = 10


class OrganizationStatus(StrEnum):
    """Lifecycle of an organization's verification. Only the backend moves it, along ``TRANSITIONS``."""

    DRAFT = "DRAFT"  # being written by the applicant; nobody reviews it yet
    SUBMITTED = "SUBMITTED"  # sent; the automated verification step comes next
    PENDING_VERIFICATION = "PENDING_VERIFICATION"  # an automated source is being asked
    PENDING_MANUAL_REVIEW = "PENDING_MANUAL_REVIEW"  # a trust reviewer must check the evidence by hand
    VERIFIED = "VERIFIED"  # entity and applicant's authority verified, until the verification expires
    REJECTED = "REJECTED"
    SUSPENDED = "SUSPENDED"  # temporarily stopped; records and history stay
    EXPIRED = "EXPIRED"  # the verification ran out; it must be verified again before acting
    REVOKED = "REVOKED"  # permanently stopped; records and history stay


#: Stored values written before the lifecycle had VERIFIED. They are read as the new value until the
#: owner applies ``app.tools.organization_lifecycle_migration``; nothing rewrites them on read.
LEGACY_STATUS_ALIASES = MappingProxyType({"ACTIVE": OrganizationStatus.VERIFIED})

_S = OrganizationStatus
#: Every allowed move. Anything else is refused by ``OrganizationService``; REJECTED and REVOKED are final.
TRANSITIONS = MappingProxyType({
    _S.DRAFT: frozenset({_S.SUBMITTED}),
    _S.SUBMITTED: frozenset({_S.PENDING_VERIFICATION}),
    _S.PENDING_VERIFICATION: frozenset({_S.PENDING_MANUAL_REVIEW, _S.REJECTED}),
    _S.PENDING_MANUAL_REVIEW: frozenset({_S.VERIFIED, _S.REJECTED}),
    _S.VERIFIED: frozenset({_S.SUSPENDED, _S.EXPIRED, _S.REVOKED}),
    _S.SUSPENDED: frozenset({_S.VERIFIED, _S.EXPIRED, _S.REVOKED}),
    _S.EXPIRED: frozenset({_S.PENDING_VERIFICATION, _S.REVOKED}),
    _S.REJECTED: frozenset(),
    _S.REVOKED: frozenset(),
})
#: Statuses in which the organization has passed review at some point (shown in the governance registry).
REVIEWED_STATUSES = frozenset({_S.VERIFIED, _S.SUSPENDED, _S.EXPIRED, _S.REVOKED})


def organization_status(value: str | None) -> OrganizationStatus:
    """The lifecycle status of a stored value, reading legacy values as their new meaning."""
    if value in LEGACY_STATUS_ALIASES:
        return LEGACY_STATUS_ALIASES[value]
    return OrganizationStatus(value)


def stored_values(*statuses: OrganizationStatus) -> list[str]:
    """Stored values to query for these statuses, legacy aliases included."""
    wanted = set(statuses)
    return sorted({status.value for status in wanted} | {old for old, new in LEGACY_STATUS_ALIASES.items() if new in wanted})


def can_transition(current: OrganizationStatus, target: OrganizationStatus) -> bool:
    return target in TRANSITIONS[current]


class AuthorizationBasis(StrEnum):
    """Why an issuer may issue one credential type (STEP 4). Existing as an organization is not one of them."""

    ACCREDITATION = "ACCREDITATION"  # e.g. a higher-education or conformity-assessment accreditation
    STATUTORY_MANDATE = "STATUTORY_MANDATE"  # a law or regulation gives the organization this task
    LICENCE = "LICENCE"  # a licence or authorization from a competent authority
    OWN_RECORDS = "OWN_RECORDS"  # facts the organization itself keeps (its staff, members, students)


class LegalBasis(StrEnum):
    """The verifier's legal basis for asking holders for data (STEP 4); checked by a trust reviewer."""

    CONSENT = "CONSENT"
    CONTRACT = "CONTRACT"
    LEGAL_OBLIGATION = "LEGAL_OBLIGATION"
    LEGITIMATE_INTEREST = "LEGITIMATE_INTEREST"
    PUBLIC_TASK = "PUBLIC_TASK"
    VITAL_INTEREST = "VITAL_INTEREST"


#: Longest retention a verifier may declare (days); anything longer needs a different arrangement.
MAX_RETENTION_DAYS = 3650


class VerificationMethod(StrEnum):
    #: An automated source (registry adapter) was asked. STEP 3 adds the adapters; until then none answers.
    AUTOMATED = "AUTOMATED"
    #: A trust reviewer checked the evidence by hand and recorded what was checked.
    MANUAL_REVIEW = "MANUAL_REVIEW"


class VerificationOutcome(StrEnum):
    VERIFIED = "VERIFIED"
    REJECTED = "REJECTED"
    #: No automated source could decide (none configured for the jurisdiction, or it did not answer).
    UNAVAILABLE = "UNAVAILABLE"
    #: An official register confirmed the entity (STEP 3). The applicant's authority still needs a reviewer.
    ENTITY_MATCHED = "ENTITY_MATCHED"
    #: An official register did not find the entity. A reviewer decides; nothing is rejected automatically.
    ENTITY_NOT_MATCHED = "ENTITY_NOT_MATCHED"
    #: STEP 5: the first of two reviewers approved; a second, different reviewer must approve as well.
    FIRST_APPROVAL = "FIRST_APPROVAL"


#: How long one verification stays valid unless configured otherwise (IDENTITY_ORGANIZATION_VERIFICATION_VALIDITY_DAYS).
DEFAULT_VERIFICATION_VALIDITY_DAYS = 365
MINIMUM_VERIFICATION_VALIDITY_DAYS = 30
MAXIMUM_VERIFICATION_VALIDITY_DAYS = 1095


class MembershipStatus(StrEnum):
    PENDING = "PENDING"  # the applicant, until the organization is approved
    ACTIVE = "ACTIVE"
    REMOVED = "REMOVED"


class CapabilityType(StrEnum):
    ISSUER = "ISSUER"
    VERIFIER = "VERIFIER"


class CapabilityStatus(StrEnum):
    PENDING = "PENDING"
    ACTIVE = "ACTIVE"
    REJECTED = "REJECTED"
    SUSPENDED = "SUSPENDED"
    REVOKED = "REVOKED"


class OrgRole(StrEnum):
    ORG_ADMIN = "ORG_ADMIN"
    ISSUER_MANAGER = "ISSUER_MANAGER"
    ISSUER_OPERATOR = "ISSUER_OPERATOR"
    VERIFIER_MANAGER = "VERIFIER_MANAGER"
    VERIFIER_OPERATOR = "VERIFIER_OPERATOR"
    ORG_AUDITOR = "ORG_AUDITOR"


class OrgPermission(StrEnum):
    ORGANIZATION_READ = "organization:read"
    ORGANIZATION_MANAGE = "organization:manage"
    MEMBERSHIP_INVITE = "membership:invite"
    MEMBERSHIP_REMOVE = "membership:remove"
    MEMBERSHIP_ROLES_ASSIGN = "membership:roles:assign"
    ISSUER_CONFIGURE = "issuer:configure"
    CREDENTIAL_ISSUE = "credential:issue"
    CREDENTIAL_REVOKE = "credential:revoke"
    VERIFIER_CONFIGURE = "verifier:configure"
    PRESENTATION_VERIFY = "presentation:verify"
    AUDIT_READ = "audit:read"


_P = OrgPermission
ROLE_PERMISSIONS = MappingProxyType({
    # Organization administrators run the organization and its people. They do not issue or verify,
    # and they cannot approve their own organization's capabilities: that is a platform decision.
    OrgRole.ORG_ADMIN: frozenset({_P.ORGANIZATION_READ, _P.ORGANIZATION_MANAGE, _P.MEMBERSHIP_INVITE,
                                  _P.MEMBERSHIP_REMOVE, _P.MEMBERSHIP_ROLES_ASSIGN, _P.AUDIT_READ}),
    OrgRole.ISSUER_MANAGER: frozenset({_P.ORGANIZATION_READ, _P.ISSUER_CONFIGURE, _P.CREDENTIAL_ISSUE,
                                       _P.CREDENTIAL_REVOKE}),
    OrgRole.ISSUER_OPERATOR: frozenset({_P.ORGANIZATION_READ, _P.CREDENTIAL_ISSUE}),
    OrgRole.VERIFIER_MANAGER: frozenset({_P.ORGANIZATION_READ, _P.VERIFIER_CONFIGURE, _P.PRESENTATION_VERIFY}),
    OrgRole.VERIFIER_OPERATOR: frozenset({_P.ORGANIZATION_READ, _P.PRESENTATION_VERIFY}),
    OrgRole.ORG_AUDITOR: frozenset({_P.ORGANIZATION_READ, _P.AUDIT_READ}),
})

# Permissions that only make sense while the matching capability is ACTIVE.
CAPABILITY_FOR_PERMISSION = MappingProxyType({
    _P.ISSUER_CONFIGURE: CapabilityType.ISSUER,
    _P.CREDENTIAL_ISSUE: CapabilityType.ISSUER,
    _P.CREDENTIAL_REVOKE: CapabilityType.ISSUER,
    _P.VERIFIER_CONFIGURE: CapabilityType.VERIFIER,
    _P.PRESENTATION_VERIFY: CapabilityType.VERIFIER,
})


def permissions_for(roles: tuple[str, ...] | list[str]) -> frozenset[OrgPermission]:
    granted: set[OrgPermission] = set()
    for role in roles:
        granted |= ROLE_PERMISSIONS.get(OrgRole(role), frozenset())
    return frozenset(granted)


def parse_roles(values: list[str] | tuple[str, ...]) -> tuple[OrgRole, ...]:
    """Server-side allowlist: unknown roles are refused, duplicates dropped, order fixed."""
    chosen = {OrgRole(value) for value in values}
    if not chosen:
        raise ValueError("At least one organization role is required.")
    return tuple(role for role in OrgRole if role in chosen)


class OrganizationError(Exception):
    """A controlled refusal in the organization model, with a safe code and HTTP status."""

    status_code = 400
    code = "ORGANIZATION_ERROR"

    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.message = message


class OrganizationNotFoundError(OrganizationError):
    """Also used for organizations the caller is not a member of, so nothing leaks across tenants."""

    status_code = 404
    code = "ORGANIZATION_NOT_FOUND"


class OrganizationForbiddenError(OrganizationError):
    status_code = 403
    code = "ORGANIZATION_PERMISSION_DENIED"


class OrganizationStateError(OrganizationError):
    status_code = 409
    code = "ORGANIZATION_STATE_CONFLICT"


class InvitationInvalidError(OrganizationError):
    status_code = 400
    code = "INVITATION_INVALID"
