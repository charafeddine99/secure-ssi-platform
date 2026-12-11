import { apiRequest, assertShape } from "../lib/http.ts";
import { stepUpHeaders } from "./stepUp.ts";

/**
 * Organizations, memberships, invitations and capabilities. The server re-checks the membership on every
 * call; the organization id in the path only selects which one, and roles are never sent as authority.
 */
const BASE = "/api/v1/identity";

export const ORGANIZATION_TYPES = ["UNIVERSITY", "GOVERNMENT", "COMPANY", "NONPROFIT", "CERTIFICATION_BODY", "OTHER_INSTITUTION"] as const;
export const ORG_ROLES = ["ORG_ADMIN", "ISSUER_MANAGER", "ISSUER_OPERATOR", "VERIFIER_MANAGER", "VERIFIER_OPERATOR", "ORG_AUDITOR"] as const;
export type OrganizationType = typeof ORGANIZATION_TYPES[number];
export type OrgRole = typeof ORG_ROLES[number];
export const TRUST_REVIEW_ACTION = "trust-review.decide";

export interface Organization {
  organizationId: string;
  legalName: string;
  organizationType: OrganizationType;
  jurisdiction: string;
  registrationReference: string | null;
  officialDomain: string | null;
  website: string | null;
  status: OrganizationStatus;
  requestedCapabilities: string[];
  createdAt: string;
  /** When trust review last verified the organization, and when that verification runs out. */
  verifiedAt?: string | null;
  verificationExpiresAt?: string | null;
  /** STEP 5: one reviewer approved; a second, different reviewer must approve too. */
  awaitingSecondApproval?: boolean;
}

/** The server's verification lifecycle; only a VERIFIED organization issues or verifies. */
export type OrganizationStatus =
  | "DRAFT" | "SUBMITTED" | "PENDING_VERIFICATION" | "PENDING_MANUAL_REVIEW" | "VERIFIED"
  | "REJECTED" | "SUSPENDED" | "EXPIRED" | "REVOKED";

export const organizationStatusLabel = (status: OrganizationStatus): string =>
  status.charAt(0) + status.slice(1).toLowerCase().replace(/_/g, " ");

export interface Membership {
  membershipId: string;
  userId: string;
  roles: OrgRole[];
  status: "PENDING" | "ACTIVE" | "REMOVED";
  acceptedAt: string | null;
}

export interface Invitation {
  invitationId: string;
  email: string;
  roles: OrgRole[];
  status: "OPEN" | "USED" | "REVOKED";
  expiresAt: string;
}

export interface Capability {
  capabilityId: string;
  organizationId: string;
  type: "ISSUER" | "VERIFIER";
  status: "PENDING" | "ACTIVE" | "REJECTED" | "SUSPENDED" | "REVOKED";
  credentialTypes: string[];
  purpose: string;
  issuerDid: string | null;
  clientId: string | null;
  redirectUris: string[] | null;
  /** Verifier capabilities (TASK 18): the only credentialSubject fields this verifier may ask for. */
  requestedClaims?: string[] | null;
  /** Issuer capabilities only (TASK 17): legal approval and technical set-up, decided by the server. */
  readiness?: IssuerReadiness | null;
  /** STEP 4: why the issuer may issue each type, and the verifier's data protection statement. */
  authorizations?: CredentialAuthorization[] | null;
  dataProtection?: DataProtectionStatement | null;
  /** What was asked for, when the reviewer approved fewer credential types. */
  requestedCredentialTypes?: string[] | null;
}

export type AuthorizationBasis = "ACCREDITATION" | "STATUTORY_MANDATE" | "LICENCE" | "OWN_RECORDS";
export const AUTHORIZATION_BASES: readonly { value: AuthorizationBasis; label: string }[] = [
  { value: "ACCREDITATION", label: "Accreditation" },
  { value: "STATUTORY_MANDATE", label: "Legal mandate" },
  { value: "LICENCE", label: "Licence" },
  { value: "OWN_RECORDS", label: "Our own records (staff, members, students)" },
];
export interface CredentialAuthorization { credentialType: string; basis: AuthorizationBasis; reference: string }

export type LegalBasis = "CONSENT" | "CONTRACT" | "LEGAL_OBLIGATION" | "LEGITIMATE_INTEREST" | "PUBLIC_TASK" | "VITAL_INTEREST";
export const LEGAL_BASES: readonly { value: LegalBasis; label: string }[] = [
  { value: "CONSENT", label: "Consent" },
  { value: "CONTRACT", label: "Contract" },
  { value: "LEGAL_OBLIGATION", label: "Legal obligation" },
  { value: "LEGITIMATE_INTEREST", label: "Legitimate interest" },
  { value: "PUBLIC_TASK", label: "Public task" },
  { value: "VITAL_INTEREST", label: "Vital interest" },
];
export interface DataProtectionStatement { legalBasis: LegalBasis; retentionDays: number; privacyPolicyUrl: string; controllerContact: string; scope: string }

