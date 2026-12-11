import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import type { Capability, Membership, Organization } from "../src/api/organizations.ts";
import { apiRequest } from "../src/lib/http.ts";
import {
  clearOrganizationSelection,
  grantsFor,
  selectedOrganization,
  selectOrganization,
  withOrganization,
  workspaceForCall,
} from "../src/lib/organizationWorkspace.ts";
import { ORGANIZATION_NAVIGATION } from "../src/routes/navigation.ts";

// Contract for organization workspaces in the web app (identity organization authorization, 2026-11-29).
const store = new Map<string, string>();
const originalFetch = globalThis.fetch;
const originalLocalStorage = globalThis.localStorage;
globalThis.localStorage = {
  getItem: (key: string) => (key === "ssi.organizationWorkspace" ? store.get(key) ?? null : "1"),
  setItem: (key: string, value: string) => { store.set(key, value); },
  removeItem: (key: string) => { store.delete(key); },
  clear: () => store.clear(),
  key: () => null,
  length: 0,
} as Storage;
let checks = 0;
const check = (condition: boolean, message: string): void => {
  assert.equal(condition, true, message);
  checks += 1;
};

const UNI = "org_uniAAAAAAAAAA";
const CORP = "org_corpBBBBBBBBB";
const org = (id: string, status: Organization["status"] = "VERIFIED"): Organization => ({
  organizationId: id, legalName: id === UNI ? "Example University" : "Example Corp", organizationType: "UNIVERSITY",
  jurisdiction: "TR", registrationReference: null, officialDomain: null, website: null, status,
  requestedCapabilities: [], createdAt: "2026-11-29T00:00:00Z",
});
const member = (roles: Membership["roles"], status: Membership["status"] = "ACTIVE"): Membership => ({
  membershipId: "mem_x", userId: "u", roles, status, acceptedAt: null,
});
const cap = (id: string, type: Capability["type"], status: Capability["status"] = "ACTIVE"): Capability => ({
  capabilityId: `cap_${type}`, organizationId: id, type, status, credentialTypes: ["UniversityDegree"], purpose: "p",
  issuerDid: type === "ISSUER" ? "did:web:uni.example" : null, clientId: type === "VERIFIER" ? "verify.uni.example" : null,
  redirectUris: null,
});

