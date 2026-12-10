// Organization-based issuer and verifier authorization, live through the gateway on the ISOLATED audit stack
// only, with IDENTITY_ORGANIZATION_AUTHORIZATION_ENFORCED=true. Synthetic accounts. Prints no secret.
// The university is approved with the synthetic issuer DID the isolated signer holds (did:web:issuer.example),
// so issuing, presenting and revoking run end to end for the organization.
// Usage: node --experimental-strip-types wp35_org_authorization.mjs <results.json>
import { execFileSync } from "node:child_process";
import { readFileSync, writeFileSync } from "node:fs";
import { PROJECT, enroll, fixturePass, issue, login, present, stepUp, walletOf } from "./wp31_lib.mjs";

const BASE = "http://localhost:29300";
const DIR = new URL(".", import.meta.url).pathname.replace(/^\/([A-Z]:)/, "$1");
const OUT = process.argv[2];
const run = Date.now().toString(36);
const email = (n) => `${n}.${run}@wp35.test`;
const names = ["alice", "bob", "carol", "dave", "eve", "rev"];
const accounts = Object.fromEntries(names.map((n) => [email(n), {
  name: `${n} (synthetic)`, role: n === "rev" ? "admin" : "holder", password: `Wp35-${n}-${Math.random().toString(36).slice(2)}-${run}`,
}]));
execFileSync("docker", ["exec", "-i", "-w", "/app", `${PROJECT}-identity-service-1`, "python", "-"], {
  input: readFileSync(`${DIR}seed_users.py`, "utf8").replace("json.load(sys.stdin)", `json.loads(${JSON.stringify(JSON.stringify(accounts))})`), encoding: "utf8",
});
const results = [];
const report = (name, pass, note = "") => { results.push({ name, pass: Boolean(pass), note }); console.log(`${pass ? "PASS" : "FAIL"} ${name}${note ? " | " + note : ""}`); };
const as = {};
for (const n of names) as[n] = await login(BASE, email(n), accounts[email(n)].password);
await enroll(as.rev);
const ID = "/api/v1/identity";
const OFFER = { credentialConfigurationIds: ["UniversityAffiliationCredential"], ttlSeconds: 600,
  subjectData: { affiliation: "student", programCode: "SYN-WP35-ORG", degree: "Master of Science", graduationYear: 2028 } };
const REQUEST = { purpose: "WP-35 check", requestedCredentialTypes: ["UniversityAffiliationCredential"], requestedFields: ["affiliation"], ttlSeconds: 600 };
const application = (name) => ({ legalName: name, organizationType: "UNIVERSITY", jurisdiction: "TR", registrationReference: "listed on yok.gov.tr",
  officialContact: "rectorate (official line)", applicantTitle: "Registrar", authorityEvidence: "authorization letter", requestedCapabilities: ["ISSUER", "VERIFIER"], intendedUse: "diplomas" });
const approve = { decision: "APPROVE", entityVerified: true, entityEvidence: "official list", representativeVerified: true, representativeEvidence: "confirmed by phone", note: "approved" };
const decideOrg = async (org, body) => as.rev("POST", `${ID}/trust-review/organizations/${org}/decision`, body, await stepUp(as.rev, "trust-review.decide", org));
const decideCap = async (cap, decision) => as.rev("POST", `${ID}/trust-review/capabilities/${cap}/decision`, { decision, note: "reviewed" }, await stepUp(as.rev, "trust-review.decide", cap));
const join = async (admin, member, org, roles) => {
  const inv = await admin("POST", `${ID}/organizations/${org}/invitations`, { email: email(member), roles });
  return as[member]("POST", `${ID}/organization-invitations/accept`, { invitationCode: inv.data.invitationCode });
};

