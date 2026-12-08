import { apiRequest, assertShape } from "../lib/http.ts";

/** E-mail address confirmation for new accounts (P-01). Signed out: no session is sent. */
const BASE = "/api/v1/identity/auth/email-verification";

/** The identity service refuses sign-in with this code until the address is confirmed. */
export const EMAIL_NOT_VERIFIED = "EMAIL_NOT_VERIFIED";

/** Raised by sign-in when the password was right but the address is not confirmed yet. */
export class EmailNotVerifiedError extends Error {
  constructor() {
    super("Confirm your e-mail address first: open the link we sent to it, then sign in.");
    this.name = "EmailNotVerifiedError";
  }
}

/** The server answers the same way whether or not the address has an account that needs confirming. */
export async function resendEmailVerification(email: string): Promise<string> {
  const body = await apiRequest<{ message?: unknown }>(`${BASE}/resend`, {
    method: "POST",
    auth: "none",
    silentUnauthorized: true,
    body: { email: email.trim() },
  });
  assertShape(typeof body?.message === "string", "e-mail verification answer");
  return body.message as string;
}

export async function confirmEmailVerification(token: string): Promise<void> {
  await apiRequest<unknown>(`${BASE}/confirm`, {
    method: "POST",
    auth: "none",
    silentUnauthorized: true,
    body: { token },
  });
}

/**
 * The confirmation link carries its token in the URL fragment, which browsers never send to a server.
 * Read it once, then remove it from the address bar and history.
 */
export function takeVerificationTokenFromLocation(
  location: Pick<Location, "hash" | "pathname" | "search">,
  history?: Pick<History, "replaceState">,
): string | null {
  const match = /(?:^#|&)token=([A-Za-z0-9_-]{32,128})(?:&|$)/.exec(location.hash);
  if (history && location.hash) history.replaceState(null, "", `${location.pathname}${location.search}`);
  return match ? match[1] : null;
}
