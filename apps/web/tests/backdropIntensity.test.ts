import assert from "node:assert/strict";
import test from "node:test";
import { effectiveBackdrop, intensityForPath } from "../src/theme/appearance.ts";

test("public, sign-in and sign-up pages show the background vividly", () => {
  for (const path of ["/", "/ecosystem", "/docs", "/login", "/register", "/forgot-password", "/reset-password", "/verify-email", "/legal/privacy-notice", "/no-such-page"]) {
    assert.equal(intensityForPath(path), "vivid", path);
  }
});

test("signed-in workspaces with forms and tables get the calm background", () => {
  for (const path of ["/wallet", "/wallet/credentials/abc", "/credentials/abc", "/consent/presentation", "/issuer/issue", "/verifier/history", "/guardian/requests", "/admin/audit", "/account/security", "/organizations"]) {
    assert.equal(intensityForPath(path), "calm", path);
  }
});

test("a prefix match needs a whole path segment", () => {
  assert.equal(intensityForPath("/walletx"), "vivid");
  assert.equal(intensityForPath("/administrator"), "vivid");
});

test("light mode keeps the chosen background instead of forcing a plain page", () => {
  assert.equal(effectiveBackdrop({ mode: "light", backdrop: "video" }), "video");
  assert.equal(effectiveBackdrop({ mode: "light", backdrop: "aurora" }), "aurora");
  assert.equal(effectiveBackdrop({ mode: "dark", backdrop: "plain" }), "plain");
});
