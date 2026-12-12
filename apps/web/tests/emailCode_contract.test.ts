import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { RESEND_COOLDOWN_SECONDS, confirmEmailCode } from "../src/api/emailVerification.ts";

// Holder plan step 3 (2026-12-12): the 6-digit e-mail code confirms the mailbox only.
const identity = (path: string) => readFileSync(new URL(`../../../services/identity-service/app/${path}`, import.meta.url), "utf8");

test("the code route, format and cooldown match the identity service", () => {
  const routes = identity("api/v1/email_verification.py");
  assert.match(routes, /@router\.post\("\/confirm-code", status_code=204\)/);
  assert.match(routes, /_CODE = r"\^\[0-9\]\{6\}\$"/);
  assert.match(identity("config/email_verification_settings.py"), new RegExp(`resend_cooldown_seconds: int = ${RESEND_COOLDOWN_SECONDS}\\b`));
});

test("confirming sends the address and the digits only, signed out", async () => {
  const original = globalThis.fetch;
  const originalStorage = globalThis.localStorage;
  globalThis.localStorage = { getItem: () => null, setItem: () => undefined, removeItem: () => undefined, clear: () => undefined, key: () => null, length: 0 } as Storage;
  const calls: Array<{ url: string; init: RequestInit }> = [];
  globalThis.fetch = (async (input: unknown, init: RequestInit = {}) => {
    calls.push({ url: String(input), init });
    return new Response(null, { status: 204 });
  }) as typeof fetch;
  try {
    await confirmEmailCode(" holder@example.test ", "123 456");
    assert.equal(calls.length, 1);
    assert.match(calls[0].url, /\/api\/v1\/identity\/auth\/email-verification\/confirm-code$/);
    assert.deepEqual(JSON.parse(String(calls[0].init.body)), { email: "holder@example.test", code: "123456" });
    const headers = new Headers(calls[0].init.headers);
    assert.equal(headers.get("Authorization"), null);
  } finally {
    globalThis.fetch = original;
    globalThis.localStorage = originalStorage;
  }
});
