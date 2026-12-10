import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { beginTotpEnrollment, FACTOR_BINDING_ACTION, fetchMfaStatus, registerSecurityKey } from "../src/api/stepUp.ts";

// Contract for binding an extra authenticator (identity IDENTITY_FACTOR_BINDING_STEP_UP_REQUIRED).
const originalFetch = globalThis.fetch;
const originalLocalStorage = globalThis.localStorage;
// apiRequest sends nothing without the signed-in marker; stub it as the other contract tests do.
globalThis.localStorage = {
  getItem: () => "1",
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
const json = (body: unknown): Response =>
  new Response(JSON.stringify(body), { status: 200, headers: { "Content-Type": "application/json" } });

try {
  const backend = readFileSync(
    new URL("../../../services/identity-service/app/application/services/step_up_service.py", import.meta.url),
    "utf8",
  );
  check(backend.includes(`FACTOR_BINDING_ACTION = "${FACTOR_BINDING_ACTION}"`), "the step-up action matches the identity service constant");

  const calls: Array<{ url: string; init: RequestInit }> = [];
  globalThis.fetch = async (input, init = {}) => {
    calls.push({ url: String(input), init });
    return json({ secret: "JBSWY3DPEHPK3PXP", otpauthUri: "otpauth://totp/x" });
  };
  await beginTotpEnrollment("password");
  await beginTotpEnrollment("password", undefined, "step-up-token-1");
  check(!new Headers(calls[0].init.headers).has("X-Step-Up-Token"), "no step-up header without a token (unchanged default)");
  check(new Headers(calls[1].init.headers).get("X-Step-Up-Token") === "step-up-token-1", "TOTP enrolment forwards the step-up token");

  calls.length = 0;
  globalThis.fetch = async (input, init = {}) => {
    calls.push({ url: String(input), init });
    return json({ challenge: "c", rp: { id: "example.test" } });
  };
  try {
    await registerSecurityKey("password", "step-up-token-2");
  } catch {
    // The browser WebAuthn API is absent under Node; only the first request matters here.
  }
  check(calls[0]?.url.endsWith("/auth/webauthn/register/options") === true, "key registration starts with the options request");
  check(new Headers(calls[0].init.headers).get("X-Step-Up-Token") === "step-up-token-2", "key registration forwards the step-up token");

  globalThis.fetch = async () => json({ required: false, enrolled: true, method: "TOTP" });
  check((await fetchMfaStatus()).factorBindingStepUpRequired === undefined, "an older server without the field still parses");
  globalThis.fetch = async () => json({ required: false, enrolled: true, method: "TOTP", factorBindingStepUpRequired: true });
  check((await fetchMfaStatus()).factorBindingStepUpRequired === true, "the factor-binding flag is read when present");
} finally {
  globalThis.fetch = originalFetch;
  globalThis.localStorage = originalLocalStorage;
}

console.log(`factor binding contract: ${checks} checks passed`);
