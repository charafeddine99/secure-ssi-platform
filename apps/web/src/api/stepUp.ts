import { apiRequest, assertShape } from "../lib/http.ts";
import { assertSecurityKey, createSecurityKey } from "../lib/webauthnClient.ts";

export interface MfaStatus {
  required: boolean;
  enrolled: boolean;
  method: string | null;
  /** Adding another authenticator needs one the account already has. Optional: older servers omit it. */
  factorBindingStepUpRequired?: boolean;
}

/** Step-up action for binding an extra authenticator; the resource is the user's own id. */
export const FACTOR_BINDING_ACTION = "account.factor.bind";
/** Step-up action for removing one security key; the resource is that key's id. */
export const FACTOR_REMOVAL_ACTION = "account.factor.remove";

const BASE = "/api/v1/identity/auth";

export async function fetchMfaStatus(): Promise<MfaStatus> {
  const body = await apiRequest<MfaStatus>(`${BASE}/mfa`);
  assertShape(body && typeof body.enrolled === "boolean" && typeof body.required === "boolean", "authenticator status");
  return body;
}

export async function beginTotpEnrollment(password: string, currentCode?: string, stepUpToken?: string | null): Promise<{ secret: string; otpauthUri: string }> {
  const body = await apiRequest<{ secret: string; otpauthUri: string }>(`${BASE}/mfa/totp`, {
    method: "POST",
    body: currentCode ? { password, currentCode } : { password },
    headers: stepUpHeaders(stepUpToken),
  });
  assertShape(body && typeof body.secret === "string", "authenticator enrollment");
  return body;
}

export async function confirmTotpEnrollment(code: string): Promise<MfaStatus> {
  return apiRequest<MfaStatus>(`${BASE}/mfa/totp/confirm`, { method: "POST", body: { code } });
}

export async function requestStepUpToken(action: string, resource: string, code: string): Promise<string> {
  const body = await apiRequest<{ stepUpToken?: unknown }>(`${BASE}/step-up`, {
    method: "POST",
    body: { action, resource, code },
  });
  assertShape(typeof body?.stepUpToken === "string", "step-up token");
  return body.stepUpToken as string;
}

/** Sent only on the one request it was issued for, and never stored. */
export function stepUpHeaders(token: string | null | undefined): Record<string, string> {
  return token ? { "X-Step-Up-Token": token } : {};
}

export interface SecurityKeyStatus {
  configured: boolean;
  enrolled: boolean;
}

export function fetchSecurityKeyStatus(): Promise<SecurityKeyStatus> {
  return apiRequest<SecurityKeyStatus>(`${BASE}/webauthn`);
}

export async function registerSecurityKey(password: string, stepUpToken?: string | null, name?: string): Promise<void> {
  const options = await apiRequest<Record<string, unknown>>(`${BASE}/webauthn/register/options`, { method: "POST", body: { password }, headers: stepUpHeaders(stepUpToken) });
  const credential = await createSecurityKey(options);
  const label = name?.trim();
  await apiRequest<SecurityKeyStatus>(`${BASE}/webauthn/register/verify`, { method: "POST", body: label ? { credential, name: label } : { credential } });
}

/** One of the user's own sign-in keys. Display data only: no public key or credential id. */
export interface SecurityKeySummary {
  id: string;
  name: string;
  kind: "synced_passkey" | "device_passkey" | "security_key" | "authenticator";
  createdAt: string | null;
  lastUsedAt: string | null;
}

export async function listSecurityKeys(): Promise<{ configured: boolean; items: SecurityKeySummary[] }> {
  const body = await apiRequest<{ configured?: unknown; items?: unknown }>(`${BASE}/webauthn/credentials`);
  assertShape(typeof body?.configured === "boolean" && Array.isArray(body.items), "security key list");
  return body as { configured: boolean; items: SecurityKeySummary[] };
}

export function renameSecurityKey(id: string, name: string): Promise<SecurityKeySummary> {
  return apiRequest<SecurityKeySummary>(`${BASE}/webauthn/credentials/${encodeURIComponent(id)}`, { method: "PATCH", body: { name: name.trim() } });
}

/** Needs a fresh step-up token for "account.factor.remove" on this very key. */
export async function removeSecurityKey(id: string, stepUpToken: string | null): Promise<void> {
  await apiRequest<unknown>(`${BASE}/webauthn/credentials/${encodeURIComponent(id)}`, { method: "DELETE", headers: stepUpHeaders(stepUpToken) });
}

export async function stepUpWithSecurityKey(action: string, resource: string): Promise<string> {
  const options = await apiRequest<Record<string, unknown>>(`${BASE}/webauthn/step-up/options`, { method: "POST", body: { action, resource } });
  const credential = await assertSecurityKey(options);
  const body = await apiRequest<{ stepUpToken?: unknown }>(`${BASE}/webauthn/step-up/verify`, { method: "POST", body: { action, resource, credential } });
  assertShape(typeof body?.stepUpToken === "string", "step-up token");
  return body.stepUpToken as string;
}

export async function changePassword(currentPassword: string, newPassword: string, stepUpToken?: string | null): Promise<void> {
  await apiRequest<unknown>(`${BASE}/password`, {
    method: "POST",
    headers: stepUpHeaders(stepUpToken),
    body: { currentPassword, newPassword },
  });
}
