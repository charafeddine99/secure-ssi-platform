import { apiRequest, assertShape } from "../lib/http.ts";
import type { ProofOfWorkChallenge } from "../lib/proofOfWork.ts";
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
  /** Holder sign-up: the notice version read and the terms version accepted (see getSignUpDocuments). */
  privacyNoticeVersion?: string;
  termsVersion?: string;
  acceptedTerms?: boolean;
  /** Holder sign-up: the solved challenge from getSignUpChallenge (base64 JSON, ALTCHA format). */
  proofOfWork?: string;
  /** The hidden honeypot field; people leave it empty. */
  website?: string;
}

/** A fresh proof-of-work challenge; "required" is false only where the deployment switched the check off. */
export async function getSignUpChallenge(): Promise<ProofOfWorkChallenge & { required: boolean }> {
  const body = await apiRequest<Record<string, unknown>>("/api/v1/identity/auth/sign-up-challenge", { auth: "none" });
  assertShape(
    typeof body?.required === "boolean" && typeof body?.challenge === "string" && typeof body?.salt === "string"
      && typeof body?.signature === "string" && typeof body?.maxnumber === "number" && typeof body?.algorithm === "string",
    "sign-up challenge",
  );
  return body as unknown as ProofOfWorkChallenge & { required: boolean };
}

export interface SignUpDocument { kind: "privacy-notice" | "terms-of-use"; version: string; status: "PLACEHOLDER" | "APPROVED" }

/** The current privacy notice and terms versions; PLACEHOLDER until legal review. */
export async function getSignUpDocuments(): Promise<SignUpDocument[]> {
  const body = await apiRequest<{ documents?: unknown }>("/api/v1/identity/auth/sign-up-documents", { auth: "none" });
  assertShape(Array.isArray(body?.documents), "sign-up documents");
  return body.documents as SignUpDocument[];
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

/** STEP 5: an invitation works only after a second, different administrator approved it. */
export interface PendingInvitation { invitationId: string; email: string; role: PlatformRole; invitedBy: string; approvedBy: string | null; expiresAt: string }

export const listInvitations = () => apiRequest<PendingInvitation[]>("/api/v1/identity/admin/invitations");

export const approveInvitation = (invitationId: string, stepUpToken: string | null) =>
  apiRequest<PendingInvitation>(`/api/v1/identity/admin/invitations/${encodeURIComponent(invitationId)}/approve`, {
    method: "POST",
    headers: stepUpHeaders(stepUpToken),
  });
