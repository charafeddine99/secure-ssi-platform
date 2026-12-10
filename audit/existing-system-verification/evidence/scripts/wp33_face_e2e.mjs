// WP-33 face check for recovery, end to end on the ISOLATED audit-20261121 stack (biometric profile).
// Synthetic accounts only. No real face is available here, so a MATCH ticket is minted with the isolated
// stack's own result secret to prove the recovery side; the real-face path is an owner device test.
import { execFileSync } from "node:child_process";
import { createHash, createHmac, randomBytes } from "node:crypto";
import { readFileSync, writeFileSync } from "node:fs";
import {
  PROJECT, acceptInvitation, check, client, decide, deviceKey, enroll, fact, login, results, sleep, stepUp as libStepUp, walletOf,
} from "./wp31_lib.mjs";

const BASE = "http://localhost:29300";
let stepUp = libStepUp;
const DIR = new URL(".", import.meta.url).pathname.replace(/^\/([A-Z]:)/, "$1");
const env = Object.fromEntries(readFileSync(process.env.WP33_ENV, "utf8").split(/\r?\n/).filter((l) => /^[A-Z_]+=/.test(l)).map((l) => [l.slice(0, l.indexOf("=")), l.slice(l.indexOf("=") + 1)]));
const run = randomBytes(3).toString("hex");
const users = Object.fromEntries(["owner", "g1", "g2", "other"].map((n) => [`${n}.face${run}@wp33.test`, { name: `${n} ${run}`, role: "holder", password: randomBytes(18).toString("base64url") }]));
writeFileSync(process.env.WP33_USERS_OUT, JSON.stringify(users));
execFileSync("docker", ["exec", "-i", "-w", "/app", `${PROJECT}-identity-service-1`, "python", "-"], {
  input: readFileSync(`${DIR}seed_users.py`, "utf8").replace("json.load(sys.stdin)", `json.loads(${JSON.stringify(JSON.stringify(users))})`), encoding: "utf8",
});
const [ownerName, g1Name, g2Name, otherName] = Object.keys(users);
const owner = await login(BASE, ownerName, users[ownerName].password);
const g1 = await login(BASE, g1Name, users[g1Name].password);
const g2 = await login(BASE, g2Name, users[g2Name].password);
const other = await login(BASE, otherName, users[otherName].password);
for (const c of [owner, g1, g2, other]) await enroll(c);
const me = (await owner("GET", "/api/v1/identity/auth/me")).data;
const ownerId = me.id ?? me.userId ?? me.sub;

// Frames: real JPEGs from the service's own OpenCV build, without a face (gradients that differ per frame).
const frames = JSON.parse(execFileSync("docker", ["run", "--rm", "--network", "none", "secure-ssi-biometric:dev", "python", "-c",
  "import cv2,numpy as np,base64,json\nout=[]\nfor i in range(4):\n  g=np.tile(np.linspace(40+i*20,200,640,dtype=np.uint8),(480,1))\n  img=cv2.merge([g,np.roll(g,i*30,axis=1),g])\n  out.append(base64.b64encode(cv2.imencode('.jpg',img,[cv2.IMWRITE_JPEG_QUALITY,80])[1]).decode())\nprint(json.dumps(out))"], { encoding: "utf8" }));
fact("setup", "4 synthetic no-face JPEG frames", frames.length === 4 && frames.every((f) => f.length < 164000), frames.map((f) => f.length).join(","));