try {
  // ---------------------------------------------------------------- grants mirror the server's rules
  const both = [cap(UNI, "ISSUER"), cap(UNI, "VERIFIER")];
  const manager = grantsFor(org(UNI), member(["ISSUER_MANAGER"]), both);
  check(manager?.issue === true && manager.revoke === true && manager.verify === false, "issuer manager issues and revokes");
  check(manager?.issuerDid === "did:web:uni.example", "the organization's issuer DID is shown");
  const operator = grantsFor(org(UNI), member(["ISSUER_OPERATOR"]), both);
  check(operator?.issue === true && operator.revoke === false, "issuer operator issues but does not revoke");
  check(grantsFor(org(UNI), member(["VERIFIER_OPERATOR"]), both)?.verify === true, "verifier operator verifies");
  check(grantsFor(org(UNI), member(["ORG_ADMIN"]), both) === null, "an organization admin gets no issuer or verifier screens");
  check(grantsFor(org(UNI), member(["ORG_AUDITOR"]), both) === null, "an auditor gets none");
  check(grantsFor(org(UNI), member(["ISSUER_MANAGER"]), [cap(UNI, "ISSUER", "PENDING")]) === null, "a pending capability grants nothing");
  check(grantsFor(org(UNI), member(["ISSUER_MANAGER"]), [cap(CORP, "ISSUER")]) === null, "another organization's capability grants nothing");
  for (const status of ["DRAFT", "SUBMITTED", "PENDING_VERIFICATION", "PENDING_MANUAL_REVIEW", "REJECTED", "SUSPENDED", "EXPIRED", "REVOKED"] as const) {
    check(grantsFor(org(UNI, status), member(["ISSUER_MANAGER"]), both) === null, `a ${status} organization grants nothing`);
  }
  check(grantsFor(org(UNI), member(["ISSUER_MANAGER"], "PENDING"), both) === null, "a pending membership grants nothing");

  // ---------------------------------------------------------------- which calls carry the choice
  const issuerCalls: [string, string][] = [
    ["POST", "/api/v1/identity/credentials/sign"], ["GET", "/api/v1/identity/credentials/issued"],
    ["POST", "/api/v1/identity/credentials/urn%3Auuid%3Ax/revoke"], ["GET", "/api/v1/identity/credentials/x/history"],
    ["POST", "/api/v1/oid4vci/offers"], ["GET", "/api/v1/oid4vci/offers?as_issuer=true"], ["GET", "/api/v1/oid4vci/offers/o1"],
    ["GET", "/api/v1/identity/reissuance-requests/issuer"], ["POST", "/api/v1/identity/reissuance-requests/r1/approve"],
  ];
  for (const [method, path] of issuerCalls) check(workspaceForCall(method, path) === "issuer", `${method} ${path} is an issuer call`);
  const verifierCalls: [string, string][] = [
    ["POST", "/api/v1/oid4vp/requests"], ["GET", "/api/v1/oid4vp/requests"], ["GET", "/api/v1/oid4vp/requests/s1"],
    ["POST", "/api/v1/identity/presentation-challenges"], ["POST", "/api/v1/identity/presentations/verify"],
  ];
  for (const [method, path] of verifierCalls) check(workspaceForCall(method, path) === "verifier", `${method} ${path} is a verifier call`);
  const personalCalls: [string, string][] = [
    ["POST", "/api/v1/oid4vp/requests/s1/wallet-consent"], ["POST", "/api/v1/oid4vp/wallet-presentation"],
    ["GET", "/api/v1/identity/credentials/x/status"], ["POST", "/api/v1/oid4vci/credential"],
    ["GET", "/api/v1/identity/wallets"], ["GET", "/api/v1/identity/reissuance-requests/mine"],
  ];
  for (const [method, path] of personalCalls) check(workspaceForCall(method, path) === null, `${method} ${path} stays personal`);

  // ---------------------------------------------------------------- the choice, per kind
  clearOrganizationSelection();
  check(withOrganization("POST", "/api/v1/oid4vci/offers") === "/api/v1/oid4vci/offers", "nothing chosen: path unchanged");
  selectOrganization("issuer", UNI);
  selectOrganization("verifier", CORP);
  check(withOrganization("POST", "/api/v1/oid4vci/offers") === `/api/v1/oid4vci/offers?organizationId=${UNI}`, "issuer call carries the issuer choice");
  check(withOrganization("GET", "/api/v1/oid4vci/offers?as_issuer=true") === `/api/v1/oid4vci/offers?as_issuer=true&organizationId=${UNI}`, "an existing query is extended");
  check(withOrganization("POST", "/api/v1/oid4vp/requests") === `/api/v1/oid4vp/requests?organizationId=${CORP}`, "verifier call carries the verifier choice");
  check(withOrganization("POST", "/api/v1/oid4vp/wallet-presentation") === "/api/v1/oid4vp/wallet-presentation", "holder calls never carry it");
  check(withOrganization("GET", `/api/v1/oid4vp/requests?organizationId=${UNI}`) === `/api/v1/oid4vp/requests?organizationId=${UNI}`, "an explicit choice is not duplicated");
  check(JSON.parse(store.get("ssi.organizationWorkspace") ?? "{}").issuer === UNI, "the choice is remembered in this browser");
  selectOrganization("issuer", "org_bad id&x=1");
  check(selectedOrganization("issuer") === null, "a malformed organization id is never used");
  clearOrganizationSelection();
  check(selectedOrganization("verifier") === null && !store.has("ssi.organizationWorkspace"), "sign-out clears the choice");

  // ---------------------------------------------------------------- the HTTP client applies it
  const urls: string[] = [];
  globalThis.fetch = (async (input: unknown) => {
    urls.push(String(input));
    return new Response("{}", { status: 201, headers: { "Content-Type": "application/json" } });
  }) as typeof fetch;
  selectOrganization("issuer", UNI);
  await apiRequest("/api/v1/oid4vci/offers", { method: "POST", body: {} });
  await apiRequest("/api/v1/identity/wallets");
  check(urls[0].endsWith(`/api/v1/oid4vci/offers?organizationId=${UNI}`), "apiRequest sends the chosen organization");
  check(urls[1].endsWith("/api/v1/identity/wallets"), "apiRequest leaves personal calls alone");
  clearOrganizationSelection();

  // ---------------------------------------------------------------- screens and navigation
  check(ORGANIZATION_NAVIGATION.issuer.some((i) => i.to === "/issuer/issue" && i.grant === "issue"), "issuer nav: create offer needs issue");
  check(ORGANIZATION_NAVIGATION.issuer.some((i) => i.to === "/issuer/revocations" && i.grant === "revoke"), "issuer nav: revocations need revoke");
  check(ORGANIZATION_NAVIGATION.verifier.every((i) => i.grant === "verify"), "verifier nav needs verify");
  check(!ORGANIZATION_NAVIGATION.issuer.some((i) => i.to === "/organizations"), "organization nav holds only issuer/verifier screens");
  const routes = readFileSync(new URL("../src/routes/AppRoutes.tsx", import.meta.url), "utf8");
  for (const [page, grant] of [["IssuerDashboard", "issue"], ["CredentialTemplatesPage", "issue"], ["IssueCredentialPage", "issue"],
    ["RevocationRegistryPage", "revoke"], ["VerifierDashboard", "verify"], ["CreateRequestPage", "verify"],
    ["VerifyPresentationPage", "verify"], ["VerificationHistoryPage", "verify"]]) {
    check(new RegExp(`guarded\\(<${page} />, "[A-Z]+", "[a-z:-]+", "${grant}"\\)`).test(routes), `${page} opens for organization grant ${grant}`);
  }
  check(!/guarded\(<(Wallet|Admin)[A-Za-z]* \/>[^)]*"(issue|revoke|verify)"\)/.test(routes), "wallet and admin screens are not opened by organizations");
  const guard = readFileSync(new URL("../src/routes/RoleGuard.tsx", import.meta.url), "utf8");
  check(guard.includes("workspace.allows(organizationGrant)"), "the guard asks the organization workspace");
  const auth = readFileSync(new URL("../src/context/AuthProvider.tsx", import.meta.url), "utf8");
  check(auth.includes("clearOrganizationSelection()"), "logout clears the organization choice");
  const app = readFileSync(new URL("../src/App.tsx", import.meta.url), "utf8");
  check(app.indexOf("<AuthProvider>") < app.indexOf("<OrganizationWorkspaceProvider>"), "the workspace loads inside the session");
} finally {
  globalThis.fetch = originalFetch;
  globalThis.localStorage = originalLocalStorage;
}
console.log(`organization workspace contract: ${checks} checks`);
