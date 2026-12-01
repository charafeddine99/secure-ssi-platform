import React from "react";
import { Navigate, Route, Routes, useParams } from "react-router-dom";
import { PublicLayout } from "../layouts/PublicLayout.tsx";
import { AppShell } from "../layouts/AppShell.tsx";
import { RoleGuard } from "./RoleGuard.tsx";
import { LoadingState } from "../components/ui/States.tsx";
import { LandingPage } from "../pages/public/LandingPage.tsx";
import { EcosystemPage } from "../pages/public/EcosystemPage.tsx";
import { ArchitectureDocsPage } from "../pages/public/ArchitectureDocsPage.tsx";
import { LoginPage } from "../pages/public/LoginPage.tsx";
import { NotFoundPage } from "../pages/public/NotFoundPage.tsx";
import { routeLoaders } from "./routePreload.ts";

const lazy = <T, K extends keyof T>(loader: () => Promise<T>, name: K) =>
  React.lazy(() => loader().then((module) => ({ default: module[name] as unknown as React.ComponentType })));

const WalletDashboard = lazy(routeLoaders["/wallet"], "WalletDashboard");
const CredentialDetailPage = lazy(routeLoaders["/wallet/credentials"], "CredentialDetailPage");
const ScanQrPage = lazy(routeLoaders["/wallet/scan"], "ScanQrPage");
const PresentationConsentPage = lazy(routeLoaders["/wallet/consent"], "PresentationConsentPage");
const ActivityHistoryPage = lazy(routeLoaders["/wallet/activity"], "ActivityHistoryPage");
const SecuritySettingsPage = lazy(routeLoaders["/wallet/security"], "SecuritySettingsPage");

const IssuerDashboard = lazy(routeLoaders["/issuer"], "IssuerDashboard");
const CredentialTemplatesPage = lazy(routeLoaders["/issuer/templates"], "CredentialTemplatesPage");
const IssueCredentialPage = lazy(routeLoaders["/issuer/issue"], "IssueCredentialPage");
const RevocationRegistryPage = lazy(routeLoaders["/issuer/revocations"], "RevocationRegistryPage");

const VerifierDashboard = lazy(routeLoaders["/verifier"], "VerifierDashboard");
const CreateRequestPage = lazy(routeLoaders["/verifier/request"], "CreateRequestPage");
const VerifyPresentationPage = lazy(routeLoaders["/verifier/verify"], "VerifyPresentationPage");
const VerificationHistoryPage = lazy(routeLoaders["/verifier/history"], "VerificationHistoryPage");

const GuardianDashboard = lazy(routeLoaders["/guardian"], "GuardianDashboard");
const RecoveryRequestsPage = lazy(routeLoaders["/guardian/requests"], "RecoveryRequestsPage");
const ApproveRecoveryPage = lazy(routeLoaders["/guardian/approve"], "ApproveRecoveryPage");

const AdminDashboard = lazy(routeLoaders["/admin"], "AdminDashboard");
const AdminUsersPage = lazy(routeLoaders["/admin/users"], "AdminUsersPage");
const TrustRegistryPage = lazy(routeLoaders["/admin/trust-registry"], "TrustRegistryPage");
const SmartContractsPage = lazy(routeLoaders["/admin/contracts"], "SmartContractsPage");
const AuditExplorerPage = lazy(routeLoaders["/admin/audit"], "AuditExplorerPage");
const AiFraudMonitorPage = lazy(routeLoaders["/admin/fraud-monitor"], "AiFraudMonitorPage");

/** Legacy canonical URL /credentials/:id now resolves to the wallet route. */
const CredentialAlias: React.FC = () => {
  const { id = "" } = useParams();
  return <Navigate to={`/wallet/credentials/${encodeURIComponent(id)}`} replace />;
};

const guarded = (element: React.ReactNode, role: React.ComponentProps<typeof RoleGuard>["allowedRole"], permission?: React.ComponentProps<typeof RoleGuard>["requiredPermission"]) => (
  <RoleGuard allowedRole={role} requiredPermission={permission}>{element}</RoleGuard>
);

