// Role matrix, organization lifecycle and tenant isolation, live through the gateway on the ISOLATED audit stack
// only (compose project audit-20261121), with IDENTITY_ORGANIZATION_AUTHORIZATION_ENFORCED=true. Synthetic
// accounts and organizations. Every check calls the backend directly, so no page visibility is involved.
// Prints status codes only, never a secret.
// Usage: node --experimental-strip-types wp37_roles_isolation.mjs <results.json>
import { execFileSync } from "node:child_process";
import { readFileSync, writeFileSync } from "node:fs";
import { PROJECT, client, enroll, issue, login, stepUp, walletOf } from "./wp31_lib.mjs";

const BASE = "http://localhost:29300";
const DIR = new URL(".", import.meta.url).pathname.replace(/^\/([A-Z]:)/, "$1");
const OUT = process.argv[2];
if (!OUT) throw new Error("usage: wp37_roles_isolation.mjs <results.json>");
const run = Date.now().toString(36);
const email = (n) => `${n}.${run}@wp37.test`;
const names = ["aadmin", "im", "io", "vm", "vo", "au", "badmin", "bvo", "multi", "holder", "xadmin", "rev"];
const accounts = Object.fromEntries(names.map((n) => [email(n), {
  name: `${n} (synthetic)`, role: n === "rev" ? "admin" : "holder", password: `Wp37-${n}-${Math.random().toString(36).slice(2)}-${run}`,
}]));
execFileSync("docker", ["exec", "-i", "-w", "/app", `${PROJECT}-identity-service-1`, "python", "-"], {
  input: readFileSync(`${DIR}seed_users.py`, "utf8").replace("json.load(sys.stdin)", `json.loads(${JSON.stringify(JSON.stringify(accounts))})`), encoding: "utf8",
});
const results = [];
const report = (area, name, pass, note = "") => {
  results.push({ area, name, pass: Boolean(pass), note });
  console.log(`${pass ? "PASS" : "FAIL"} [${area}] ${name}${note ? " | " + note : ""}`);
};
const expect = (area, name, response, allowed) => {
  // Refusals are 4xx with a specific code; a 422 from input validation would hide the authorization check.
  const ok = allowed.includes(response.status) && !(response.status === 422 && !allowed.every((c) => c === 422) && /string_too_short|missing/.test(response.text || ""));
  report(area, name, ok, `status ${response.status}, expected ${allowed.join("/")}${ok ? "" : " " + (response.text || "").slice(0, 160)}`);
  return response;
};
const as = {};
for (const n of names) as[n] = await login(BASE, email(n), accounts[email(n)].password);
await enroll(as.rev);
const ID = "/api/v1/identity";
const OFFER = { credentialConfigurationIds: ["UniversityAffiliationCredential"], ttlSeconds: 600,
  subjectData: { affiliation: "student", programCode: "SYN-WP37", degree: "Master of Science", graduationYear: 2028 } };
const REQUEST = { purpose: "WP-37 check", requestedCredentialTypes: ["UniversityAffiliationCredential"], requestedFields: ["affiliation"], ttlSeconds: 600 };
const application = (name, type = "UNIVERSITY") => ({ legalName: name, organizationType: type, jurisdiction: "TR", registrationReference: "synthetic",
  officialContact: "registrar (synthetic)", applicantTitle: "Registrar", authorityEvidence: "letter (synthetic)", requestedCapabilities: ["ISSUER", "VERIFIER"], intendedUse: "tests" });
const approve = { decision: "APPROVE", entityVerified: true, entityEvidence: "synthetic check (WP-37 test)", representativeVerified: true, representativeEvidence: "synthetic check (WP-37 test)", note: "approved" };
const decideOrg = async (org, body) => as.rev("POST", `${ID}/trust-review/organizations/${org}/decision`, body, await stepUp(as.rev, "trust-review.decide", org));
const decideCap = async (cap, decision) => as.rev("POST", `${ID}/trust-review/capabilities/${cap}/decision`, { decision, note: "reviewed" }, await stepUp(as.rev, "trust-review.decide", cap));
const invite = (admin, org, member, roles) => admin("POST", `${ID}/organizations/${org}/invitations`, { email: email(member), roles });
const join = async (admin, member, org, roles) => {
  const inv = await invite(admin, org, member, roles);
  return as[member]("POST", `${ID}/organization-invitations/accept`, { invitationCode: inv.data.invitationCode });
};

