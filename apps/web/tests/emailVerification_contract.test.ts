import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import {
  EMAIL_NOT_VERIFIED,
  EmailNotVerifiedError,
  confirmEmailVerification,
  resendEmailVerification,
  takeVerificationTokenFromLocation,
} from "../src/api/emailVerification.ts";
import { authenticateBackend } from "../src/api/session.ts";

// Contract for e-mail address confirmation of new accounts (identity-service P-01, 2026-12-08).
const originalFetch = globalThis.fetch;
const originalLocalStorage = globalThis.localStorage;
globalThis.localStorage = {
  getItem: () => null,
  setItem: () => undefined,
  removeItem: () => undefined,
  clear: () => undefined,
  key: () => null,
  length: 0,
} as Storage;
let checks = 0;
const check = (condition: boolean, message: string): void => {
  assert.equal(condition, true, message);
  checks += 1;
};
const json = (body: unknown, status = 200): Response =>
  new Response(status === 204 ? null : JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
const calls: Array<{ url: string; init: RequestInit }> = [];
const record = (body: unknown, status = 200) => async (input: unknown, init: RequestInit = {}) => {
  calls.push({ url: String(input), init });
  return json(body, status);
};

try {
  const identity = (path: string) => readFileSync(new URL(`../../../services/identity-service/app/${path}`, import.meta.url), "utf8");
  check(identity("domain/exceptions.py").includes(`"${EMAIL_NOT_VERIFIED}"`), "the refusal code matches the identity service");
  check(identity("api/v1/email_verification.py").includes(`prefix="/auth/email-verification"`), "the route prefix matches");
  check(identity("application/services/email_verification_service.py").includes("/verify-email#token="), "the e-mailed link opens /verify-email");

  // Resend: signed out, trimmed, the generic answer shown as returned.
  globalThis.fetch = record({ status: "ACCEPTED", message: "If an account with this address still needs confirming, a new link will be sent to it." }, 202);
  const answer = await resendEmailVerification("  new.person@example.test ");
  check(answer.startsWith("If an account"), "the generic answer is shown as returned");
  check(calls[0].url.endsWith("/api/v1/identity/auth/email-verification/resend"), "resend goes through the gateway");
  check(JSON.parse(String(calls[0].init.body)).email === "new.person@example.test", "the address is trimmed");
  check(!new Headers(calls[0].init.headers).has("Authorization"), "no Authorization header is sent");

  // Confirm: the token travels in the body only.
  calls.length = 0;
  globalThis.fetch = record(null, 204);
  await confirmEmailVerification("t".repeat(43));
  check(JSON.parse(String(calls[0].init.body)).token === "t".repeat(43), "confirm sends the token in the body");
  check(!calls[0].url.includes("t".repeat(43)), "the token never goes into a URL");

  // A bad link surfaces its code, so the page can offer a new one.
  globalThis.fetch = record({ error: { code: "EMAIL_VERIFICATION_LINK_INVALID", message: "This link no longer works." } }, 400);
  const refused = await confirmEmailVerification("u".repeat(43)).then(() => null, (error: unknown) => error);
  check((refused as { code?: string } | null)?.code === "EMAIL_VERIFICATION_LINK_INVALID", "an invalid link keeps its code");

  // Sign-in: the unconfirmed-address refusal is told apart from a wrong password and from an outage.
  globalThis.fetch = record({ error: { code: EMAIL_NOT_VERIFIED, message: "Confirm your e-mail address first." } }, 403);
  const unverified = await authenticateBackend("new.person@example.test", "Long-Enough-Passphrase-2026!").then(() => null, (error: unknown) => error);
  check(unverified instanceof EmailNotVerifiedError, "EMAIL_NOT_VERIFIED becomes its own error");
  globalThis.fetch = record({ error: { code: "INVALID_CREDENTIALS", message: "nope" } }, 401);
  check((await authenticateBackend("someone@example.test", "wrong")) === null, "a wrong password still answers null");
  globalThis.fetch = record({ error: { code: "FORBIDDEN", message: "nope" } }, 403);
  const other = await authenticateBackend("someone@example.test", "x").then(() => null, (error: unknown) => error);
  check(other instanceof Error && !(other instanceof EmailNotVerifiedError), "another 403 is not taken for an unconfirmed address");

  // The fragment token is read once and removed from the address bar.
  const replaced: string[] = [];
  const history = { replaceState: (_s: unknown, _t: string, url?: string | URL | null) => { replaced.push(String(url)); } };
  check(takeVerificationTokenFromLocation({ hash: `#token=${"x".repeat(43)}`, pathname: "/verify-email", search: "" }, history) === "x".repeat(43), "the token is read from the fragment");
  check(replaced[0] === "/verify-email", "the fragment is removed from the address bar");
  check(takeVerificationTokenFromLocation({ hash: "#token=short", pathname: "/verify-email", search: "" }) === null, "a malformed token is ignored");
  check(takeVerificationTokenFromLocation({ hash: "", pathname: "/verify-email", search: "?token=" + "y".repeat(43) }) === null, "a token in the query string is not accepted");

  const page = readFileSync(new URL("../src/pages/public/VerifyEmailPage.tsx", import.meta.url), "utf8");
  check(page.includes("onClick={onConfirm}") && !/useEffect\([^)]*confirmEmailVerification/.test(page), "confirming needs a click, not a page load");
  check(readFileSync(new URL("../src/routes/AppRoutes.tsx", import.meta.url), "utf8").includes('path="verify-email"'), "the route exists");
  console.log(`email verification contract: ${checks} checks passed`);
} finally {
  globalThis.fetch = originalFetch;
  globalThis.localStorage = originalLocalStorage;
}
