import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { fetchIncidentDetail } from "../src/api/intelligence.ts";

// WP-33: the incident drill-down calls the fraud service's read-only detail route and needs its events list.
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
  const backend = readFileSync(new URL("../../../services/fraud-service/app/api/routes/intelligence.py", import.meta.url), "utf8");
  check(backend.includes('@router.get("/incidents/{incident_id}")'), "the detail route exists and is GET");
  check(backend.includes('@router.get("/events")'), "the event list route exists and is GET");

  const calls: string[] = [];
  globalThis.fetch = (async (input: unknown) => {
    calls.push(String(input));
    return new Response(JSON.stringify({ incident_id: "inc_1", events: [{ event_id: "e1", event_type: "auth.login.failure" }], events_expired: 0 }), {
      status: 200, headers: { "Content-Type": "application/json" } });
  }) as typeof fetch;
  const detail = await fetchIncidentDetail("inc/../x");
  check(detail.events.length === 1, "the detail parses");
  check(calls[0].endsWith("/api/v1/fraud/intel/incidents/inc%2F..%2Fx"), "the id is encoded, so it cannot change the path");

  globalThis.fetch = (async () => new Response(JSON.stringify({ incident_id: "inc_1" }), {
    status: 200, headers: { "Content-Type": "application/json" } })) as typeof fetch;
  await assert.rejects(fetchIncidentDetail("inc_1"), "a detail without events is refused, not shown as empty");
  checks += 1;

  const page = readFileSync(new URL("../src/pages/admin/SecurityIntelligencePage.tsx", import.meta.url), "utf8");
  check(page.includes("Show source events") && page.includes("aria-expanded"), "the incident card offers the drill-down");
  check(page.includes('"SYNTHETIC_TEST"') && page.includes("Synthetic test"), "synthetic events are labelled");
  console.log(`intelligence drill-down contract: ${checks} checks passed`);
} finally {
  globalThis.fetch = originalFetch;
  globalThis.localStorage = originalLocalStorage;
}
