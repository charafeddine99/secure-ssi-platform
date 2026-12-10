// WP-33, ISOLATED audit-20261121 stack only. Usage: node wp33_same_second_live.mjs <results.json>
// A synthetic account changes its password (ending all its sessions) and signs in again at once: the new
// session must work and the old one must not (root cause of the earlier 401, fixed in 8fee3ad).
import { execFileSync } from "node:child_process";
import { randomBytes } from "node:crypto";
import { readFileSync, writeFileSync } from "node:fs";
const L = "./";
const { PROJECT, enroll, login, stepUp } = await import(L + "wp31_lib.mjs");
const DIR = new URL(".", import.meta.url).pathname.replace(/^\/([A-Z]:)/, "$1");
const B = "http://localhost:29300";
const out = [];
for (let round = 0; round < 3; round += 1) {
  const name = `samesec${randomBytes(3).toString("hex")}@wp33.test`;
  const pw = randomBytes(18).toString("base64url"), pw2 = randomBytes(18).toString("base64url");
  execFileSync("docker", ["exec", "-i", "-w", "/app", `${PROJECT}-identity-service-1`, "python", "-"], {
    input: readFileSync(`${DIR}seed_users.py`, "utf8").replace("json.load(sys.stdin)", `json.loads(${JSON.stringify(JSON.stringify({ [name]: { name: "same second", role: "holder", password: pw } }))})`), encoding: "utf8", env: { ...process.env, MSYS_NO_PATHCONV: "1" } });
  const c = await login(B, name, pw); await enroll(c);
  const old = c.cookie();
  const headers = await stepUp(c, "account.password.change", (await c("GET", "/api/v1/identity/auth/me")).data.id);
  const changed = await c("POST", "/api/v1/identity/auth/password", { currentPassword: pw, newPassword: pw2 }, headers);
  const t0 = Date.now();
  const fresh = await login(B, name, pw2);                     // immediately: same second as the revocation
  const loginMs = Date.now() - t0;
  const meNew = await fresh("GET", "/api/v1/identity/auth/me");
  c.setCookie(old); const meOld = await c("GET", "/api/v1/identity/auth/me");
  const row = { round, passwordChange: changed.status, loginMs, newSession: meNew.status, oldSession: meOld.status, pass: changed.status === 204 && meNew.status === 200 && meOld.status === 401 };
  out.push(row); console.log(JSON.stringify(row));
}
writeFileSync(process.argv[2], JSON.stringify({ date: new Date().toISOString(), stack: "audit-20261121", results: out }, null, 1));