export interface CapabilityRequest {
  type: "ISSUER" | "VERIFIER";
  credentialTypes: string[];
  purpose: string;
  issuerDid?: string;
  authorizations?: CredentialAuthorization[];
  clientId?: string;
  redirectUris?: string[];
  requestedClaims?: string[];
  dataProtection?: DataProtectionStatement;
}

export interface IssuerReadiness {
  ready: boolean;
  checks: { check: string; kind: "LEGAL" | "TECHNICAL"; passed: boolean; detail: string }[];
}

export interface OrganizationApplication {
  legalName: string;
  organizationType: OrganizationType;
  jurisdiction: string;
  registrationReference?: string;
  officialDomain?: string;
  website?: string;
  officialContact: string;
  applicantTitle: string;
  authorityEvidence: string;
  requestedCapabilities: ("ISSUER" | "VERIFIER")[];
  intendedUse: string;
}

export interface ReviewItem {
  organization: Organization;
  applicantUserId: string;
  applicantTitle: string;
  authorityEvidence: string;
  officialContact: string;
  intendedUse: string;
  /** Where to check, by hand, for this organization type. Nothing is queried automatically. */
  entityEvidenceSources?: string[];
  representativeEvidenceSources?: string[];
  /** Country adapter used for the sources (STEP 3) and who gave the first of two approvals (STEP 5). */
  jurisdictionAdapter?: string;
  firstApprovalBy?: string | null;
}

/** Same rule as the identity service: an approval says which source was checked and what it showed. */
export const MINIMUM_EVIDENCE_LENGTH = 10;

/** Empty optional fields are left out, so the server never sees "" as a value. */
function compact<T extends object>(value: T): T {
  return Object.fromEntries(Object.entries(value).filter(([, v]) => !(typeof v === "string" && v.trim() === ""))) as T;
}

export async function listMyOrganizations(): Promise<{ organization: Organization; membership: Membership }[]> {
  const body = await apiRequest<unknown>(`${BASE}/organizations/mine`);
  assertShape(Array.isArray(body), "organization list");
  return body as { organization: Organization; membership: Membership }[];
}

export const applyForOrganization = (application: OrganizationApplication, submit = true) =>
  apiRequest<Organization>(`${BASE}/organizations/applications`, { method: "POST", body: { ...compact(application), submit } });
/** A DRAFT goes to verification only when the applicant submits it. */
export const submitApplication = (organizationId: string) =>
  apiRequest<Organization>(`${BASE}/organizations/applications/${encodeURIComponent(organizationId)}/submit`, { method: "POST" });
/** An organization administrator asks for an expired verification to be done again. */
export const requestReverification = (organizationId: string) =>
  apiRequest<Organization>(`${BASE}/organizations/${encodeURIComponent(organizationId)}/reverification`, { method: "POST" });

export const listMembers = (orgId: string) => apiRequest<Membership[]>(`${BASE}/organizations/${encodeURIComponent(orgId)}/members`);

export const changeMemberRoles = (orgId: string, membershipId: string, roles: OrgRole[]) =>
  apiRequest<Membership>(`${BASE}/organizations/${encodeURIComponent(orgId)}/members/${encodeURIComponent(membershipId)}/roles`, { method: "PUT", body: { roles } });

export const removeMember = (orgId: string, membershipId: string) =>
  apiRequest<unknown>(`${BASE}/organizations/${encodeURIComponent(orgId)}/members/${encodeURIComponent(membershipId)}`, { method: "DELETE" });

/** The code comes back once; give it to the person yourself. Only its digest is stored. */
export const inviteMember = (orgId: string, email: string, roles: OrgRole[]) =>
  apiRequest<{ invitation: Invitation; invitationCode: string }>(`${BASE}/organizations/${encodeURIComponent(orgId)}/invitations`, { method: "POST", body: { email: email.trim(), roles } });

export const listInvitations = (orgId: string) => apiRequest<Invitation[]>(`${BASE}/organizations/${encodeURIComponent(orgId)}/invitations`);

export const revokeInvitation = (orgId: string, invitationId: string) =>
  apiRequest<unknown>(`${BASE}/organizations/${encodeURIComponent(orgId)}/invitations/${encodeURIComponent(invitationId)}`, { method: "DELETE" });

export const acceptInvitation = (invitationCode: string) =>
  apiRequest<Membership>(`${BASE}/organization-invitations/accept`, { method: "POST", body: { invitationCode: invitationCode.trim() } });

export const listCapabilities = (orgId: string) => apiRequest<Capability[]>(`${BASE}/organizations/${encodeURIComponent(orgId)}/capabilities`);

export const requestCapability = (orgId: string, request: CapabilityRequest) =>
  apiRequest<Capability>(`${BASE}/organizations/${encodeURIComponent(orgId)}/capabilities`, { method: "POST", body: compact(request) });

export const reviewQueue = (status: OrganizationStatus = "PENDING_MANUAL_REVIEW") => apiRequest<ReviewItem[]>(`${BASE}/trust-review/organizations?status=${encodeURIComponent(status)}`);
export const capabilityQueue = (status = "PENDING") => apiRequest<Capability[]>(`${BASE}/trust-review/capabilities?status=${encodeURIComponent(status)}`);

