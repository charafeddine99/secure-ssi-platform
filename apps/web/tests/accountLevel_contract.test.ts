import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";

// The web shows the server's internal levels and its note; it never calls them NIST or eIDAS levels.
const read = (path: string) => readFileSync(new URL(path, import.meta.url), "utf8");

test("the level route and fields match the identity service", () => {
  const routes = read("../../../services/identity-service/app/api/v1/account_lifecycle.py");
  assert.match(routes, /@router\.get\("\/auth\/account-level"/);
  for (const field of ["email_status", "passkey", "authenticator_app", "identity_checked", "note"]) {
    assert.match(routes, new RegExp(`\\n    ${field}: `), field);
  }
  assert.match(read("../../../services/identity-service/app/domain/account_levels.py"), /not NIST IAL\/AAL or eIDAS levels/);
});

test("the card shows the server note and claims no standard level", () => {
  const card = read("../src/components/ssi/AccountLevelCard.tsx");
  assert.match(card, /subtitle=\{level\.note\}/);
  assert.doesNotMatch(card, /\b(IAL|AAL|LoA)\s*[0-9]/);
});
