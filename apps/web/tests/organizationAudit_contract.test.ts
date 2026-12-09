import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { listOrganizationAudit, ORGANIZATION_AUDIT_EVENT_TYPES, organizationAuditQuery } from "../src/api/organizations.ts";

// Contract for the organization audit trail (identity-service P-03, 2026-12-08).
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

try {
  const backend = readFileSync(new URL("../../../services/identity-service/app/api/v1/organizations.py", import.meta.url), "utf8");
  const listed = /ORGANIZATION_EVENT_TYPES = \(([^)]*)\)/.exec(backend)?.[1] ?? "";
  const backendTypes = [...listed.matchAll(/"([A-Z_]+)"/g)].map((m) => m[1]);
  check(JSON.stringify(backendTypes) === JSON.stringify([...ORGANIZATION_AUDIT_EVENT_TYPES]), "the event types match the identity service");
  check(backend.includes('@router.get("/organizations/{organization_id}/audit"'), "the route exists and is GET");

  const query = new URLSearchParams(organizationAuditQuery({ eventType: "MEMBERSHIP_JOINED", fromDay: "2026-12-01", toDay: "2026-12-07", page: 2, pageSize: 20 }));
  check(query.get("eventType") === "MEMBERSHIP_JOINED", "the event filter is sent");
  check(query.get("from") === "2026-12-01T00:00:00Z", "the start day begins at midnight UTC");
  check(query.get("to") === "2026-12-08T00:00:00Z", "the end day is included (exclusive bound the next day)");
  check(query.get("page") === "2" && query.get("pageSize") === "20", "paging is sent");
  const bare = new URLSearchParams(organizationAuditQuery({ fromDay: "not-a-day", toDay: "" }));
  check(!bare.has("from") && !bare.has("to") && !bare.has("eventType"), "malformed or empty filters are left out");

  const calls: string[] = [];
  globalThis.fetch = (async (input: unknown) => {
    calls.push(String(input));
    return new Response(JSON.stringify({ items: [], page: 1, pageSize: 25, hasMore: false, eventTypes: backendTypes }), {
      status: 200, headers: { "Content-Type": "application/json" } });
  }) as typeof fetch;
  const page = await listOrganizationAudit("org_abc12345");
  check(page.items.length === 0 && page.hasMore === false, "the page parses");
  check(calls[0].includes("/api/v1/identity/organizations/org_abc12345/audit?"), "the call goes through the gateway to the organization's own trail");

  const workspace = readFileSync(new URL("../src/pages/OrganizationsPage.tsx", import.meta.url), "utf8");
  check(workspace.includes('membership.roles.includes("ORG_AUDITOR")') && workspace.includes("<OrganizationAuditPanel"), "admins and auditors see the panel");
  const panel = readFileSync(new URL("../src/components/ssi/OrganizationAuditPanel.tsx", import.meta.url), "utf8");
  for (const type of ["VC_SIGNED", "VC_VERIFIED", "PRESENTATION_REJECTED"]) {
    check(panel.includes(`${type}:`), `the panel labels ${type}`);
  }
  check(panel.includes('case "ORGANIZATION"'), "the organization's own service has its own actor label");
  check(!/userId|username|email/i.test(panel.replace(/address/g, "")), "the panel shows no account ids or addresses");
  console.log(`organization audit contract: ${checks} checks passed`);
} finally {
  globalThis.fetch = originalFetch;
  globalThis.localStorage = originalLocalStorage;
}
