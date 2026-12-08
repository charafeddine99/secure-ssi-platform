import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { inviteAdministrator } from "../src/api/registration.ts";
import { IDENTITY_PERMISSIONS, parseSessionUser } from "../src/api/session.ts";
import { roleLabel } from "../src/context/AuthContext.ts";
import { NAVIGATION, roleHomePath } from "../src/routes/navigation.ts";

// Contract for the P-02 platform roles (identity-service, 2026-12-08). The web only arranges pages; every
// call is still authorised by the backend.
const originalFetch = globalThis.fetch;
const originalLocalStorage = globalThis.localStorage;
globalThis.localStorage = {
  getItem: () => "1", setItem: () => undefined, removeItem: () => undefined, clear: () => undefined,
  key: () => null, length: 0,
} as Storage;
let checks = 0;
const check = (condition: boolean, message: string): void => {
  assert.equal(condition, true, message);
  checks += 1;
};
const permissionsOf = (role: string): string[] => {
  const source = readFileSync(new URL("../../../services/identity-service/app/domain/permissions.py", import.meta.url), "utf8");
  const values = Object.fromEntries([...source.matchAll(/^\s{4}([A-Z_]+) = "([a-z:-]+)"/gm)].map((m) => [m[1], m[2]]));
  const block = new RegExp(`Role\\.${role}: frozenset\\(\\s*\\{([^}]*)\\}`).exec(source);
  assert.ok(block, `matrix block for ${role}`);
  return [...block[1].matchAll(/Permission\.([A-Z_]+)/g)].map((m) => values[m[1]]);
};
const user = (role: string) => parseSessionUser({
  id: "u1", username: "staff@platform.example", displayName: "Staff", roles: [role.toLowerCase()], permissions: permissionsOf(role),
});

try {
  check(IDENTITY_PERMISSIONS.includes("platform-audit:read"), "the web knows the audit read permission");
  for (const role of ["ADMIN", "TRUST_REVIEWER", "PLATFORM_AUDITOR"]) {
    check(permissionsOf(role).every((p) => (IDENTITY_PERMISSIONS as readonly string[]).includes(p)), `every ${role} permission is known to the web`);
  }

  const reviewer = user("TRUST_REVIEWER");
  const auditor = user("PLATFORM_AUDITOR");
  const admin = user("ADMIN");
  check(reviewer?.role === "ADMIN" && auditor?.role === "ADMIN", "the new roles sign in to the platform workspace");
  check(roleLabel(reviewer!.role, reviewer!.roles) === "Trust reviewer" && roleLabel(auditor!.role, auditor!.roles) === "Platform auditor", "they are labelled by their duty");
  check(roleLabel(admin!.role, admin!.roles) === "Administrator", "administrators keep their label");

  const visible = (who: NonNullable<typeof admin>) =>
    NAVIGATION.ADMIN.filter((item) => !item.permission || who.permissions.includes(item.permission)).map((item) => item.to);
  check(JSON.stringify(visible(reviewer!)) === JSON.stringify(["/admin/trust-review", "/account/security"]), "a reviewer sees only trust review");
  check(JSON.stringify(visible(auditor!)) === JSON.stringify(["/admin/audit", "/account/security"]), "an auditor sees only the audit log");
  check(visible(admin!).length === NAVIGATION.ADMIN.length, "an administrator still sees every platform page");
  check(roleHomePath(reviewer!.role, reviewer!.permissions) === "/admin/trust-review", "a reviewer lands on trust review");
  check(roleHomePath(auditor!.role, auditor!.permissions) === "/admin/audit", "an auditor lands on the audit log");
  check(!NAVIGATION.ADMIN.some((item) => item.to === "/organizations"), "platform staff get no organization workspace link");
  check(roleHomePath(admin!.role, admin!.permissions) === "/admin", "an administrator lands on platform health");

  const routes = readFileSync(new URL("../src/routes/AppRoutes.tsx", import.meta.url), "utf8");
  check(routes.includes('guarded(<AuditExplorerPage />, "ADMIN", "platform-audit:read")'), "the audit page is guarded by the read permission");
  check(routes.includes('guarded(<TrustReviewPage />, "ADMIN", "trust-review:decide")'), "trust review is guarded by its permission");

  const calls: Array<{ url: string; body: unknown }> = [];
  globalThis.fetch = (async (input: unknown, init: RequestInit = {}) => {
    calls.push({ url: String(input), body: JSON.parse(String(init.body)) });
    return new Response(JSON.stringify({ invitationCode: "c".repeat(43), expiresAt: "2026-12-09T00:00:00Z" }), {
      status: 201, headers: { "Content-Type": "application/json" } });
  }) as typeof fetch;
  await inviteAdministrator("new@platform.example", "step-up", "platform_auditor");
  await inviteAdministrator("old@platform.example", "step-up");
  check((calls[0].body as { role: string }).role === "platform_auditor", "the invitation names the platform role");
  check((calls[1].body as { role: string }).role === "admin", "the default invitation stays an administrator");
  // TASK 16: the evidence rule matches the identity service, and the review page shows the manual sources.
  const domain = readFileSync(new URL("../../../services/identity-service/app/domain/organization.py", import.meta.url), "utf8");
  const { MINIMUM_EVIDENCE_LENGTH } = await import("../src/api/organizations.ts");
  check(domain.includes(`MINIMUM_EVIDENCE_LENGTH = ${MINIMUM_EVIDENCE_LENGTH}`), "the evidence length rule matches the identity service");
  const review = readFileSync(new URL("../src/pages/admin/TrustReviewPage.tsx", import.meta.url), "utf8");
  check(review.includes("entityEvidenceSources") && review.includes("not queried automatically"), "the review page lists the sources as manual checks");
  console.log(`platform roles contract: ${checks} checks passed`);
} finally {
  globalThis.fetch = originalFetch;
  globalThis.localStorage = originalLocalStorage;
}
