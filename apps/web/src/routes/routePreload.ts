/** Shared lazy route loaders so navigation links can preload chunks on hover/focus. */
export const routeLoaders = {
  "/wallet": () => import("../pages/holder/WalletDashboard.tsx"),
  "/wallet/credentials": () => import("../pages/holder/CredentialDetailPage.tsx"),
  "/wallet/scan": () => import("../pages/holder/ScanQrPage.tsx"),
  "/wallet/consent": () => import("../pages/holder/PresentationConsentPage.tsx"),
  "/wallet/activity": () => import("../pages/holder/ActivityHistoryPage.tsx"),
  "/wallet/security": () => import("../pages/holder/SecuritySettingsPage.tsx"),
  "/issuer": () => import("../pages/issuer/IssuerDashboard.tsx"),
  "/issuer/templates": () => import("../pages/issuer/CredentialTemplatesPage.tsx"),
  "/issuer/issue": () => import("../pages/issuer/IssueCredentialPage.tsx"),
  "/issuer/revocations": () => import("../pages/issuer/RevocationRegistryPage.tsx"),
  "/verifier": () => import("../pages/verifier/VerifierDashboard.tsx"),
  "/verifier/request": () => import("../pages/verifier/CreateRequestPage.tsx"),
  "/verifier/verify": () => import("../pages/verifier/VerifyPresentationPage.tsx"),
  "/verifier/history": () => import("../pages/verifier/VerificationHistoryPage.tsx"),
  "/guardian": () => import("../pages/guardian/GuardianDashboard.tsx"),
  "/guardian/requests": () => import("../pages/guardian/RecoveryRequestsPage.tsx"),
  "/guardian/approve": () => import("../pages/guardian/ApproveRecoveryPage.tsx"),
  "/admin": () => import("../pages/admin/AdminDashboard.tsx"),
  "/admin/users": () => import("../pages/admin/AdminUsersPage.tsx"),
  "/admin/trust-registry": () => import("../pages/admin/TrustRegistryPage.tsx"),
  "/admin/contracts": () => import("../pages/admin/SmartContractsPage.tsx"),
  "/admin/audit": () => import("../pages/admin/AuditExplorerPage.tsx"),
  "/admin/fraud-monitor": () => import("../pages/admin/AiFraudMonitorPage.tsx"),
} as const;

const preloaded = new Set<string>();

export function preloadRoute(path: string): void {
  const clean = path.split("?")[0].split("#")[0];
  if (preloaded.has(clean)) return;
  const loader = routeLoaders[clean as keyof typeof routeLoaders];
  if (!loader) return;
  preloaded.add(clean);
  void loader().catch(() => {
    preloaded.delete(clean);
  });
}
