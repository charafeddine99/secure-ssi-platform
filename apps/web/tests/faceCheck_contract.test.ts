import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import { readFileSync } from "node:fs";
import {
  asChallenge, asResult, availabilityFromError, createChallenge, enrollFace, fetchAvailability, verifyFace, withdrawFace,
} from "../src/api/biometric.ts";
import { mapRecoveryRequest, submitFaceCheckTicket } from "../src/api/recovery.ts";
import {
  assessLight, cameraProblem, consentMatches, failureText, frameSize, toBase64, ERROR_CODE_TEXT,
} from "../src/biometric/faceCheck.ts";
import { toForm, validatePolicyForm } from "../src/pages/holder/recoveryPolicyForm.ts";
import { ApiError } from "../src/lib/http.ts";

// WP-33 face check for recovery: browser contract with biometric-service and recovery-service.
const originalFetch = globalThis.fetch;
globalThis.localStorage = {
  getItem: () => "1", setItem: () => undefined, removeItem: () => undefined, clear: () => undefined, key: () => null, length: 0,
} as Storage;
let checks = 0;
const check = (condition: boolean, message: string): void => { assert.equal(condition, true, message); checks += 1; };
const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
const rejects = async (promise: Promise<unknown>, message: string) => { await assert.rejects(promise, message); checks += 1; };