const B = "/api/v1/biometric";
const anon = client(BASE, "anon");
check("biometric", "status needs a session", await anon("GET", `${B}/status`), (r) => r.status === 401);
check("biometric", "status: not enrolled, pinned model id", await owner("GET", `${B}/status`), (r) => r.status === 200 && r.data.enrolled === false && r.data.modelId === "yunet-2023mar+sface-2021dec");
const consent = check("biometric", "consent text TR+EN with its digest", await owner("GET", `${B}/consent`), (r) => r.status === 200 && r.data.text.tr && r.data.text.en);
const digest = createHash("sha256").update(consent.data.version + consent.data.text.tr + consent.data.text.en, "utf8").digest("hex");
fact("biometric", "consent digest = SHA-256(version+tr+en), same formula as the web app", digest === consent.data.sha256);
check("biometric", "unknown endpoint is not forwarded", await owner("GET", `${B}/health`), (r) => r.status === 404);
check("biometric", "recovery challenge needs a recovery request id", await owner("POST", `${B}/challenges`, { purpose: "RECOVERY" }), (r) => r.status >= 400 && r.status < 500);
const challenge = async () => (await owner("POST", `${B}/challenges`, { purpose: "ENROLL" })).data;
const c1 = await challenge();
fact("biometric", "challenge: CENTRE then 3 distinct movements", c1.steps?.length === 4 && c1.steps[0] === "CENTRE" && new Set(c1.steps).size === 4, c1.steps?.join(","));
const body = (c, f = frames, extra = {}) => ({ challengeId: c.challengeId, frames: f, consentVersion: consent.data.version, consentSha256: consent.data.sha256, ...extra });
check("biometric", "enrolment without a fresh second factor is refused", await owner("POST", `${B}/enrollment`, body(c1)), (r) => r.status === 403);
check("biometric", "a step-up for another action is refused", await owner("POST", `${B}/enrollment`, body(c1), await stepUp(owner, "recovery.policy.update", ownerId)), (r) => r.status === 403);
check("biometric", "changed consent digest is refused", await owner("POST", `${B}/enrollment`, body(c1, frames, { consentSha256: "0".repeat(64) }), await stepUp(owner, "biometric.enroll", ownerId)), (r) => r.status === 409 && r.data.code === "CONSENT_REQUIRED");
const c2 = await challenge();
const enrollStepUp = await stepUp(owner, "biometric.enroll", ownerId);
const t0 = Date.now();
check("biometric", "frames without a face: LIVENESS_FAILED NO_FACE at step 1, no template", await owner("POST", `${B}/enrollment`, body(c2), enrollStepUp), (r) => r.status === 200 && r.data.outcome === "LIVENESS_FAILED" && r.data.failure === "NO_FACE" && r.data.step === 0 && r.data.ticket === null);
fact("biometric", "round trip incl. step-up check and 4-frame analysis (ms)", true, String(Date.now() - t0));
check("biometric", "a used challenge cannot be replayed", await owner("POST", `${B}/enrollment`, body(c2), await stepUp(owner, "biometric.enroll", ownerId)), (r) => r.status === 409 && r.data.code === "CHALLENGE_INVALID");
check("biometric", "another user cannot use my challenge", await other("POST", `${B}/enrollment`, body(await challenge()), await stepUp(other, "biometric.enroll", (await other("GET", "/api/v1/identity/auth/me")).data.id)), (r) => r.status === 409 && r.data.code === "CHALLENGE_INVALID");
check("biometric", "wrong frame count is a liveness failure", await owner("POST", `${B}/enrollment`, body(await challenge(), frames.slice(0, 3)), await stepUp(owner, "biometric.enroll", ownerId)), (r) => r.data.outcome === "LIVENESS_FAILED" && r.data.failure === "WRONG_FRAME_COUNT");
check("biometric", "a non-image frame is unreadable", await owner("POST", `${B}/enrollment`, body(await challenge(), [Buffer.alloc(300, 7).toString("base64"), ...frames.slice(1)]), await stepUp(owner, "biometric.enroll", ownerId)), (r) => r.data.outcome === "LIVENESS_FAILED" && r.data.failure === "UNREADABLE_IMAGE" && r.data.step === 0);
check("biometric", "an oversized frame is rejected before analysis", await owner("POST", `${B}/enrollment`, body(await challenge(), ["A".repeat(170_000), ...frames.slice(1)])), (r) => r.status === 422);
check("biometric", "still not enrolled after failures", await owner("GET", `${B}/status`), (r) => r.data.enrolled === false);
check("biometric", "withdrawal without a template is harmless", await owner("DELETE", `${B}/enrollment`), (r) => r.status === 204);
const stored = execFileSync("docker", ["exec", `${PROJECT}-mongodb-1`, "sh", "-c", 'mongosh --quiet -u "$MONGO_INITDB_ROOT_USERNAME" -p "$MONGO_INITDB_ROOT_PASSWORD" --authenticationDatabase admin --eval "const d=db.getSiblingDB(\'secure_biometric\');print(JSON.stringify({enrollments:d.face_enrollments.countDocuments(),attempts:d.face_attempts.countDocuments(),attemptKeys:Object.keys(d.face_attempts.findOne()||{}),challengeTtl:d.face_challenges.getIndexes().some(i=>i.expireAfterSeconds!==undefined)}))"'], { encoding: "utf8" }).trim();
const db = JSON.parse(stored);
fact("biometric", "no template stored after failed attempts; attempts keep no image", db.enrollments === 0 && !db.attemptKeys.some((k) => /frame|image|embedding|template/i.test(k)), stored);

