/**
 * Organization workspaces for issuing and verifying.
 *
 * The identity service decides every issuer and verifier call from the caller's ACTIVE membership, role and the
 * organization's ACTIVE capability; it never trusts the browser. This module only:
 * - works out which organizations the signed-in person may issue or verify for, to show the right screens;
 * - remembers which one they chose (per browser, a convenience only);
 * - adds that choice as the `organizationId` query parameter to the issuer or verifier calls that accept it,
 *   which matters only to people who act for several organizations.
 */
import type { Capability, Membership, Organization, OrgRole } from "../api/organizations.ts";

export type WorkspaceKind = "issuer" | "verifier";

export interface OrganizationGrant {
  organizationId: string;
  legalName: string;
  issue: boolean;
  revoke: boolean;
  verify: boolean;
  issuerDid: string | null;
}

const ISSUE_ROLES: readonly OrgRole[] = ["ISSUER_MANAGER", "ISSUER_OPERATOR"];
const REVOKE_ROLES: readonly OrgRole[] = ["ISSUER_MANAGER"];
const VERIFY_ROLES: readonly OrgRole[] = ["VERIFIER_MANAGER", "VERIFIER_OPERATOR"];

/** Mirrors the server's role → permission map; the server stays the authority. */
export function grantsFor(
  organization: Organization,
  membership: Membership,
  capabilities: readonly Capability[],
): OrganizationGrant | null {
  if (organization.status !== "VERIFIED" || membership.status !== "ACTIVE") return null;
  const active = (type: Capability["type"]) =>
    capabilities.find((c) => c.organizationId === organization.organizationId && c.type === type && c.status === "ACTIVE");
  const issuer = active("ISSUER");
  const has = (roles: readonly OrgRole[]) => membership.roles.some((role) => roles.includes(role));
  const grant: OrganizationGrant = {
    organizationId: organization.organizationId,
    legalName: organization.legalName,
    issue: Boolean(issuer) && has(ISSUE_ROLES),
    revoke: Boolean(issuer) && has(REVOKE_ROLES),
    verify: Boolean(active("VERIFIER")) && has(VERIFY_ROLES),
    issuerDid: issuer?.issuerDid ?? null,
  };
  return grant.issue || grant.revoke || grant.verify ? grant : null;
}

// ------------------------------------------------------------------ which calls carry the choice
// Exactly the identity-service routes that resolve an organization scope (identity org_scope.py).
const ISSUER_CALLS: readonly [string, RegExp][] = [
  ["POST", /^\/api\/v1\/identity\/credentials\/sign$/],
  ["GET", /^\/api\/v1\/identity\/credentials\/issued$/],
  ["POST", /^\/api\/v1\/identity\/credentials\/[^/]+\/revoke$/],
  ["GET", /^\/api\/v1\/identity\/credentials\/[^/]+\/history$/],
  ["POST", /^\/api\/v1\/oid4vci\/offers$/],
  ["GET", /^\/api\/v1\/oid4vci\/offers$/],
  ["GET", /^\/api\/v1\/oid4vci\/offers\/[^/]+$/],
  ["GET", /^\/api\/v1\/identity\/reissuance-requests\/issuer$/],
  ["POST", /^\/api\/v1\/identity\/reissuance-requests\/[^/]+\/(approve|reject)$/],
];
const VERIFIER_CALLS: readonly [string, RegExp][] = [
  ["POST", /^\/api\/v1\/oid4vp\/requests$/],
  ["GET", /^\/api\/v1\/oid4vp\/requests$/],
  ["GET", /^\/api\/v1\/oid4vp\/requests\/[^/]+$/],
  ["POST", /^\/api\/v1\/identity\/presentation-challenges$/],
  ["GET", /^\/api\/v1\/identity\/presentation-challenges\/[^/]+$/],
  ["POST", /^\/api\/v1\/identity\/presentations\/verify$/],
];

export function workspaceForCall(method: string, path: string): WorkspaceKind | null {
  const bare = path.split("?")[0];
  const matches = (calls: readonly [string, RegExp][]) => calls.some(([m, re]) => m === method && re.test(bare));
  if (matches(ISSUER_CALLS)) return "issuer";
  if (matches(VERIFIER_CALLS)) return "verifier";
  return null;
}

// ------------------------------------------------------------------ the person's choice
const STORAGE_KEY = "ssi.organizationWorkspace";
const ORG_ID = /^org_[A-Za-z0-9_-]{8,40}$/;
const selection: Record<WorkspaceKind, string | null> = { issuer: null, verifier: null };

function readStored(): void {
  try {
    const raw = globalThis.localStorage?.getItem(STORAGE_KEY);
    const parsed: unknown = raw ? JSON.parse(raw) : null;
    if (parsed && typeof parsed === "object") {
      for (const kind of ["issuer", "verifier"] as const) {
        const value = (parsed as Record<string, unknown>)[kind];
        selection[kind] = typeof value === "string" && ORG_ID.test(value) ? value : null;
      }
    }
  } catch {
    // Storage may be blocked or hold something else; the choice then simply starts empty.
  }
}
readStored();

export function selectedOrganization(kind: WorkspaceKind): string | null {
  return selection[kind];
}

export function selectOrganization(kind: WorkspaceKind, organizationId: string | null): void {
  selection[kind] = organizationId && ORG_ID.test(organizationId) ? organizationId : null;
  try {
    globalThis.localStorage?.setItem(STORAGE_KEY, JSON.stringify(selection));
  } catch {
    // Not remembered across reloads; the current page still uses it.
  }
}

/** Forget the choice (sign-out), so the next person on this browser starts clean. */
export function clearOrganizationSelection(): void {
  selection.issuer = null;
  selection.verifier = null;
  try {
    globalThis.localStorage?.removeItem(STORAGE_KEY);
  } catch {
    // Nothing stored.
  }
}

/** The path with `organizationId` added when the call accepts it and a choice exists. */
export function withOrganization(method: string, path: string): string {
  const kind = workspaceForCall(method, path);
  const chosen = kind ? selection[kind] : null;
  if (!chosen || /[?&]organizationId=/.test(path)) return path;
  return `${path}${path.includes("?") ? "&" : "?"}organizationId=${encodeURIComponent(chosen)}`;
}