try {
  // The routes and failure codes the browser relies on exist on the server.
  const api = readFileSync(new URL("../../../services/biometric-service/app/api.py", import.meta.url), "utf8");
  for (const route of ['@router.get("/status")', '@router.get("/consent")', '@router.post("/challenges"', '@router.post("/enrollment")', '@router.delete("/enrollment"', '@router.post("/verifications")']) {
    check(api.includes(route), `biometric-service has ${route}`);
  }
  const liveness = readFileSync(new URL("../../../services/biometric-service/app/liveness.py", import.meta.url), "utf8");
  for (const failure of liveness.matchAll(/^ {4}([A-Z_]+) = "\1"$/gm)) {
    const name = failure[1];
    if (["CENTRE", "TURN_LEFT", "TURN_RIGHT", "LOOK_UP", "LOOK_DOWN"].includes(name)) continue;
    check(!failureText(name, null, []).startsWith("The face check did not pass"), `failure ${name} has its own explanation`);
  }
  const service = readFileSync(new URL("../../../services/biometric-service/app/service.py", import.meta.url), "utf8");
  for (const code of service.matchAll(/"([A-Z_]+)", 4\d\d\)/g)) check(code[1] in ERROR_CODE_TEXT, `error ${code[1]} has a message`);
  const recovery = readFileSync(new URL("../../../services/recovery-service/app/api/routes/recovery.py", import.meta.url), "utf8");
  check(recovery.includes('"/requests/{request_id}/face-check"'), "recovery accepts face check tickets");

  // Availability: "not offered here" is a state, never an error page and never a success.
  globalThis.fetch = (async () => json({ detail: "Face check is not offered on this server.", code: "BIOMETRIC_UNAVAILABLE" }, 503)) as typeof fetch;
  let availability = await fetchAvailability();
  check(!availability.available && availability.reason === "NOT_OFFERED", "gateway without the service: NOT_OFFERED");
  globalThis.fetch = (async () => json({ detail: "x", code: "MODEL_INTEGRITY_FAILED" }, 503)) as typeof fetch;
  availability = await fetchAvailability();
  check(!availability.available && availability.reason === "MODELS_UNAVAILABLE", "model integrity failure is named");
  globalThis.fetch = (async () => json({ detail: "x", code: "BIOMETRIC_DISABLED" }, 503)) as typeof fetch;
  check(!(await fetchAvailability()).available, "disabled is unavailable");
  globalThis.fetch = (async () => { throw new TypeError("Failed to fetch"); }) as typeof fetch;
  availability = await fetchAvailability();
  check(!availability.available && availability.reason === "UNREACHABLE", "network loss is UNREACHABLE");
  check(availabilityFromError(new ApiError("server", "x", 500)) === null, "other errors are not hidden as unavailable");
  globalThis.fetch = (async () => json({ enrolled: true, enrolledAt: "2026-12-09T10:00:00Z", consentVersion: "v1", currentConsentVersion: "v1", modelId: "m" })) as typeof fetch;
  availability = await fetchAvailability();
  check(availability.available && availability.status.enrolled, "status is read");

  // Challenges must start with CENTRE and use known movements.
  check(asChallenge({ challengeId: "abcdefgh12", steps: ["CENTRE", "TURN_LEFT", "LOOK_UP", "TURN_RIGHT"], expiresAt: "x", purpose: "RECOVERY" }).steps.length === 4, "valid challenge");
  assert.throws(() => asChallenge({ challengeId: "abcdefgh12", steps: ["TURN_LEFT", "CENTRE"] }));
  assert.throws(() => asChallenge({ challengeId: "abcdefgh12", steps: ["CENTRE", "SMILE"] }));
  checks += 2;
  const calls: { url: string; init?: RequestInit }[] = [];
  globalThis.fetch = (async (input: unknown, init?: RequestInit) => {
    calls.push({ url: String(input), init });
    return json({ challengeId: "abcdefgh12", steps: ["CENTRE", "LOOK_DOWN", "TURN_LEFT", "LOOK_UP"], expiresAt: "x", purpose: "RECOVERY" }, 201);
  }) as typeof fetch;
  await createChallenge("RECOVERY", "req-12345678");
  check(calls[0].url.endsWith("/api/v1/biometric/challenges") && JSON.parse(String(calls[0].init?.body)).recoveryRequestId === "req-12345678", "recovery challenge names the request");

  // A success without proof is refused; failures carry the server's reason.
  assert.throws(() => asResult({ outcome: "MATCH", ticket: null }, "MATCH"));
  assert.throws(() => asResult({ outcome: "MATCH", ticket: "short" }, "MATCH"));
  assert.throws(() => asResult({ outcome: "ENROLLED" }, "MATCH"), "enrolment answer to a verification is refused");
  assert.throws(() => asResult({ outcome: "APPROVED" }, "MATCH"));
  checks += 4;
  const failed = asResult({ outcome: "LIVENESS_FAILED", failure: "MULTIPLE_FACES", step: 2, ticket: "t".repeat(40) }, "MATCH");
  check(failed.ticket === null && failed.failure === "MULTIPLE_FACES", "a failure never carries a ticket");
  check(failureText("MULTIPLE_FACES", 2, ["CENTRE", "TURN_LEFT", "LOOK_UP"]).includes("step 3: tilt your head up"), "the failing step is named");
  check(failureText("TOO_DARK", null, []).includes("too dark"), "low light explained");

  calls.length = 0;
  globalThis.fetch = (async (input: unknown, init?: RequestInit) => {
    calls.push({ url: String(input), init });
    return json({ outcome: "ENROLLED", failure: null, step: null, ticket: null });
  }) as typeof fetch;
  await enrollFace("abcdefgh12", ["AAAA"], { version: "v1", sha256: "a".repeat(64), text: { tr: "", en: "" } }, "step-up-token");
  const headers = calls[0].init?.headers as Record<string, string>;
  const sent = JSON.parse(String(calls[0].init?.body));
  check(headers["X-Step-Up-Token"] === "step-up-token", "enrolment carries the fresh second factor");
  check(Object.keys(sent).sort().join() === "challengeId,consentSha256,consentVersion,frames", "enrolment sends consent binding and frames only");
  await rejects(verifyFace("abcdefgh12", ["AAAA"]), "an ENROLLED answer to verification is refused");
  globalThis.fetch = (async () => json({ detail: "Too many attempts.", code: "RATE_LIMITED" }, 429)) as typeof fetch;
  await rejects(verifyFace("abcdefgh12", ["AAAA"]), "rate limit is an error, not a result");
  globalThis.fetch = (async (_input: unknown, init?: RequestInit) => { calls.push({ url: "d", init }); return new Response(null, { status: 204 }); }) as typeof fetch;
  await withdrawFace();
  check(calls.at(-1)?.init?.method === "DELETE", "withdrawal deletes");

  // Consent: the text shown must be the text the server binds (SHA-256 of version + tr + en).
  const consent = { version: "kvkk-face-recovery-1", text: { tr: "Türkçe metin ğüşiöç", en: "English text" }, sha256: "" };
  consent.sha256 = createHash("sha256").update(consent.version + consent.text.tr + consent.text.en, "utf8").digest("hex");
  check(await consentMatches(consent), "digest matches the server's formula (UTF-8)");
  check(!(await consentMatches({ ...consent, text: { ...consent.text, en: "Changed" } })), "a changed text is refused");

  // Camera problems are named, never shown as a generic failure.
  check(cameraProblem(null, false) === "INSECURE_CONTEXT", "http origin");
  check(cameraProblem(null, true, false) === "UNSUPPORTED", "no mediaDevices");
  check(cameraProblem({ name: "NotAllowedError" }) === "PERMISSION_DENIED", "permission denied");
  check(cameraProblem({ name: "NotFoundError" }) === "NO_CAMERA", "no camera");
  check(cameraProblem({ name: "NotReadableError" }) === "CAMERA_BUSY", "camera busy");
  check(cameraProblem(new Error("x")) === "CAMERA_FAILED", "other");

  // Light check and frame limits.
  const frame = (value: number) => new Uint8ClampedArray(160 * 120 * 4).fill(value);
  check(assessLight(frame(10), 160, 120) === "TOO_DARK", "dark");
  check(assessLight(frame(250), 160, 120) === "TOO_BRIGHT", "bright");
  check(assessLight(frame(128), 160, 120) === "OK", "normal");
  const size = frameSize(1920, 1080);
  check(size.width === 640 && size.height === 360, "large camera scaled to 640");
  check(frameSize(640, 480).width === 640, "640x480 kept");
  assert.throws(() => frameSize(200, 150));
  assert.throws(() => frameSize(0, 0));
  checks += 2;
  check(toBase64(new Uint8Array([255, 216, 255])) === "/9j/", "base64 of JPEG magic");

  // Recovery: face fields are read; the ticket goes to recovery; the policy form carries the flag.
  const request = mapRecoveryRequest({ requestId: "r1", walletId: "w1", faceCheckStatus: "PENDING", faceCheckExtraWaitSeconds: 259200 });
  check(request.faceCheckStatus === "PENDING" && request.faceCheckExtraWaitSeconds === 259200, "face fields mapped");
  check(mapRecoveryRequest({ requestId: "r1", walletId: "w1", faceCheckStatus: "WEIRD" }).faceCheckStatus === "NOT_REQUIRED", "unknown status is not PASSED");
  calls.length = 0;
  globalThis.fetch = (async (input: unknown, init?: RequestInit) => {
    calls.push({ url: String(input), init });
    return json({ requestId: "r1", walletId: "w1", faceCheckStatus: "PASSED" });
  }) as typeof fetch;
  check((await submitFaceCheckTicket("r1", "t".repeat(40))).faceCheckStatus === "PASSED", "ticket accepted");
  check(calls[0].url.endsWith("/api/v1/recovery/requests/r1/face-check"), "ticket posted to recovery");
  const form = { ...toForm(null), faceCheckRequired: true };
  check(validatePolicyForm(form, "w1").policy?.faceCheckRequired === true, "policy form carries faceCheckRequired");
  check(toForm(null).faceCheckRequired === false, "off by default");
} finally {
  globalThis.fetch = originalFetch;
}
console.log(`faceCheck contract: ${checks} checks passed`);
