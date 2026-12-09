// WP-33, ISOLATED audit-20261121 stack only. Usage: node wp33_request_uri_post_live.mjs <results.json>
// OpenID4VP request_uri_method=post through the gateway: a wallet POSTs its nonce and metadata to the
// public request_uri; the signed request must echo the nonce, and bad input must be refused.
import { writeFileSync } from "node:fs";
import { randomBytes } from "node:crypto";
const { login, fixturePass } = await import("./wp31_lib.mjs");
const B = "http://localhost:29300";
const verifier = await login(B, "verifier@example.test", fixturePass("VERIFIER"));
const holder = await login(B, "holder@example.test", fixturePass("HOLDER"));
const created = await verifier("POST", "/api/v1/identity/oid4vp/requests", {
  purpose: "WP-33 request_uri_method=post", requestedCredentialTypes: ["UniversityAffiliationCredential"], requestedFields: ["affiliation"] });
const { sessionId, deepLinkUri } = created.data;
const uri = new URL(new URLSearchParams(deepLinkUri.split("?")[1]).get("request_uri"));
const target = `${B}/api/v1/identity/oid4vp/request-objects/${sessionId}`;
const post = (body, type = "application/x-www-form-urlencoded") => fetch(target, { method: "POST", headers: { "content-type": type }, body });
const nonce = randomBytes(24).toString("base64url");
const results = [];
const ok = await post(new URLSearchParams({ wallet_nonce: nonce, wallet_metadata: JSON.stringify({ request_object_signing_alg_values_supported: ["EdDSA"] }) }));
const text = await ok.text();
const claims = ok.status === 200 ? JSON.parse(Buffer.from(text.split(".")[1], "base64url")) : {};
results.push({ case: "post with wallet_nonce (no session cookie)", status: ok.status, echoesNonce: claims.wallet_nonce === nonce, cacheControl: ok.headers.get("cache-control"), pass: ok.status === 200 && claims.wallet_nonce === nonce });
for (const [name, body, type] of [
  ["short wallet_nonce", "wallet_nonce=abc"],
  ["wallet_metadata not json", "wallet_metadata=nope"],
  ["RS256-only wallet", new URLSearchParams({ wallet_metadata: JSON.stringify({ request_object_signing_alg_values_supported: ["RS256"] }) }).toString()],
  ["json body", JSON.stringify({ wallet_nonce: nonce }), "application/json"],
]) { const r = await post(body, type); results.push({ case: name, status: r.status, pass: r.status === 400 }); }
const resolved = await holder("POST", "/api/v1/identity/oid4vp/wallet/resolve-request", { link: `${deepLinkUri}&request_uri_method=post` });
results.push({ case: "holder resolves a post link", status: resolved.status, pass: resolved.status === 200 && resolved.data?.sessionId === sessionId });
for (const r of results) console.log(JSON.stringify(r));
console.log(`${results.filter((r) => r.pass).length}/${results.length} pass (request_uri host ${uri.host})`);
writeFileSync(process.argv[2], JSON.stringify({ date: new Date().toISOString(), stack: "audit-20261121", results }, null, 1));
