// SEC-04 live check: parallel wrong second-factor codes are counted atomically and the gateway
// keeps second-factor paths in the strict tier. Isolated audit stack, synthetic accounts only.
// Prints no tokens, passwords or TOTP secrets.
import { execFileSync } from "node:child_process";
import { randomBytes } from "node:crypto";
import { readFileSync } from "node:fs";
import { PROJECT, check, enroll, fact, isolatedMongo, login, nextCode, results, sleep, totpAt } from "./wp31_lib.mjs";

const BASE = "http://localhost:29300";
const DIR = new URL(".", import.meta.url).pathname.replace(/^\/([A-Z]:)/, "$1");
const MAX = 5; // StepUpSettings.max_failed_attempts default
const BURST = 20;
const password = `Wp38-${randomBytes(12).toString("hex")}`;
const users = [1, 2].map((n) => `holder.sec04.${n}.${randomBytes(3).toString("hex")}@wp31.test`);
const seed = Object.fromEntries(users.map((u, i) => [u, { name: `SEC04 Holder ${i + 1}`, role: "holder", password }]));
execFileSync("docker", ["exec", "-i", "-w", "/app", `${PROJECT}-identity-service-1`, "python", "-"], {
  input: readFileSync(`${DIR}seed_users.py`, "utf8").replace("json.load(sys.stdin)", `json.loads(${JSON.stringify(JSON.stringify(seed))})`), encoding: "utf8",
});
const freshWindow = () => sleep(61_000); // the gateway limiter is a 60 s sliding window per address
const ACTION = "recovery.decide";
const RESOURCE = `sec04-probe-${randomBytes(3).toString("hex")}`;
const factor = (uid) => JSON.parse(isolatedMongo(
  `const f=db.getSiblingDB("secure_identity").mfa_factors.findOne({userId:${JSON.stringify(uid)}}); print(JSON.stringify({failed:f?.failedAttempts ?? null, locked:f?.lockedUntil ? f.lockedUntil.getTime() : null}))`));
const stepUpAudits = (uid) => Number(isolatedMongo(
  `print(db.getSiblingDB("secure_identity").audit_events.find({$or:[{subjectId:${JSON.stringify(uid)}},{actorId:${JSON.stringify(uid)}}]}).toArray().filter(e=>JSON.stringify(e).includes("STEP_UP_FAILED")).length)`));
const wrongCode = (secret) => {
  const now = Math.floor(Date.now() / 30_000);
  const near = new Set([-2, -1, 0, 1, 2].map((d) => totpAt(secret, now + d)));
  for (let n = 0; ; n += 1) { const code = String(n).padStart(6, "0"); if (!near.has(code)) return code; }
};
// Raw request (no 429 retry), so a burst stays parallel and every refusal is recorded.
const raw = (c, path, body, headers = {}) => fetch(BASE + path, {
  method: "POST",
  headers: { origin: BASE, "x-ssi-client": "web", "sec-fetch-site": "same-origin", accept: "application/json", "content-type": "application/json", cookie: c.cookie(), ...headers },
  body: JSON.stringify(body),
}).then(async (r) => ({ status: r.status, text: await r.text(), limit: r.headers.get("x-ratelimit-limit") }));
// The service answers a wrong code and a locked factor with the same 403 (no enumeration), so the
// API shows only accepted / refused; how many codes were evaluated is measured by sec04_real_mongo_probe.py.
const kind = (r) => r.status === 200 ? "accepted" : r.status === 429 ? "rate-limited" : r.status === 403 ? "refused" : `other-${r.status}`;
const tally = (rs) => rs.map(kind).reduce((a, k) => ({ ...a, [k]: (a[k] ?? 0) + 1 }), {});

