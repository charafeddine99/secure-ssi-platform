import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import {
  confirmPasswordReset,
  fetchPasswordResetAvailable,
  requestPasswordReset,
  takeResetTokenFromLocation,
} from "../src/api/passwordReset.ts";
import { FACTOR_REMOVAL_ACTION, listSecurityKeys, removeSecurityKey, renameSecurityKey } from "../src/api/stepUp.ts";
import { isLastFactor, KEY_KIND_LABEL } from "../src/lib/securityKeys.ts";

// Contract for password reset by e-mail and security-key management (identity-service, 2026-11-28).
const originalFetch = globalThis.fetch;
const originalLocalStorage = globalThis.localStorage;
let signedIn = true;
globalThis.localStorage = {
  getItem: () => (signedIn ? "1" : null),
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
  const stepUpSource = readFileSync(
    new URL("../../../services/identity-service/app/application/services/step_up_service.py", import.meta.url), "utf8");
  check(stepUpSource.includes(`FACTOR_REMOVAL_ACTION = "${FACTOR_REMOVAL_ACTION}"`), "the removal action matches the identity service");

  // Security keys
  globalThis.fetch = record({ configured: true, items: [{ id: "a".repeat(32), name: "Laptop", kind: "device_passkey", createdAt: null, lastUsedAt: null }] });
  const keys = await listSecurityKeys();
  check(keys.items.length === 1 && keys.items[0].name === "Laptop", "the key list parses");
  check(calls[0].url.endsWith("/api/v1/identity/auth/webauthn/credentials"), "the list goes through the gateway");

  calls.length = 0;
  globalThis.fetch = record({ id: "a".repeat(32), name: "Work laptop", kind: "device_passkey", createdAt: null, lastUsedAt: null });
  await renameSecurityKey("a".repeat(32), "  Work laptop ");
  check(calls[0].init.method === "PATCH" && JSON.parse(String(calls[0].init.body)).name === "Work laptop", "rename sends the trimmed name");

  calls.length = 0;
  globalThis.fetch = record(null, 204);
  await removeSecurityKey("a".repeat(32), "step-up-for-this-key");
  check(calls[0].init.method === "DELETE", "removal uses DELETE");
  check(new Headers(calls[0].init.headers).get("X-Step-Up-Token") === "step-up-for-this-key", "removal forwards its step-up token");
  check(calls[0].url.endsWith(`/webauthn/credentials/${"a".repeat(32)}`), "removal names the key in the path only");

  check(isLastFactor(1, false) && !isLastFactor(1, true) && !isLastFactor(2, false), "the last second factor is recognised");
  check(KEY_KIND_LABEL.synced_passkey === "Synced passkey", "kinds have labels");

  // Password reset works signed out and sends no Authorization header.
  signedIn = false;
  calls.length = 0;
  globalThis.fetch = record({ available: true });
  check((await fetchPasswordResetAvailable()) === true, "availability parses");
  globalThis.fetch = record({ status: "ACCEPTED", message: "If an account uses this address, a reset link will be sent to it." }, 202);
  const answer = await requestPasswordReset("  owner@example.test ");
  check(answer.includes("will be sent"), "the generic answer is shown as returned");
  check(JSON.parse(String(calls[1].init.body)).email === "owner@example.test", "the address is trimmed");
  check(!new Headers(calls[1].init.headers).has("Authorization"), "no Authorization header is sent");
  globalThis.fetch = record(null, 204);
  await confirmPasswordReset("t".repeat(43), "Brand-New-Long-Passphrase-2026");
  const sent = JSON.parse(String(calls[2].init.body));
  check(sent.token === "t".repeat(43) && sent.newPassword === "Brand-New-Long-Passphrase-2026", "confirm sends token and new password in the body");
  check(!calls[2].url.includes("t".repeat(43)), "the token never goes into a URL");

  // The fragment token is read once and removed from the address bar.
  const replaced: string[] = [];
  const history = { replaceState: (_s: unknown, _t: string, url?: string | URL | null) => { replaced.push(String(url)); } };
  const token = takeResetTokenFromLocation({ hash: `#token=${"x".repeat(43)}`, pathname: "/reset-password", search: "" }, history);
  check(token === "x".repeat(43), "the token is read from the fragment");
  check(replaced[0] === "/reset-password", "the fragment is removed from the address bar");
  check(takeResetTokenFromLocation({ hash: "#token=short", pathname: "/reset-password", search: "" }) === null, "a malformed token is ignored");
  check(takeResetTokenFromLocation({ hash: "", pathname: "/reset-password", search: "?token=" + "y".repeat(43) }) === null, "a token in the query string is not accepted");
} finally {
  globalThis.fetch = originalFetch;
  globalThis.localStorage = originalLocalStorage;
}
console.log(`Project completion contract checks passed: ${checks}`);