// ---------------------------------------------------------------- recovery with faceCheckRequired
// Sessions are short-lived and each step-up waits for a fresh TOTP step: sign in again, keeping the factor.
const relogin = async (c) => {
  const fresh = await login(BASE, c.username, c.password);
  const keep = (x) => { x.totpSecret = c.totpSecret; x.lastCounter = c.lastCounter; return x; };
  c.setCookie(keep(fresh).cookie());
};
for (const c of [owner, g1, g2, other]) await relogin(c);
// A rejected TOTP step answers 401 and the gateway then drops that session cookie: sign in again and retry once.
const retried = async (c, fn) => { try { return await fn(); } catch { await relogin(c); return fn(); } };
stepUp = async (c, action, resource) => {
  try { return await libStepUp(c, action, resource); } catch { await relogin(c); return libStepUp(c, action, resource); }
};
const wallet = await walletOf(owner);
const POLICY = { walletId: wallet.walletId, minimumApprovals: 2, maximumGuardians: 3, approvalWindowSeconds: 600, timeLockSeconds: 10, recoveryExpirationSeconds: 1800, maximumAttempts: 3, cooldownSeconds: 0, allowCancellation: true, faceCheckRequired: true };
check("recovery", "policy with faceCheckRequired is saved", await owner("PUT", "/api/v1/recovery/policy", POLICY, await stepUp(owner, "recovery.policy.update", wallet.walletId)), (r) => r.status === 200 && r.data.faceCheckRequired === true);
const keys = [deviceKey(), deviceKey()];
const ids = [];
for (const [i, g] of [g1, g2].entries()) {
  const gid = (await g("GET", "/api/v1/identity/auth/me")).data.id;
  await owner("POST", "/api/v1/recovery/guardians", { walletId: wallet.walletId, guardianUserId: gid, displayName: `G${i}` }, await stepUp(owner, "recovery.guardian.manage", wallet.walletId));
  const inv = (await g("GET", "/api/v1/recovery/guardians/invitations")).data.items[0];
  ids.push(check("recovery", `guardian ${i + 1} accepts`, await retried(g, () => acceptInvitation(BASE, g, inv, keys[i])), (r) => r.status === 200 && r.data.status === "ACTIVE").data.guardianId);
}
const opened = check("recovery", "request opens with face check PENDING and the extra wait", await owner("POST", "/api/v1/recovery/requests", { walletId: wallet.walletId, reason: "DEVICE_LOSS" }, await stepUp(owner, "recovery.request.create", wallet.walletId)),
  (r) => r.status === 201 && r.data.faceCheckStatus === "PENDING" && r.data.faceCheckExtraWaitSeconds === Number(env.RECOVERY_FACE_UNVERIFIED_EXTRA_SECONDS));
const request = opened.data;
check("biometric", "verification challenge without an enrolled face: NOT_ENROLLED", await owner("POST", `${B}/challenges`, { purpose: "RECOVERY", recoveryRequestId: request.requestId }), (r) => r.status === 409 && r.data.code === "NOT_ENROLLED");
for (const [i, g] of [g1, g2].entries()) {
  const view = (await g("GET", `/api/v1/recovery/requests/${request.requestId}`)).data;
  check("recovery", `guardian ${i + 1} approves`, await retried(g, () => decide(g, ids[i], keys[i], view)), (r) => r.status === 200);
}
const afterQuorum = (await owner("GET", `/api/v1/recovery/requests/${request.requestId}`)).data;
const lockSeconds = (Date.parse(afterQuorum.executableAfter) - Date.now()) / 1000;
fact("recovery", "without a face check the key waits time-lock + extra wait", lockSeconds > 3500 && lockSeconds <= 3611, `${afterQuorum.state}, ${Math.round(lockSeconds)} s left`);