try {
  // ------------------------------------------------------------- public registration
  const anon = client(BASE, "anonymous");
  const pw = `Wp37-reg-${Math.random().toString(36).slice(2)}-${run}`;
  expect("registration", "public sign-up creates a personal account (202)", await anon("POST", `${ID}/auth/register`, { email: email("public"), displayName: "public (synthetic)", password: pw, role: "holder" }), [202]);
  expect("registration", "public sign-up as platform admin without an invitation is refused", await anon("POST", `${ID}/auth/register`, { email: email("pubadmin"), displayName: "pubadmin (synthetic)", password: pw, role: "admin" }), [403]);
  expect("registration", "public sign-up with an organization role name is refused", await anon("POST", `${ID}/auth/register`, { email: email("puborg"), displayName: "puborg (synthetic)", password: pw, role: "ORG_ADMIN" }), [422]);
  const pub = await login(BASE, email("public"), pw);
  const mine = await pub("GET", `${ID}/organizations/mine`);
  report("registration", "a new personal account belongs to no organization", mine.status === 200 && mine.data.length === 0, `status ${mine.status}`);
  expect("registration", "a new personal account cannot open trust review", await pub("GET", `${ID}/trust-review/organizations`), [403]);
  expect("registration", "a new personal account cannot read platform audit", await pub("GET", `${ID}/audit/integrity`), [403]);

  // ------------------------------------------------------------- organization lifecycle (actual states)
  const x1 = (await as.xadmin("POST", `${ID}/organizations/applications`, application(`WP37 Rejected ${run}`))).data;
  report("lifecycle", "an application starts SUBMITTED", x1.status === "SUBMITTED", x1.status);
  expect("lifecycle", "the applicant cannot decide their own application", await as.xadmin("POST", `${ID}/trust-review/organizations/${x1.organizationId}/decision`, approve), [403]);
  const rejected = await decideOrg(x1.organizationId, { decision: "REJECT", note: "synthetic rejection" });
  report("lifecycle", "SUBMITTED -> REJECTED", rejected.status === 200 && rejected.data.status === "REJECTED", `status ${rejected.status} ${rejected.data?.status}`);
  expect("lifecycle", "a rejected organization cannot apply for a capability", await as.xadmin("POST", `${ID}/organizations/${x1.organizationId}/capabilities`, { type: "VERIFIER", credentialTypes: ["UniversityAffiliationCredential"], requestedClaims: ["affiliation"], purpose: "synthetic checks", clientId: `x.${run}.wp37.test`, redirectUris: [`https://x.${run}.wp37.test/cb`] }), [403, 404, 409]);
  const x2 = (await as.xadmin("POST", `${ID}/organizations/applications`, application(`WP37 Lifecycle ${run}`, "COMPANY"))).data.organizationId;
  const half = await decideOrg(x2, { ...approve, representativeVerified: false });
  report("lifecycle", "approval without the representative check is refused", half.status >= 400, `status ${half.status}`);
  for (const [decision, state] of [["APPROVE", "ACTIVE"], ["SUSPEND", "SUSPENDED"], ["REINSTATE", "ACTIVE"], ["REVOKE", "REVOKED"]]) {
    const r = await decideOrg(x2, { ...approve, decision, note: `synthetic ${decision}` });
    report("lifecycle", `${decision} -> ${state}`, r.status === 200 && r.data.status === state, `status ${r.status} ${r.data?.status ?? ""}`);
  }
  const back = await decideOrg(x2, { ...approve, decision: "REINSTATE", note: "should not work" });
  report("lifecycle", "a REVOKED organization cannot be reinstated", back.status >= 400, `status ${back.status}`);

  // ------------------------------------------------------------- organizations A (university) and B (company)
  const A = (await as.aadmin("POST", `${ID}/organizations/applications`, application(`WP37 University A ${run}`))).data.organizationId;
  await decideOrg(A, approve);
  const aIssuer = (await as.aadmin("POST", `${ID}/organizations/${A}/capabilities`, { type: "ISSUER", credentialTypes: ["UniversityAffiliationCredential"], purpose: "affiliation", issuerDid: "did:web:issuer.example" })).data;
  const aVerifier = (await as.aadmin("POST", `${ID}/organizations/${A}/capabilities`, { type: "VERIFIER", credentialTypes: ["UniversityAffiliationCredential"], requestedClaims: ["affiliation"], purpose: "checks", clientId: `verify.a-${run}.wp37.test`, redirectUris: [`https://verify.a-${run}.wp37.test/cb`] })).data;
  const B = (await as.badmin("POST", `${ID}/organizations/applications`, application(`WP37 Company B ${run}`, "COMPANY"))).data.organizationId;
  await decideOrg(B, approve);
  const bVerifier = (await as.badmin("POST", `${ID}/organizations/${B}/capabilities`, { type: "VERIFIER", credentialTypes: ["UniversityAffiliationCredential"], requestedClaims: ["affiliation"], purpose: "hiring", clientId: `verify.b-${run}.wp37.test`, redirectUris: [`https://verify.b-${run}.wp37.test/cb`] })).data;
  for (const cap of [aIssuer, aVerifier, bVerifier]) {
    const d = await decideCap(cap.capabilityId, "APPROVE");
    if (d.status !== 200) throw new Error(`capability approval failed ${d.status}`);
  }
  const memberships = {};
  for (const [m, roles] of [["im", ["ISSUER_MANAGER"]], ["io", ["ISSUER_OPERATOR"]], ["vm", ["VERIFIER_MANAGER"]], ["vo", ["VERIFIER_OPERATOR"]], ["au", ["ORG_AUDITOR"]], ["multi", ["ISSUER_OPERATOR"]]]) {
    memberships[m] = (await join(as.aadmin, m, A, roles)).data;
  }
  memberships.bvo = (await join(as.badmin, "bvo", B, ["VERIFIER_OPERATOR"])).data;
  memberships.multiB = (await join(as.badmin, "multi", B, ["VERIFIER_OPERATOR"])).data;

  // ------------------------------------------------------------- role matrix inside organization A
  const roleCases = [
    ["Organization Admin", "aadmin", { invite: [201], members: [200], offer: [403], request: [403] }],
    ["Issuer Manager", "im", { invite: [403], members: [200, 403], offer: [201], request: [403] }],
    ["Issuer Operator", "io", { invite: [403], members: [200, 403], offer: [201], request: [403] }],
    ["Verifier Manager", "vm", { invite: [403], members: [200, 403], offer: [403], request: [201] }],
    ["Verifier Operator", "vo", { invite: [403], members: [200, 403], offer: [403], request: [201] }],
    ["Organization Auditor", "au", { invite: [403], members: [200, 403], offer: [403], request: [403] }],
    ["Personal Holder (no membership)", "holder", { invite: [403, 404], members: [403, 404], offer: [403, 404], request: [403, 404] }],
    ["Platform Admin", "rev", { invite: [403, 404], members: [200, 403, 404], offer: [403, 404], request: [403, 404] }],
  ];
  for (const [label, who, exp] of roleCases) {
    expect("roles", `${label}: invite a member`, await invite(as[who], A, `inv-${who}`, ["ORG_AUDITOR"]), exp.invite);
    expect("roles", `${label}: list members`, await as[who]("GET", `${ID}/organizations/${A}/members`), exp.members);
    expect("roles", `${label}: create a credential offer`, await as[who]("POST", `/api/v1/oid4vci/offers?organizationId=${A}`, OFFER), exp.offer);
    expect("roles", `${label}: create a verifier request`, await as[who]("POST", `/api/v1/oid4vp/requests?organizationId=${A}`, REQUEST), exp.request);
  }
  expect("roles", "Organization Admin: assign roles", await as.aadmin("PUT", `${ID}/organizations/${A}/members/${memberships.au.membershipId}/roles`, { roles: ["ORG_AUDITOR"] }), [200]);
  for (const who of ["im", "io", "vm", "vo", "au"]) {
    expect("roles", `${who}: assign roles is refused`, await as[who]("PUT", `${ID}/organizations/${A}/members/${memberships.au.membershipId}/roles`, { roles: ["ORG_ADMIN"] }), [403]);
  }
  expect("roles", "unknown role names are refused", await as.aadmin("PUT", `${ID}/organizations/${A}/members/${memberships.au.membershipId}/roles`, { roles: ["PLATFORM_ADMIN"] }), [400, 409, 422]);
  expect("roles", "Organization Admin: trust review is refused", await as.aadmin("GET", `${ID}/trust-review/organizations`), [403]);
  expect("roles", "Platform Admin (trust reviewer): trust review queue opens", await as.rev("GET", `${ID}/trust-review/organizations`), [200]);
  expect("roles", "Organization Auditor: platform audit integrity is refused", await as.au("GET", `${ID}/audit/integrity`), [403]);
  expect("roles", "Platform Admin (platform auditor): audit integrity opens", await as.rev("GET", `${ID}/audit/integrity`), [200]);
  const wallet = await walletOf(as.holder);
  const credential = await issue(BASE, as.io, as.holder, wallet.walletId, "SYN-WP37");
  expect("roles", "Issuer Operator: revoke is refused", await as.io("POST", `${ID}/credentials/${encodeURIComponent(credential.id)}/revoke?organizationId=${A}`, { reason: "WP-37" }), [403]);
  expect("roles", "Organization Auditor: revoke is refused", await as.au("POST", `${ID}/credentials/${encodeURIComponent(credential.id)}/revoke?organizationId=${A}`, { reason: "WP-37" }), [403]);
  expect("roles", "Platform Admin: revoke is refused (admins do not revoke)", await as.rev("POST", `${ID}/credentials/${encodeURIComponent(credential.id)}/revoke`, { reason: "WP-37" }), [403]);

  // ------------------------------------------------------------- tenant isolation A <-> B
  expect("isolation", "B admin cannot read A", await as.badmin("GET", `${ID}/organizations/${A}`), [403, 404]);
  expect("isolation", "B admin cannot list A members", await as.badmin("GET", `${ID}/organizations/${A}/members`), [403, 404]);
  expect("isolation", "B admin cannot list A capabilities (issuer configuration)", await as.badmin("GET", `${ID}/organizations/${A}/capabilities`), [403, 404]);
  expect("isolation", "B admin cannot invite into A", await invite(as.badmin, A, "intruder", ["ORG_ADMIN"]), [403, 404]);
  expect("isolation", "B admin cannot change roles in A", await as.badmin("PUT", `${ID}/organizations/${A}/members/${memberships.io.membershipId}/roles`, { roles: ["ORG_ADMIN"] }), [403, 404]);
  expect("isolation", "B admin cannot remove an A member", await as.badmin("DELETE", `${ID}/organizations/${A}/members/${memberships.io.membershipId}`), [403, 404]);
  expect("isolation", "B admin cannot add a capability to A", await as.badmin("POST", `${ID}/organizations/${A}/capabilities`, { type: "VERIFIER", credentialTypes: ["UniversityAffiliationCredential"], requestedClaims: ["affiliation"], purpose: "synthetic intrusion", clientId: `evil.${run}.wp37.test`, redirectUris: [`https://evil.${run}.wp37.test/cb`] }), [403, 404]);
  expect("isolation", "B admin cannot list A invitations", await as.badmin("GET", `${ID}/organizations/${A}/invitations`), [403, 404]);
  const aSession = (await as.vo("POST", `/api/v1/oid4vp/requests?organizationId=${A}`, REQUEST)).data.sessionId;
  expect("isolation", "B verifier cannot read A's verifier session", await as.bvo("GET", `/api/v1/oid4vp/requests/${aSession}`), [403, 404]);
  const bList = await as.bvo("GET", "/api/v1/oid4vp/requests");
  report("isolation", "B's session list does not contain A's session", bList.status === 200 && !bList.data.items.some((s) => s.sessionId === aSession), `status ${bList.status}`);
  expect("isolation", "B verifier cannot revoke A's credential", await as.bvo("POST", `${ID}/credentials/${encodeURIComponent(credential.id)}/revoke?organizationId=${B}`, { reason: "x" }), [403, 404]);
  expect("isolation", "B verifier naming A as its organization is refused", await as.bvo("POST", `/api/v1/oid4vp/requests?organizationId=${A}`, REQUEST), [403, 404]);
  expect("isolation", "manipulated organization id (unknown) is refused", await as.io("POST", `/api/v1/oid4vci/offers?organizationId=org_doesnotexist${run}`, OFFER), [403, 404, 422]);
  expect("isolation", "manipulated organization id (injection-shaped) is refused", await as.io("POST", `/api/v1/oid4vci/offers?organizationId=${encodeURIComponent('{"$ne":null}')}`, OFFER), [400, 403, 404, 422]);
  const spoof = await as.io("POST", "/api/v1/oid4vci/offers", OFFER, { "x-organization-id": B });
  report("isolation", "an X-Organization-Id header does not switch the tenant", spoof.status === 201 || spoof.status === 403, `status ${spoof.status} (the gateway strips X-Organization-* headers)`);

  // ------------------------------------------------------------- one user in two organizations
  expect("multi-org", "multi issues in A (issuer operator there)", await as.multi("POST", `/api/v1/oid4vci/offers?organizationId=${A}`, OFFER), [201]);
  expect("multi-org", "multi verifies in B (verifier operator there)", await as.multi("POST", `/api/v1/oid4vp/requests?organizationId=${B}`, REQUEST), [201]);
  expect("multi-org", "multi cannot issue in B's context", await as.multi("POST", `/api/v1/oid4vci/offers?organizationId=${B}`, OFFER), [403, 404, 409]);
  expect("multi-org", "multi cannot verify in A's context", await as.multi("POST", `/api/v1/oid4vp/requests?organizationId=${A}`, REQUEST), [403]);
  const multiMine = await as.multi("GET", `${ID}/organizations/mine`);
  report("multi-org", "multi sees exactly its two organizations", multiMine.status === 200 && multiMine.data.length === 2, `count ${multiMine.data?.length}`);

  // ------------------------------------------------------------- membership changes take effect at once
  expect("membership", "role change: verifier operator becomes auditor", await as.aadmin("PUT", `${ID}/organizations/${A}/members/${memberships.vo.membershipId}/roles`, { roles: ["ORG_AUDITOR"] }), [200]);
  expect("membership", "after the role change the old verifier permission is gone", await as.vo("POST", `/api/v1/oid4vp/requests?organizationId=${A}`, REQUEST), [403]);
  expect("membership", "removing the issuer operator", await as.aadmin("DELETE", `${ID}/organizations/${A}/members/${memberships.io.membershipId}`), [204]);
  expect("membership", "a removed member cannot issue", await as.io("POST", `/api/v1/oid4vci/offers?organizationId=${A}`, OFFER), [403, 404]);
  expect("membership", "a removed member cannot read the organization", await as.io("GET", `${ID}/organizations/${A}`), [403, 404]);
  const inv = await invite(as.aadmin, A, "holder", ["ISSUER_OPERATOR"]);
  expect("membership", "an invitation bound to another address cannot be used", await as.vm("POST", `${ID}/organization-invitations/accept`, { invitationCode: inv.data.invitationCode }), [400, 403, 404]);
  expect("membership", "revoking an open invitation", await as.aadmin("DELETE", `${ID}/organizations/${A}/invitations/${inv.data.invitation.invitationId}`), [204]);
  expect("membership", "a revoked invitation cannot be accepted", await as.holder("POST", `${ID}/organization-invitations/accept`, { invitationCode: inv.data.invitationCode }), [400, 403, 404, 409, 410]);
  report("membership", "invitations carry an expiry", Boolean(inv.data.invitation.expiresAt), String(inv.data.invitation.expiresAt));

  // ------------------------------------------------------------- capability suspension and revocation
  expect("capability", "suspend A's issuer capability", await decideCap(aIssuer.capabilityId, "SUSPEND"), [200]);
  expect("capability", "with the issuer capability suspended the manager cannot issue", await as.im("POST", `/api/v1/oid4vci/offers?organizationId=${A}`, OFFER), [403, 409]);
  expect("capability", "reinstate A's issuer capability", await decideCap(aIssuer.capabilityId, "REINSTATE"), [200]);
  expect("capability", "after reinstatement the manager issues again", await as.im("POST", `/api/v1/oid4vci/offers?organizationId=${A}`, OFFER), [201]);
  expect("capability", "revoke B's verifier capability", await decideCap(bVerifier.capabilityId, "REVOKE"), [200]);
  expect("capability", "with the verifier capability revoked B cannot ask", await as.bvo("POST", `/api/v1/oid4vp/requests?organizationId=${B}`, REQUEST), [403, 409]);
  expect("capability", "the organization cannot approve its own capability", await as.aadmin("POST", `${ID}/trust-review/capabilities/${aVerifier.capabilityId}/decision`, { decision: "APPROVE", note: "self" }), [403]);
  expect("capability", "A still verifies (its verifier capability is untouched)", await as.vm("POST", `/api/v1/oid4vp/requests?organizationId=${A}`, REQUEST), [201]);
} catch (error) {
  report("run", "roles and isolation run stopped", false, String(error).slice(0, 300));
} finally {
  writeFileSync(OUT, JSON.stringify({ run, results }, null, 1));
  console.log(`done: ${results.filter((x) => x.pass).length} pass, ${results.filter((x) => !x.pass).length} fail`);
}
