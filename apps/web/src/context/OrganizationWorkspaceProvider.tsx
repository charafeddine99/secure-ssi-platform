import React, { useCallback, useEffect, useMemo, useState } from "react";
import { listCapabilities, listMyOrganizations } from "../api/organizations.ts";
import {
  grantsFor,
  selectOrganization,
  selectedOrganization,
  type OrganizationGrant,
  type WorkspaceKind,
} from "../lib/organizationWorkspace.ts";
import { useAuth } from "./AuthContext.ts";
import {
  OrganizationWorkspaceContext,
  type GrantName,
  type OrganizationWorkspaceValue,
} from "./OrganizationWorkspaceContext.ts";

const KIND_TEST: Record<WorkspaceKind, (grant: OrganizationGrant) => boolean> = {
  issuer: (grant) => grant.issue || grant.revoke,
  verifier: (grant) => grant.verify,
};

/** The chosen organization if it still qualifies, otherwise the first one that does (and remember it). */
function settle(kind: WorkspaceKind, grants: OrganizationGrant[]): OrganizationGrant | null {
  const eligible = grants.filter(KIND_TEST[kind]);
  const chosen = eligible.find((grant) => grant.organizationId === selectedOrganization(kind)) ?? eligible[0] ?? null;
  selectOrganization(kind, chosen?.organizationId ?? null);
  return chosen;
}

/**
 * Loads the signed-in person's organizations to show issuer and verifier screens to members whose organization
 * allows it. Display only: every call is authorized again by the identity service.
 */
export const OrganizationWorkspaceProvider: React.FC<{ children: React.ReactNode }> = ({ children }) => {
  const { user, status: authStatus } = useAuth();
  const [status, setStatus] = useState<OrganizationWorkspaceValue["status"]>("idle");
  const [grants, setGrants] = useState<OrganizationGrant[]>([]);
  const [current, setCurrent] = useState<OrganizationWorkspaceValue["current"]>({ issuer: null, verifier: null });

  const reload = useCallback(async () => {
    if (!user) {
      setGrants([]);
      setCurrent({ issuer: null, verifier: null });
      setStatus("idle");
      return;
    }
    setStatus("loading");
    try {
      const mine = (await listMyOrganizations()).filter(
        (row) => row.organization.status === "VERIFIED" && row.membership.status === "ACTIVE",
      );
      const rows = await Promise.all(mine.map(async (row) => ({
        ...row, capabilities: await listCapabilities(row.organization.organizationId),
      })));
      const next = rows
        .map((row) => grantsFor(row.organization, row.membership, row.capabilities))
        .filter((grant): grant is OrganizationGrant => grant !== null);
      setGrants(next);
      setCurrent({ issuer: settle("issuer", next), verifier: settle("verifier", next) });
      setStatus("ready");
    } catch {
      // Without the list nothing extra is shown; the account's own workspace still works.
      setGrants([]);
      setCurrent({ issuer: null, verifier: null });
      setStatus("unavailable");
    }
  }, [user]);

  useEffect(() => {
    if (authStatus !== "checking") void reload();
  }, [authStatus, reload]);

  const choose = useCallback((kind: WorkspaceKind, organizationId: string) => {
    const grant = grants.find((g) => g.organizationId === organizationId && KIND_TEST[kind](g));
    if (!grant) return;
    selectOrganization(kind, grant.organizationId);
    setCurrent((previous) => ({ ...previous, [kind]: grant }));
  }, [grants]);

  const allows = useCallback((grant: GrantName) => grants.some((g) => g[grant]), [grants]);

  const value = useMemo<OrganizationWorkspaceValue>(
    () => ({ status, grants, current, choose, reload, allows }),
    [status, grants, current, choose, reload, allows],
  );
  return <OrganizationWorkspaceContext.Provider value={value}>{children}</OrganizationWorkspaceContext.Provider>;
};
