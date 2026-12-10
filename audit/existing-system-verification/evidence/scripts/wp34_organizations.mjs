// Organizations, memberships, invitations, capabilities and tenant isolation, live through the gateway on the
// ISOLATED audit stack only. Synthetic accounts. Prints no secret.
// Usage: node --experimental-strip-types wp34_organizations.mjs <results.json>
import { execFileSync } from "node:child_process";
import { readFileSync, writeFileSync } from "node:fs";
import { PROJECT, enroll, login, stepUp } from "./wp31_lib.mjs";

const BASE = "http://localhost:29300";
const DIR = new URL(".", import.meta.url).pathname.replace(/^\/([A-Z]:)/, "$1");
const OUT = process.argv[2];
const run = Date.now().toString(36);
const email = (n) => `${n}.${run}@wp34.test`;
const accounts = Object.fromEntries(["alice", "bob", "carol", "mallory", "rev"].map((n) => [email(n), {
  name: `${n} (synthetic)`, role: n === "rev" ? "admin" : "holder", password: `Wp34-${n}-${Math.random().toString(36).slice(2)}-${run}`,
}]));
execFileSync("docker", ["exec", "-i", "-w", "/app", `${PROJECT}-identity-service-1`, "python", "-"], {
  input: readFileSync(`${DIR}seed_users.py`, "utf8").replace("json.load(sys.stdin)", `json.loads(${JSON.stringify(JSON.stringify(accounts))})`), encoding: "utf8",
});
const results = [];
const report = (name, pass, note = "") => { results.push({ name, pass: Boolean(pass), note }); console.log(`${pass ? "PASS" : "FAIL"} ${name}${note ? " | " + note : ""}`); };
const as = {};
for (const n of ["alice", "bob", "carol", "mallory", "rev"]) as[n] = await login(BASE, email(n), accounts[email(n)].password);
await enroll(as.rev); // step-up is required on this stack for trust-review decisions
const application = (name) => ({ legalName: name, organizationType: "UNIVERSITY", jurisdiction: "TR", registrationReference: "listed on yok.gov.tr",
  officialContact: "rectorate (official line)", applicantTitle: "Registrar", authorityEvidence: "authorization letter", requestedCapabilities: ["ISSUER"], intendedUse: "diplomas" });
const approve = { decision: "APPROVE", entityVerified: true, entityEvidence: "official list", representativeVerified: true, representativeEvidence: "confirmed by phone", note: "approved" };
const decide = async (org, body) => as.rev("POST", `/api/v1/identity/trust-review/organizations/${org}/decision`, body, await stepUp(as.rev, "trust-review.decide", org));

