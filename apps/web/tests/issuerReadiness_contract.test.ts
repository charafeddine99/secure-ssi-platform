import assert from "node:assert/strict";
import { readFileSync } from "node:fs";

// Contract for issuer readiness (identity-service TASK 17, 2026-12-08): legal approval and technical set-up
// are shown apart, and the issuer capability form sends the organization's did:web.
let checks = 0;
const check = (condition: boolean, message: string): void => {
  assert.equal(condition, true, message);
  checks += 1;
};

const service = readFileSync(new URL("../../../services/identity-service/app/application/services/organization_service.py", import.meta.url), "utf8");
const serverChecks = [...service.matchAll(/\{"check": "([A-Z_]+)"/g)].map((m) => m[1]);
const list = readFileSync(new URL("../src/components/ssi/IssuerReadinessList.tsx", import.meta.url), "utf8");
check(serverChecks.length === 5, "the server lists five readiness checks");
for (const name of serverChecks) check(list.includes(`${name}:`), `the page labels ${name}`);
check(/"kind": "LEGAL"/.test(service) && /"kind": "TECHNICAL"/.test(service), "legal and technical checks are kept apart");

const api = readFileSync(new URL("../src/api/organizations.ts", import.meta.url), "utf8");
check(api.includes("readiness?: IssuerReadiness | null"), "the capability type carries readiness");
const workspace = readFileSync(new URL("../src/pages/OrganizationsPage.tsx", import.meta.url), "utf8");
const form = readFileSync(new URL("../src/components/ssi/CapabilityRequestForm.tsx", import.meta.url), "utf8");
check(workspace.includes("<CapabilityRequestForm"), "the workspace uses the capability request form");
check(form.includes("issuerDid: issuerDid.trim()"), "an issuer request sends the did:web");
check(form.includes("authorizations: credentialTypes.map("), "an issuer request sends one authorization per type (STEP 4)");
check(form.includes("dataProtection: {"), "a verifier request sends its data protection statement (STEP 4)");
check(workspace.includes("<IssuerReadinessList"), "the organization workspace shows readiness");
const review = readFileSync(new URL("../src/pages/admin/TrustReviewPage.tsx", import.meta.url), "utf8");
check(review.includes("<IssuerReadinessList"), "the trust review shows readiness");
check(!/private|secret|jwk/i.test(list), "the readiness list never mentions key material");
console.log(`issuer readiness contract: ${checks} checks passed`);

// TASK 18: verifier claim minimization reaches the form and the review.
const policy = readFileSync(new URL("../../../services/identity-service/app/application/services/verifier_policy.py", import.meta.url), "utf8");
assert.ok(policy.includes("def request_outside_approval"), "the server checks requests against the approval");
assert.ok(form.includes("requestedClaims: list(claims)"), "a verifier request sends its claims");
assert.ok(review.includes("cap.requestedClaims"), "the trust review shows the claims");
console.log("verifier claim minimization contract: 3 checks passed");

// TASK 20: governance view of the trust registry.
const routes = readFileSync(new URL("../../../services/identity-service/app/api/v1/organizations.py", import.meta.url), "utf8");
assert.ok(routes.includes('@router.get("/trust-registry/organizations"'), "the governance view route exists");
assert.ok(api.includes("/trust-registry/organizations"), "the web calls it through the gateway");
const card = readFileSync(new URL("../src/components/ssi/GovernanceRegistryCard.tsx", import.meta.url), "utf8");
assert.ok(!/entityEvidence\b|representativeEvidence\b|reviewerId/.test(card), "no evidence notes or reviewer ids on the page");
console.log("governance registry contract: 3 checks passed");

// TASK 25: the verifier can cancel its own QR request.
const oid4vp = readFileSync(new URL("../../../services/identity-service/app/api/v1/oid4vp.py", import.meta.url), "utf8");
assert.ok(oid4vp.includes('"/requests/{session_id}/cancel"'), "the cancel route exists");
const createPage = readFileSync(new URL("../src/pages/verifier/CreateRequestPage.tsx", import.meta.url), "utf8");
assert.ok(createPage.includes("cancelOid4vpSession(session.sessionId)"), "the request page offers cancel");
console.log("qr cancel contract: 2 checks passed");
