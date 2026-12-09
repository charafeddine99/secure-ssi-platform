// WP-33, ISOLATED audit-20261121 stack only. Usage: node wp33_ssrf_live.mjs <results.json>
// A holder asks the server to resolve openid4vp links whose request_uri points at internal or unsafe targets.
import { writeFileSync } from "node:fs";
const L = "./";
const { login, fixturePass } = await import(L + "wp31_lib.mjs");
const h = await login("http://localhost:29300", "holder@example.test", fixturePass("HOLDER"));
const link = (u) => `openid4vp://?client_id=${encodeURIComponent("decentralized_identifier:did:web:evil.test")}&request_uri=${encodeURIComponent(u)}`;
const cases = [
  ["loopback IPv4", "https://127.0.0.1/r"], ["loopback name", "https://localhost/r"], ["cloud metadata", "https://169.254.169.254/latest/meta-data/"],
  ["private 10/8", "https://10.0.0.5/r"], ["private 192.168", "https://192.168.1.1/r"], ["IPv6 loopback", "https://[::1]/r"],
  ["internal service name", "https://mongodb:27017/r"], ["plain http", "http://example.com/r"], ["credentials in URL", "https://user:pw@example.com/r"],
  ["internal service name, default port", "https://identity-service/r"], ["internal gateway name", "https://api-gateway/r"], ["decimal IP", "https://2130706433/r"], ["unresolvable host", "https://no-such-host.invalid/r"],
];
const out = [];
for (const [name, uri] of cases) {
  const t = Date.now();
  const r = await h("POST", "/api/v1/oid4vp/wallet/resolve-request", { link: link(uri) });
  const detail = typeof r.data === "object" ? (r.data.detail ?? r.data.error?.message ?? "") : String(r.data);
  const pass = r.status >= 400 && r.status < 500;
  out.push({ name, uri, status: r.status, ms: Date.now() - t, detail: String(detail).slice(0, 120), pass });
  console.log(pass ? "PASS" : "FAIL", name, r.status, String(detail).slice(0, 100));
}
writeFileSync(process.argv[2], JSON.stringify({ date: new Date().toISOString(), stack: "audit-20261121", results: out }, null, 1));
console.log(`${out.filter(x => x.pass).length}/${out.length} refused`);