try {
  // ---- window 1: sign in and enrol an authenticator
  const u1 = await login(BASE, users[0], password);
  const uid = (await u1("GET", "/api/v1/identity/auth/me")).data.id;
  await enroll(u1);
  fact("setup", "a synthetic holder enrolled an authenticator", Boolean(uid && u1.totpSecret));
  await freshWindow();

  // ---- window 2: 20 wrong codes at once, then the right code
  const auditsBefore = stepUpAudits(uid);
  const bad = wrongCode(u1.totpSecret);
  const burst = await Promise.all(Array.from({ length: BURST }, () => raw(u1, "/api/v1/identity/auth/step-up", { action: ACTION, resource: RESOURCE, code: bad })));
  const t = tally(burst);
  const note = JSON.stringify(t);
  fact("scenario-1", `no wrong code is accepted in a burst of ${BURST}`, !t.accepted, note);
  fact("scenario-1", "every request of the burst is refused with 403", t.refused === BURST, note);
  fact("scenario-1", "the burst was not cut by the gateway limiter (it measured the service)", !t["rate-limited"], note);
  const afterBurst = factor(uid);
  fact("scenario-3", "the factor is locked after the burst, with the count reset by the lock", afterBurst.locked > Date.now() && afterBurst.failed === 0, JSON.stringify(afterBurst));
  const rightWhileLocked = await raw(u1, "/api/v1/identity/auth/step-up", { action: ACTION, resource: RESOURCE, code: await nextCode(u1) });
  fact("scenario-4", "the right code is refused while the factor is locked", kind(rightWhileLocked) === "refused", kind(rightWhileLocked));
  fact("audit", "every refused attempt left a STEP_UP_FAILED audit event", stepUpAudits(uid) - auditsBefore === BURST + 1, `${stepUpAudits(uid) - auditsBefore} new`);
  const lock = factor(uid);
  fact("scenario-5", "the lock lasts about the configured 300 s", lock.locked - Date.now() > 200_000 && lock.locked - Date.now() <= 300_000, `${Math.round((lock.locked - Date.now()) / 1000)} s left`);
  // Let the lock run out without waiting five minutes: move lockedUntil of this synthetic factor into the past.
  isolatedMongo(`print(db.getSiblingDB("secure_identity").mfa_factors.updateOne({userId:${JSON.stringify(uid)}},{$set:{lockedUntil:new Date(Date.now()-1000)}}).modifiedCount)`);
  await freshWindow();

  // ---- window 3: unlock, mixed right/wrong burst, step-up use, gateway tiers
  const unlocked = await raw(u1, "/api/v1/identity/auth/step-up", { action: ACTION, resource: RESOURCE, code: await nextCode(u1) });
  fact("scenario-5", "after the lock ends the right code is accepted", unlocked.status === 200, kind(unlocked));
  fact("scenario-5", "a successful code resets the count", factor(uid).failed === 0, JSON.stringify(factor(uid)));
  const right = await nextCode(u1);
  const mixed = await Promise.all([
    raw(u1, "/api/v1/identity/auth/step-up", { action: ACTION, resource: RESOURCE, code: right }),
    ...Array.from({ length: MAX - 1 }, () => raw(u1, "/api/v1/identity/auth/step-up", { action: ACTION, resource: RESOURCE, code: wrongCode(u1.totpSecret) })),
  ]);
  const m = tally(mixed);
  const afterMixed = factor(uid);
  fact("scenario-3", "in a mixed burst exactly the right code is accepted", m.accepted === 1 && m.refused === MAX - 1, JSON.stringify(m));
  fact("scenario-3", "the count stays consistent (0..4, not locked)", afterMixed.failed >= 0 && afterMixed.failed <= MAX - 1 && !(afterMixed.locked > Date.now()), JSON.stringify(afterMixed));
  const token = JSON.parse(mixed[0].text).stepUpToken;
  const verified = await raw(u1, "/api/v1/identity/auth/step-up/verify", { action: ACTION, resource: RESOURCE }, { "x-step-up-token": token });
  fact("scenario-6", "a step-up token from the right code is still accepted for its action", verified.status === 204, String(verified.status));
  const reused = await raw(u1, "/api/v1/identity/auth/step-up/verify", { action: ACTION, resource: RESOURCE }, { "x-step-up-token": token });
  fact("scenario-6", "the same step-up token is single use", reused.status === 403 || reused.status === 401, String(reused.status));

  for (const path of ["/api/v1/identity/auth/step-up", "/api/v1/identity/auth/step-up/verify", "/api/v1/identity/auth/mfa/totp", "/api/v1/identity/auth/mfa/totp/confirm"]) {
    const r = await raw(u1, path, {});
    fact("scenario-7", `${path} is in the strict tier`, r.limit === "30", `limit ${r.limit}, status ${r.status}`);
  }
  const me = await u1("GET", "/api/v1/identity/auth/me");
  check("scenario-8", "ordinary authenticated reads stay in the standard tier", me, (r) => r.status === 200 && r.headers.get("x-ratelimit-limit") === "180");
  const u2 = await login(BASE, users[1], password);
  check("scenario-8", "a normal password sign-in still works", await u2("GET", "/api/v1/identity/auth/me"), (r) => r.status === 200);

  let firstLimited = null;
  for (let i = 1; i <= 40 && firstLimited === null; i += 1) {
    const r = await raw(u1, "/api/v1/identity/auth/step-up/verify", {});
    if (r.status === 429) firstLimited = i;
  }
  fact("scenario-7", "step-up requests are refused with 429 once the strict budget of 30 is spent", firstLimited !== null && firstLimited <= 30, `first 429 after ${firstLimited} more requests in this window`);
} catch (error) {
  fact("run", "SEC-04 live run stopped", false, String(error).slice(0, 300));
} finally {
  await freshWindow(); // leave the gateway limiter clean for the next stage
  console.log(`done: ${results.filter((x) => x.pass).length} pass, ${results.filter((x) => !x.pass).length} fail`);
}