// Tickets: HS256 like biometric-service tickets.py, signed here with the isolated stack's own secret.
const b64 = (o) => Buffer.from(JSON.stringify(o)).toString("base64url");
const mint = (claims, secret = env.BIOMETRIC_RESULT_SECRET) => {
  const now = Math.floor(Date.now() / 1000);
  const payload = { iss: "secure-ssi-biometric", aud: "secure-ssi-recovery", sub: ownerId, rid: request.requestId, purpose: "recovery-face-check", result: "MATCH", score: "high", jti: randomBytes(18).toString("base64url"), iat: now, nbf: now, exp: now + 600, ...claims };
  const head = b64({ alg: "HS256", typ: "JWT" }) + "." + b64(payload);
  return head + "." + createHmac("sha256", secret).update(head).digest("base64url");
};
const submit = (c, ticket) => c("POST", `/api/v1/recovery/requests/${request.requestId}/face-check`, { ticket });
check("ticket", "a ticket signed with another secret is refused", await submit(owner, mint({}, "x".repeat(48))), (r) => r.status === 403);
check("ticket", "a ticket for another user is refused", await submit(owner, mint({ sub: "someone-else" })), (r) => r.status === 403);
check("ticket", "a ticket for another request is refused", await submit(owner, mint({ rid: "rr-other-request" })), (r) => r.status === 403);
check("ticket", "a NO_MATCH ticket is refused", await submit(owner, mint({ result: "NO_MATCH" })), (r) => r.status === 403);
check("ticket", "an expired ticket is refused", await submit(owner, mint({ iat: Math.floor(Date.now() / 1000) - 1200, nbf: Math.floor(Date.now() / 1000) - 1200, exp: Math.floor(Date.now() / 1000) - 600 })), (r) => r.status === 403);
check("ticket", "a ticket valid for over 15 minutes is refused", await submit(owner, mint({ exp: Math.floor(Date.now() / 1000) + 3600 })), (r) => r.status === 403);
check("ticket", "alg=none is refused", await submit(owner, b64({ alg: "none" }) + "." + b64({ sub: ownerId }) + "."), (r) => r.status === 403 || r.status === 422);
check("ticket", "another user cannot submit to my request", await submit(other, mint({})), (r) => r.status === 404 || r.status === 403);
const still = (await owner("GET", `/api/v1/recovery/requests/${request.requestId}`)).data;
fact("ticket", "rejected tickets changed nothing", still.faceCheckStatus === "PENDING" && still.executableAfter === afterQuorum.executableAfter);
const good = mint({});
const passed = check("ticket", "a valid MATCH ticket marks the face check PASSED", await submit(owner, good), (r) => r.status === 200 && r.data.faceCheckStatus === "PASSED");
const left = (Date.parse(passed.data.executableAfter) - Date.now()) / 1000;
fact("ticket", "the extra wait is removed, the guardian time-lock stays", left <= 11, `${Math.round(left)} s left`);
check("ticket", "the same ticket cannot be used twice", await submit(owner, good), (r) => r.status === 409 || r.status === 403);
const audit = execFileSync("docker", ["exec", `${PROJECT}-mongodb-1`, "sh", "-c", `mongosh --quiet -u "$MONGO_INITDB_ROOT_USERNAME" -p "$MONGO_INITDB_ROOT_PASSWORD" --authenticationDatabase admin --eval "const d=db.getSiblingDB('secure_recovery');print(JSON.stringify(d.getCollectionNames().flatMap(n=>/audit/.test(n)?d[n].find({aggregateId:'${request.requestId}',eventType:/FACE/}).toArray().map(e=>e.eventType):[])))"`], { encoding: "utf8" }).trim();
fact("ticket", "face check decisions are audited", audit.includes("RECOVERY_FACE_CHECK_PASSED") && audit.includes("RECOVERY_FACE_CHECK_REJECTED"), audit.slice(0, 200));
check("recovery", "owner can still cancel; nothing was approved by the face check", await owner("POST", `/api/v1/recovery/requests/${request.requestId}/cancel`, {}), (r) => r.status === 200);

writeFileSync(process.env.WP33_RESULTS, JSON.stringify({ run, results }, null, 1));
const failed = results.filter((r) => !r.pass);
console.log(`${results.length - failed.length}/${results.length} passed`);
for (const f of failed) console.log("FAIL", f.area, f.name, f.status ?? "", f.note ?? "");
await sleep(0);
