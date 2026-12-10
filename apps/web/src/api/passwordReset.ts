import { apiRequest, assertShape } from "../lib/http.ts";

/** Self-service password reset by e-mail. No session: these calls are made signed out. */
const BASE = "/api/v1/identity/auth/password-reset";

export async function fetchPasswordResetAvailable(): Promise<boolean> {
  const body = await apiRequest<{ available?: unknown }>(BASE, { auth: "none", silentUnauthorized: true });
  assertShape(typeof body?.available === "boolean", "password reset availability");
  return body.available as boolean;
}

/** The server answers the same way whether or not the address has an account. */
export async function requestPasswordReset(email: string): Promise<string> {
  const body = await apiRequest<{ message?: unknown }>(`${BASE}/request`, {
    method: "POST",
    auth: "none",
    silentUnauthorized: true,
    body: { email: email.trim() },
  });
  assertShape(typeof body?.message === "string", "password reset answer");
  return body.message as string;
}

export async function confirmPasswordReset(token: string, newPassword: string): Promise<void> {
  await apiRequest<unknown>(`${BASE}/confirm`, {
    method: "POST",
    auth: "none",
    silentUnauthorized: true,
    body: { token, newPassword },
  });
}

/**
 * The reset link carries its token in the URL fragment, which browsers never send to a server.
 * Read it once, then remove it from the address bar and history.
 */
export function takeResetTokenFromLocation(location: Pick<Location, "hash" | "pathname" | "search">, history?: Pick<History, "replaceState">): string | null {
  const match = /(?:^#|&)token=([A-Za-z0-9_-]{32,128})(?:&|$)/.exec(location.hash);
  if (history && location.hash) history.replaceState(null, "", `${location.pathname}${location.search}`);
  return match ? match[1] : null;
}
