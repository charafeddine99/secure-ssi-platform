import type { AppRole, IdentityPermission } from "../api/session.ts";

export interface NavItem {
  to: string;
  label: string;
  icon: "wallet" | "inbox" | "shield" | "users" | "clock" | "home" | "file" | "plus" | "rotate" | "search" | "check" | "history" | "database" | "cpu" | "landmark" | "archive" | "lifebuoy";
  permission?: IdentityPermission;
  end?: boolean;
}

/** Navigation is derived from the server-issued role and permissions only. */
export const NAVIGATION: Record<AppRole, NavItem[]> = {
  HOLDER: [
    { to: "/wallet", label: "My wallet", icon: "wallet", permission: "wallets:read", end: true },
    { to: "/wallet/scan", label: "Receive or share", icon: "inbox", permission: "wallets:read" },
    { to: "/wallet/security", label: "Keys & recovery", icon: "lifebuoy", permission: "wallet:key:read" },
    { to: "/wallet/backup", label: "Credential backup", icon: "archive", permission: "wallets:backup" },
    { to: "/guardian", label: "Guardian tasks", icon: "users", end: true },
    { to: "/wallet/activity", label: "Activity", icon: "clock", permission: "presentations:read" },
    { to: "/organizations", label: "Organizations", icon: "landmark" },
    { to: "/account/security", label: "Account security", icon: "shield" },
  ],
  ISSUER: [
    { to: "/issuer", label: "Overview", icon: "home", permission: "credentials:sign", end: true },
    { to: "/issuer/templates", label: "Credential types", icon: "file", permission: "credentials:sign" },
    { to: "/issuer/issue", label: "Create offer", icon: "plus", permission: "credentials:sign" },
    { to: "/issuer/revocations", label: "Status & revocation", icon: "rotate", permission: "credentials:revoke" },
    { to: "/organizations", label: "Organizations", icon: "landmark" },
    { to: "/account/security", label: "Account security", icon: "shield" },
  ],
  VERIFIER: [
    { to: "/verifier", label: "Overview", icon: "home", permission: "presentations:verify", end: true },
    { to: "/verifier/request", label: "New request", icon: "plus", permission: "presentations:verify" },
    { to: "/verifier/verify", label: "Verify presentation", icon: "check", permission: "presentations:verify" },
    { to: "/verifier/history", label: "History", icon: "history", permission: "presentations:read" },
    { to: "/organizations", label: "Organizations", icon: "landmark" },
    { to: "/account/security", label: "Account security", icon: "shield" },
  ],
  ADMIN: [
    { to: "/admin", label: "Platform health", icon: "home", permission: "admin:operations:read", end: true },
    { to: "/admin/users", label: "Users & issuer scope", icon: "users", permission: "admin:users:read" },
    { to: "/admin/trust-registry", label: "Trust registry", icon: "landmark", permission: "admin:operations:read" },
    { to: "/admin/trust-review", label: "Trust review", icon: "check", permission: "trust-review:decide" },
    { to: "/admin/audit", label: "Audit log", icon: "history", permission: "platform-audit:read" },
    { to: "/admin/recovery", label: "Recovery oversight", icon: "lifebuoy", permission: "admin:operations:read" },
    { to: "/admin/backups", label: "Platform backup", icon: "archive", permission: "admin:backup:read" },
    { to: "/admin/contracts", label: "Optional anchoring", icon: "database", permission: "admin:operations:read" },
    { to: "/admin/intelligence", label: "Security intelligence", icon: "shield", permission: "admin:operations:read" },
    // No "Organizations" here: platform staff never belong to an organization (P-02); they review them.
    { to: "/account/security", label: "Account security", icon: "check" },
  ],
};

/** Issuer and verifier screens for members of an organization; each needs that grant from the organization. */
export type OrganizationNavItem = NavItem & { grant: "issue" | "revoke" | "verify" };
const GRANT_FOR: Partial<Record<IdentityPermission, OrganizationNavItem["grant"]>> = {
  "credentials:sign": "issue",
  "credentials:revoke": "revoke",
  "presentations:verify": "verify",
  "presentations:read": "verify",
};
const organizationItems = (role: "ISSUER" | "VERIFIER"): OrganizationNavItem[] =>
  NAVIGATION[role].flatMap((item) => {
    const grant = item.permission ? GRANT_FOR[item.permission] : undefined;
    return grant ? [{ ...item, grant }] : [];
  });
export const ORGANIZATION_NAVIGATION: Record<"issuer" | "verifier", OrganizationNavItem[]> = {
  issuer: organizationItems("ISSUER"),
  verifier: organizationItems("VERIFIER"),
};

export function roleHomePath(role: AppRole, permissions?: readonly IdentityPermission[]): string {
  switch (role) {
    case "HOLDER": return "/wallet";
    case "ISSUER": return "/issuer";
    case "VERIFIER": return "/verifier";
    case "ADMIN": {
      // Trust reviewers and platform auditors hold one duty each: open the first page they may use.
      if (!permissions) return "/admin";
      const first = NAVIGATION.ADMIN.find((item) => !item.permission || permissions.includes(item.permission));
      return first?.to ?? "/account/security";
    }
  }
}
