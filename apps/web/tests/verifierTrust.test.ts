import { test } from "node:test";
import assert from "node:assert/strict";
import {
  arrivalFromHandoff,
  arrivalFromQuery,
  arrivalToQuery,
  hostMatchesDomain,
  parseVerifierTrust,
  referrerHost,
  sameDeviceLink,
  trustWarnings,
  type VerifierTrust,
} from "../src/utils/verifierTrust.ts";

const OWN = "https://wallet.example.test";
const REGISTERED: VerifierTrust = { status: "REGISTERED", name: "Uni", officialDomain: "uni.example", organizationId: "org_x" };
const ids = (trust: VerifierTrust, arrival: Parameters<typeof trustWarnings>[1]) => trustWarnings(trust, arrival).map((w) => `${w.id}:${w.strong}`);

test("missing or malformed trust data counts as UNKNOWN, never as registered", () => {
  assert.equal(parseVerifierTrust(undefined).status, "UNKNOWN");
  assert.equal(parseVerifierTrust({ status: "TRUSTED" }).status, "UNKNOWN");
  assert.equal(parseVerifierTrust([]).status, "UNKNOWN");
  assert.deepEqual(parseVerifierTrust({ status: "REGISTERED", name: " Uni ", officialDomain: "Uni.Example.", organizationId: "org_x" }),
    { status: "REGISTERED", name: "Uni", officialDomain: "uni.example", organizationId: "org_x" });
  assert.equal(parseVerifierTrust({ status: "REGISTERED", officialDomain: "javascript:alert(1)" }).officialDomain, null);
});

test("a subdomain matches the registered domain, a look-alike does not", () => {
  assert.ok(hostMatchesDomain("uni.example", "uni.example"));
  assert.ok(hostMatchesDomain("shop.uni.example", "uni.example"));
  assert.ok(!hostMatchesDomain("evil-uni.example", "uni.example"));
  assert.ok(!hostMatchesDomain("uni.example.evil.test", "uni.example"));
});

test("the referrer is used only when it is another site", () => {
  assert.equal(referrerHost("https://shop.uni.example/checkout?x=1", OWN), "shop.uni.example");
  assert.equal(referrerHost(`${OWN}/wallet`, OWN), null);
  assert.equal(referrerHost("", OWN), null);
  assert.equal(referrerHost("not a url", OWN), null);
});

test("only an explicit same-device link counts as a link; anything else is a QR code", () => {
  assert.deepEqual(arrivalFromHandoff("link", "https://uni.example/", OWN), { via: "link", fromHost: "uni.example" });
  assert.deepEqual(arrivalFromHandoff(null, "https://uni.example/", OWN), { via: "qr" });
  assert.deepEqual(arrivalFromHandoff("anything", "", OWN), { via: "qr" });
});

test("the arrival survives the redirect to the consent page", () => {
  for (const arrival of [{ via: "link", fromHost: "uni.example" }, { via: "link", fromHost: null }, { via: "qr" }, { via: "scan" }] as const) {
    assert.deepEqual(arrivalFromQuery(new URLSearchParams(`sessionId=s${arrivalToQuery(arrival)}`)), arrival);
  }
  assert.deepEqual(arrivalFromQuery(new URLSearchParams("sessionId=s")), { via: "unknown" });
  assert.deepEqual(arrivalFromQuery(new URLSearchParams("via=link&from=<script>")), { via: "link", fromHost: null });
});

test("a registered verifier opened from its own site gets no warning", () => {
  assert.deepEqual(ids(REGISTERED, { via: "link", fromHost: "www.uni.example" }), []);
});

test("a link opened from another site is a strong domain-mismatch warning", () => {
  const warnings = trustWarnings(REGISTERED, { via: "link", fromHost: "uni-login.example" });
  assert.deepEqual(warnings.map((w) => `${w.id}:${w.strong}`), ["domain-mismatch:true"]);
  assert.match(warnings[0].text, /uni-login\.example.*Uni \(uni\.example\)/);
});

test("a code from another screen, or a link without a referrer, gets a plain warning", () => {
  assert.deepEqual(ids(REGISTERED, { via: "qr" }), ["cross-device:false"]);
  assert.deepEqual(ids(REGISTERED, { via: "scan" }), ["cross-device:false"]);
  assert.deepEqual(ids(REGISTERED, { via: "unknown" }), ["cross-device:false"]);
  assert.deepEqual(ids(REGISTERED, { via: "link", fromHost: null }), ["no-origin:false"]);
});

test("an unregistered, inactive or unchecked verifier always needs an acknowledgement", () => {
  for (const status of ["NOT_REGISTERED", "NOT_ACTIVE", "UNKNOWN"] as const) {
    const warnings = trustWarnings({ status, name: null, officialDomain: null, organizationId: null }, { via: "link", fromHost: "uni.example" });
    assert.ok(warnings.some((w) => w.strong), status);
  }
});

test("the same-device link marks itself and uses the public address when there is one", () => {
  assert.equal(sameDeviceLink("session_abc", "https://ssi.example/wallet/present?request=session_abc", OWN),
    "https://ssi.example/wallet/present?request=session_abc&via=link");
  assert.equal(sameDeviceLink("session_abc", null, OWN), `${OWN}/wallet/present?request=session_abc&via=link`);
});