export const decideOrganization = (orgId: string, decision: { decision: string; entityVerified: boolean; entityEvidence: string; representativeVerified: boolean; representativeEvidence: string; note: string }, token: string | null) =>
  apiRequest<Organization>(`${BASE}/trust-review/organizations/${encodeURIComponent(orgId)}/decision`, { method: "POST", body: decision, headers: stepUpHeaders(token) });

export interface CapabilityDecisionBody { decision: string; note: string; authorityVerified?: boolean; authorityEvidence?: string; approvedCredentialTypes?: string[] }
export const decideCapability = (capabilityId: string, body: CapabilityDecisionBody, token: string | null) =>
  apiRequest<Capability>(`${BASE}/trust-review/capabilities/${encodeURIComponent(capabilityId)}/decision`, { method: "POST", body, headers: stepUpHeaders(token) });

/** P-03: one organization's own audit trail. Read-only; the server checks the membership on every call. */
export const ORGANIZATION_AUDIT_EVENT_TYPES = [
  "ORGANIZATION_APPLIED", "ORGANIZATION_DECIDED", "MEMBERSHIP_INVITED", "MEMBERSHIP_JOINED",
  "MEMBERSHIP_CHANGED", "CAPABILITY_REQUESTED", "CAPABILITY_DECIDED",
  // TASK 13: linked by the server through the organization's own did:web and verification sessions.
  "VC_SIGNED", "VC_VERIFIED", "PRESENTATION_REJECTED",
] as const;
export type OrganizationAuditEventType = typeof ORGANIZATION_AUDIT_EVENT_TYPES[number];

export interface OrganizationAuditActor {
  kind: "MEMBER" | "FORMER_MEMBER" | "PLATFORM" | "ORGANIZATION" | "UNKNOWN";
  reference: string | null;
  roles: string[];
}

export interface OrganizationAuditEntry {
  eventId: string;
  eventType: OrganizationAuditEventType;
  createdAt: string;
  actor: OrganizationAuditActor;
  subject: OrganizationAuditActor | null;
  details: Record<string, string>;
}

export interface OrganizationAuditPage {
  items: OrganizationAuditEntry[];
  page: number;
  pageSize: number;
  hasMore: boolean;
}

export interface OrganizationAuditFilter {
  eventType?: OrganizationAuditEventType | "";
  /** Inclusive start day, YYYY-MM-DD (UTC). */
  fromDay?: string;
  /** Inclusive end day, YYYY-MM-DD (UTC). */
  toDay?: string;
  page?: number;
  pageSize?: number;
}

const DAY = /^\d{4}-\d{2}-\d{2}$/;

/** Builds the query; whole days in UTC, the end day included (the server's "to" is exclusive). */
export function organizationAuditQuery(filter: OrganizationAuditFilter): string {
  const query = new URLSearchParams();
  if (filter.eventType) query.set("eventType", filter.eventType);
  if (filter.fromDay && DAY.test(filter.fromDay)) query.set("from", `${filter.fromDay}T00:00:00Z`);
  if (filter.toDay && DAY.test(filter.toDay)) {
    const end = new Date(`${filter.toDay}T00:00:00Z`);
    end.setUTCDate(end.getUTCDate() + 1);
    query.set("to", end.toISOString().replace(".000Z", "Z"));
  }
  query.set("page", String(filter.page ?? 1));
  query.set("pageSize", String(filter.pageSize ?? 25));
  return query.toString();
}

export async function listOrganizationAudit(orgId: string, filter: OrganizationAuditFilter = {}): Promise<OrganizationAuditPage> {
  const body = await apiRequest<OrganizationAuditPage>(
    `${BASE}/organizations/${encodeURIComponent(orgId)}/audit?${organizationAuditQuery(filter)}`);
  assertShape(Array.isArray(body?.items) && typeof body?.hasMore === "boolean", "organization audit page");
  return body;
}

/** TASK 20: verified organizations as governance sees them (trust-registry:read). Evidence notes never included. */
export interface RegistryHistory { status: string; at: string }
export interface RegistryOrganization {
  organizationId: string;
  legalName: string;
  organizationType: string;
  jurisdiction: string;
  status: "VERIFIED" | "SUSPENDED" | "EXPIRED" | "REVOKED";
  evidence: { entitySources: string[]; representativeSources: string[]; entityVerified: boolean; representativeVerified: boolean; decidedAt: string | null };
  history: RegistryHistory[];
  issuers: { capabilityId: string; issuerDid: string | null; status: string; credentialTypes: string[]; registryStatus: string; history: RegistryHistory[] }[];
  verifiers: { capabilityId: string; clientId: string | null; status: string; credentialTypes: string[]; requestedClaims: string[]; redirectUris: string[]; history: RegistryHistory[] }[];
}

export const listGovernanceRegistry = (signal?: AbortSignal) =>
  apiRequest<RegistryOrganization[]>(`${BASE}/trust-registry/organizations`, { signal });