try {
  const uni = await as.alice("POST", "/api/v1/identity/organizations/applications", application("Example University"));
  report("an application is accepted and waits (SUBMITTED)", uni.status === 201 && uni.data.status === "SUBMITTED");
  const org = uni.data.organizationId;
  report("a holder cannot open the trust-review queue", (await as.alice("GET", "/api/v1/identity/trust-review/organizations")).status === 403);
  report("a decision without step-up is refused", (await as.rev("POST", `/api/v1/identity/trust-review/organizations/${org}/decision`, approve)).status === 403);
  const half = await decide(org, { ...approve, representativeVerified: false });
  report("approval needs both entity and representative checks", half.status === 409);
  const ok = await decide(org, approve);
  report("a platform reviewer approves with step-up", ok.status === 200 && ok.data.status === "ACTIVE");
  const corp = await as.carol("POST", "/api/v1/identity/organizations/applications", { ...application("Example Corp"), organizationType: "COMPANY" });
  await decide(corp.data.organizationId, approve);
  report("another tenant's organization is invisible (404)", (await as.alice("GET", `/api/v1/identity/organizations/${corp.data.organizationId}/members`)).status === 404);
  const inv = await as.alice("POST", `/api/v1/identity/organizations/${org}/invitations`, { email: email("bob"), roles: ["ISSUER_OPERATOR"] });
  report("an invitation code is issued once", inv.status === 201 && typeof inv.data.invitationCode === "string");
  report("another account cannot use the invitation", (await as.mallory("POST", "/api/v1/identity/organization-invitations/accept", { invitationCode: inv.data.invitationCode })).status === 400);
  const joined = await as.bob("POST", "/api/v1/identity/organization-invitations/accept", { invitationCode: inv.data.invitationCode });
  report("the invited address joins with the given role", joined.status === 200 && joined.data.roles.join() === "ISSUER_OPERATOR");
  report("the invitation works once", (await as.bob("POST", "/api/v1/identity/organization-invitations/accept", { invitationCode: inv.data.invitationCode })).status === 400);
  report("an operator cannot invite", (await as.bob("POST", `/api/v1/identity/organizations/${org}/invitations`, { email: email("mallory"), roles: ["ORG_ADMIN"] })).status === 403);
  const cap = await as.alice("POST", `/api/v1/identity/organizations/${org}/capabilities`, { type: "ISSUER", credentialTypes: ["UniversityDegree"], purpose: "diplomas", issuerDid: `did:web:uni-${run}.wp34.test` });
  report("an issuer capability starts PENDING", cap.status === 201 && cap.data.status === "PENDING");
  report("the organization cannot approve its own capability", (await as.alice("POST", `/api/v1/identity/trust-review/capabilities/${cap.data.capabilityId}/decision`, { decision: "APPROVE", note: "self" })).status === 403);
  const capOk = await as.rev("POST", `/api/v1/identity/trust-review/capabilities/${cap.data.capabilityId}/decision`, { decision: "APPROVE", note: "approved" }, await stepUp(as.rev, "trust-review.decide", cap.data.capabilityId));
  report("the platform approves the capability", capOk.status === 200 && capOk.data.status === "ACTIVE");
  const bad = await as.alice("POST", `/api/v1/identity/organizations/${org}/capabilities`, { type: "VERIFIER", credentialTypes: ["UniversityDegree"], purpose: "checks", clientId: "v.example", redirectUris: ["https://v.example/*"] });
  report("a wildcard redirect URI is refused", bad.status === 409);
  const members = await as.alice("GET", `/api/v1/identity/organizations/${org}/members`);
  const bobMember = members.data.find((m) => m.roles.includes("ISSUER_OPERATOR"));
  await as.alice("DELETE", `/api/v1/identity/organizations/${org}/members/${bobMember.membershipId}`);
  report("a removed member loses access at once", (await as.bob("GET", `/api/v1/identity/organizations/${org}`)).status === 404);
  const suspended = await decide(org, { ...approve, decision: "SUSPEND", note: "registry check" });
  report("a suspended organization can be read but not changed", suspended.status === 200
    && (await as.alice("GET", `/api/v1/identity/organizations/${org}`)).status === 200
    && (await as.alice("POST", `/api/v1/identity/organizations/${org}/invitations`, { email: email("mallory"), roles: ["ORG_AUDITOR"] })).status === 409);
  const audit = execFileSync("docker", ["exec", "-i", `${PROJECT}-mongodb-1`, "sh", "-c",
    'mongosh --quiet -u "$MONGO_INITDB_ROOT_USERNAME" -p "$MONGO_INITDB_ROOT_PASSWORD" --authenticationDatabase admin --eval \'print(db.getSiblingDB("secure_identity").audit_events.countDocuments({eventType: {$in: ["ORGANIZATION_APPLIED","ORGANIZATION_DECIDED","MEMBERSHIP_INVITED","MEMBERSHIP_JOINED","MEMBERSHIP_CHANGED","CAPABILITY_REQUESTED","CAPABILITY_DECIDED"]}}))\''], { encoding: "utf8" }).trim();
  report("organization decisions are in the audit chain", Number(audit) >= 8, `${audit} events`);
} catch (error) {
  report("organization run stopped", false, String(error).slice(0, 300));
} finally {
  writeFileSync(OUT, JSON.stringify({ run, results }, null, 1));
  const passed = results.filter((r) => r.pass).length;
  console.log(`\nTOTAL pass=${passed} fail=${results.length - passed}`);
  process.exit(results.length === passed ? 0 : 1);
}