try {
  // An approved university with an issuer capability (the signer's DID) and a verifier capability; a company verifier.
  const uni = (await as.alice("POST", `${ID}/organizations/applications`, application("WP35 University"))).data.organizationId;
  await decideOrg(uni, approve);
  const issuerCap = await as.alice("POST", `${ID}/organizations/${uni}/capabilities`, { type: "ISSUER", credentialTypes: ["UniversityAffiliationCredential"], purpose: "affiliation", issuerDid: "did:web:issuer.example" });
  const verifierCap = await as.alice("POST", `${ID}/organizations/${uni}/capabilities`, { type: "VERIFIER", credentialTypes: ["UniversityAffiliationCredential"], requestedClaims: ["affiliation"], purpose: "checks", clientId: `verify.uni-${run}.wp35.test`, redirectUris: [`https://verify.uni-${run}.wp35.test/cb`] });
  const corp = (await as.carol("POST", `${ID}/organizations/applications`, { ...application("WP35 Corp"), organizationType: "COMPANY" })).data.organizationId;
  await decideOrg(corp, approve);
  const corpCap = await as.carol("POST", `${ID}/organizations/${corp}/capabilities`, { type: "VERIFIER", credentialTypes: ["UniversityAffiliationCredential"], requestedClaims: ["affiliation"], purpose: "hiring", clientId: `verify.corp-${run}.wp35.test`, redirectUris: [`https://verify.corp-${run}.wp35.test/cb`] });
  await join(as.alice, "bob", uni, ["ISSUER_OPERATOR", "VERIFIER_OPERATOR"]);
  await join(as.carol, "dave", corp, ["VERIFIER_MANAGER"]);

  report("before capability approval the operator cannot issue (409)", (await as.bob("POST", "/api/v1/oid4vci/offers", OFFER)).status === 409);
  for (const [cap, label] of [[issuerCap, "issuer"], [verifierCap, "verifier"], [corpCap, "company verifier"]]) {
    const decided = await decideCap(cap.data.capabilityId, "APPROVE");
    if (decided.status !== 200) throw new Error(`${label} capability approval failed ${decided.status} ${decided.text.slice(0, 200)}`);
  }

  // Issuing for the organization, end to end, with a personal holder wallet.
  const first = await as.bob("POST", "/api/v1/oid4vci/offers", OFFER);
  report("after approval the operator creates an offer (201)", first.status === 201, `status ${first.status} ${first.status === 201 ? "" : first.text.slice(0, 200)}`);
  const wallet = await walletOf(as.eve);
  const credential = await issue(BASE, as.bob, as.eve, wallet.walletId, "SYN-WP35-ORG");
  report("an issuer operator of an approved organization issues under its DID", credential?.issuer === "did:web:issuer.example" || credential?.issuer?.id === "did:web:issuer.example");
  const verified = await present(as.bob, as.eve, wallet, credential);
  report("the organization's verifier checks the presentation (ACCEPTED)", verified.final === "ACCEPTED", verified.final);

  // Who may not.
  const legacyIssuer = await login(BASE, "issuer@example.test", fixturePass("ISSUER"));
  const legacyVerifier = await login(BASE, "verifier@example.test", fixturePass("VERIFIER"));
  report("a global issuer account without an organization cannot offer (403)", (await legacyIssuer("POST", "/api/v1/oid4vci/offers", OFFER)).status === 403);
  report("a global verifier account without an organization cannot ask (403)", (await legacyVerifier("POST", "/api/v1/oid4vp/requests", REQUEST)).status === 403);
  report("a personal holder cannot offer or ask (403)", (await as.eve("POST", "/api/v1/oid4vci/offers", OFFER)).status === 403
    && (await as.eve("POST", "/api/v1/oid4vp/requests", REQUEST)).status === 403);
  report("the organization admin does not issue (403)", (await as.alice("POST", "/api/v1/oid4vci/offers", OFFER)).status === 403);
  report("an issuer operator cannot revoke (403)", (await as.bob("POST", `${ID}/credentials/${encodeURIComponent(credential.id)}/revoke`, { reason: "WP-35" })).status === 403);

  // Tenant isolation for verifier requests.
  const session = (await as.bob("POST", "/api/v1/oid4vp/requests", REQUEST)).data.sessionId;
  report("another organization cannot read the request (404)", (await as.dave("GET", `/api/v1/oid4vp/requests/${session}`)).status === 404);
  report("choosing another organization is refused (404)", (await as.bob("GET", `/api/v1/oid4vp/requests?organizationId=${corp}`)).status === 404);
  const daveList = await as.dave("GET", "/api/v1/oid4vp/requests");
  report("the company's list does not include the university's request", daveList.status === 200 && !daveList.data.items.some((s) => s.sessionId === session));

  // Revocation by a manager of the issuing organization.
  const mgr = await join(as.alice, "dave", uni, ["ISSUER_MANAGER"]);
  report("a person can belong to two organizations", mgr.status === 200);
  report("in the company dave still verifies only for the company", (await as.dave("POST", "/api/v1/oid4vp/requests", REQUEST)).status === 201);
  const revoked = await as.dave("POST", `${ID}/credentials/${encodeURIComponent(credential.id)}/revoke?organizationId=${uni}`, { reason: "WP-35 test revocation" });
  report("an issuer manager of the issuing organization revokes", revoked.status === 200 && revoked.data.status === "REVOKED", `status ${revoked.status}`);

  // Suspension stops issuing and verifying at once; reading stays.
  await decideOrg(uni, { ...approve, decision: "SUSPEND", note: "registry check" });
  report("a suspended organization cannot offer (409)", (await as.bob("POST", "/api/v1/oid4vci/offers", OFFER)).status === 409);
  report("a suspended organization cannot ask (409)", (await as.bob("POST", "/api/v1/oid4vp/requests", REQUEST)).status === 409);
  report("its members can still read the organization", (await as.bob("GET", `${ID}/organizations/${uni}`)).status === 200);

  // Personal holder features are untouched.
  report("the holder still sees their wallet", (await as.eve("GET", `${ID}/wallets`)).status === 200);
} catch (error) {
  report("organization authorization run stopped", false, String(error).slice(0, 300));
} finally {
  writeFileSync(OUT, JSON.stringify({ run, results }, null, 1));
  const passed = results.filter((r) => r.pass).length;
  console.log(`\nTOTAL pass=${passed} fail=${results.length - passed}`);
  process.exit(results.length === passed ? 0 : 1);
}
