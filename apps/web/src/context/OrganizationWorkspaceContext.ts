import { createContext, useContext } from "react";
import type { OrganizationGrant, WorkspaceKind } from "../lib/organizationWorkspace.ts";

export type GrantName = "issue" | "revoke" | "verify";

export interface OrganizationWorkspaceValue {
  status: "idle" | "loading" | "ready" | "unavailable";
  /** Organizations whose ACTIVE membership, role and capability allow issuing or verifying. */
  grants: OrganizationGrant[];
  /** The organization the issuer or verifier screens currently act for. */
  current: Record<WorkspaceKind, OrganizationGrant | null>;
  choose: (kind: WorkspaceKind, organizationId: string) => void;
  reload: () => Promise<void>;
  /** True when some organization grants this to the signed-in person. */
  allows: (grant: GrantName) => boolean;
}

export const OrganizationWorkspaceContext = createContext<OrganizationWorkspaceValue | null>(null);

const EMPTY: OrganizationWorkspaceValue = {
  status: "idle",
  grants: [],
  current: { issuer: null, verifier: null },
  choose: () => undefined,
  reload: async () => undefined,
  allows: () => false,
};

/** Outside the provider (tests, public pages) nothing is granted. */
export function useOrganizationWorkspace(): OrganizationWorkspaceValue {
  return useContext(OrganizationWorkspaceContext) ?? EMPTY;
}

export const KIND_OF_GRANT: Record<GrantName, WorkspaceKind> = { issue: "issuer", revoke: "issuer", verify: "verifier" };
