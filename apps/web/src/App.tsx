import React from "react";
import { BrowserRouter, useLocation } from "react-router-dom";
import { AuthProvider } from "./context/AuthProvider.tsx";
import { OrganizationWorkspaceProvider } from "./context/OrganizationWorkspaceProvider.tsx";
import { ToastProvider } from "./components/ui/Toast.tsx";
import { StepUpProvider } from "./components/ssi/StepUpProvider.tsx";
import { AppRoutes } from "./routes/AppRoutes.tsx";
import { AppearanceProvider } from "./theme/AppearanceProvider.tsx";
import { useRouteBackdrop } from "./theme/appearance.ts";

/** Keeps the shared background's density and artwork in step with the route, on every page. */
function RouteBackdrop() {
  useRouteBackdrop(useLocation().pathname);
  return null;
}

export default function App() {
  return (
    <AppearanceProvider>
      <AuthProvider>
        <OrganizationWorkspaceProvider>
        <ToastProvider>
          <StepUpProvider>
            <BrowserRouter>
              <RouteBackdrop />
              <AppRoutes />
            </BrowserRouter>
          </StepUpProvider>
        </ToastProvider>
        </OrganizationWorkspaceProvider>
      </AuthProvider>
    </AppearanceProvider>
  );
}