export const AppRoutes: React.FC = () => (
  <React.Suspense fallback={<div className="page-body"><div className="container-xl"><LoadingState label="Loading page" /></div></div>}>
    <Routes>
      <Route element={<PublicLayout />}>
        <Route index element={<LandingPage />} />
        <Route path="ecosystem" element={<EcosystemPage />} />
        <Route path="docs" element={<ArchitectureDocsPage />} />
      </Route>
      {/* Tabler single-page sign-in layout, without the public navbar. */}
      <Route path="login" element={<LoginPage />} />

      <Route element={<RoleGuard><AppShell /></RoleGuard>}>
        <Route path="wallet" element={guarded(<WalletDashboard />, "HOLDER", "wallets:read")} />
        <Route path="wallet/credentials/:id" element={guarded(<CredentialDetailPage />, "HOLDER", "wallets:credentials:read")} />
        <Route path="wallet/scan" element={guarded(<ScanQrPage />, "HOLDER", "wallets:read")} />
        <Route path="wallet/consent" element={guarded(<PresentationConsentPage />, "HOLDER", "presentations:create")} />
        <Route path="wallet/activity" element={guarded(<ActivityHistoryPage />, "HOLDER", "presentations:read")} />
        <Route path="wallet/security" element={guarded(<SecuritySettingsPage />, "HOLDER", "wallet:key:read")} />
        <Route path="credentials/:id" element={guarded(<CredentialAlias />, "HOLDER")} />
        <Route path="consent/presentation" element={guarded(<PresentationConsentPage />, "HOLDER", "presentations:create")} />

        <Route path="issuer" element={guarded(<IssuerDashboard />, "ISSUER", "credentials:sign")} />
        <Route path="issuer/templates" element={guarded(<CredentialTemplatesPage />, "ISSUER", "credentials:sign")} />
        <Route path="issuer/issue" element={guarded(<IssueCredentialPage />, "ISSUER", "credentials:sign")} />
        <Route path="issuer/revocations" element={guarded(<RevocationRegistryPage />, "ISSUER", "credentials:revoke")} />

        <Route path="verifier" element={guarded(<VerifierDashboard />, "VERIFIER", "presentations:verify")} />
        <Route path="verifier/request" element={guarded(<CreateRequestPage />, "VERIFIER", "presentations:verify")} />
        <Route path="verifier/verify" element={guarded(<VerifyPresentationPage />, "VERIFIER", "presentations:verify")} />
        <Route path="verifier/history" element={guarded(<VerificationHistoryPage />, "VERIFIER", "presentations:read")} />

        {/* Guardian duties are an assignment on a Holder account, not a separate Identity role. */}
        <Route path="guardian" element={guarded(<GuardianDashboard />, "HOLDER")} />
        <Route path="guardian/requests" element={guarded(<RecoveryRequestsPage />, "HOLDER")} />
        <Route path="guardian/approve/:id" element={guarded(<ApproveRecoveryPage />, "HOLDER")} />

        <Route path="admin" element={guarded(<AdminDashboard />, "ADMIN", "admin:operations:read")} />
        <Route path="admin/users" element={guarded(<AdminUsersPage />, "ADMIN", "admin:users:read")} />
        <Route path="admin/trust-registry" element={guarded(<TrustRegistryPage />, "ADMIN", "admin:operations:read")} />
        <Route path="admin/contracts" element={guarded(<SmartContractsPage />, "ADMIN", "admin:operations:read")} />
        <Route path="admin/audit" element={guarded(<AuditExplorerPage />, "ADMIN", "admin:operations:read")} />
        <Route path="admin/fraud-monitor" element={guarded(<AiFraudMonitorPage />, "ADMIN", "admin:operations:read")} />
      </Route>

      <Route element={<PublicLayout />}>
        <Route path="*" element={<NotFoundPage />} />
      </Route>
    </Routes>
  </React.Suspense>
);
