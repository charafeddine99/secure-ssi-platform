import { apiRequest, assertShape } from "../lib/http.ts";
import { stepUpHeaders } from "./stepUp.ts";

// Public sign-up creates personal (holder) accounts only; "admin" needs a one-time invitation. Issuer and
// verifier access comes from an approved organization, never from the sign-up form.
export type RegistrationRole = "holder" | "admin";

export interface RegistrationInput {
  email: string;
  displayName: string;
  password: string;
  role: RegistrationRole;
  invitationCode?: string;
}

export async function registerAccount(input: RegistrationInput): Promise<string> {
  const body = await apiRequest<{ message?: unknown }>("/api/v1/identity/auth/register", {
    method: "POST",
    body: input,
    auth: "none",
  });
  assertShape(typeof body?.message === "string", "registration response");
  return body.message as string;
}

/** Platform roles an invitation can grant (P-02). Organization roles come from organization invitations. */
export type PlatformRole = "admin" | "trust_reviewer" | "platform_auditor";

export async function inviteAdministrator(email: string, stepUpToken: string | null, role: PlatformRole = "admin"): Promise<string> {
  const body = await apiRequest<{ invitationCode?: unknown }>("/api/v1/identity/admin/invitations", {
    method: "POST",
    body: { email, role },
    headers: stepUpHeaders(stepUpToken),
  });
  assertShape(typeof body?.invitationCode === "string", "invitation");
  return body.invitationCode as string;
}
