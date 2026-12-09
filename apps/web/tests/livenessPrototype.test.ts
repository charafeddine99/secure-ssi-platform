import assert from "node:assert/strict";
import { test } from "node:test";
import { readFileSync } from "node:fs";
import { AttemptGate, LivenessSession, pickChallenges, yawFromLandmarks, type FrameSignal } from "../src/biometric/liveness.ts";

// WP-33 liveness prototype: synthetic signal sequences stand in for presentation attacks and genuine moves.
const face = (t: number, extra: Partial<FrameSignal> = {}): FrameSignal =>
  ({ t, faces: 1, blinkLeft: 0.05, blinkRight: 0.05, yaw: 0, faceArea: 0.12, ...extra });

function run(session: LivenessSession, frames: FrameSignal[]) {
  let state = session.current();
  for (const f of frames) state = session.push(f);
  return state;
}

const blink = (start: number) => [face(start), face(start + 100, { blinkLeft: 0.8, blinkRight: 0.8 }), face(start + 200)];
const turn = (start: number, yaw: number) => [face(start), face(start + 100, { yaw }), face(start + 200)];

test("a genuine blink and turn in the asked order passes", () => {
  const session = new LivenessSession(["BLINK", "TURN_LEFT"]);
  assert.equal(run(session, [...blink(0), ...turn(300, -0.6)]).status, "PASSED");
});

test("a printed photo or still image (no movement) times out", () => {
  const session = new LivenessSession(["BLINK", "TURN_RIGHT"]);
  const frames = Array.from({ length: 80 }, (_, i) => face(i * 100));
  const state = run(session, frames);
  assert.equal(state.status, "FAILED");
  assert.equal(state.status === "FAILED" && state.reason, "CHALLENGE_TIMEOUT");
});

test("a recording of the wrong order fails on the opposite turn", () => {
  const session = new LivenessSession(["TURN_LEFT", "BLINK"]);
  const state = run(session, turn(0, 0.6));
  assert.equal(state.status === "FAILED" && state.reason, "WRONG_MOVEMENT");
});

test("eyes held closed never count as a blink", () => {
  const session = new LivenessSession(["BLINK"], { stepTimeoutMs: 1000 });
  const frames = Array.from({ length: 15 }, (_, i) => face(i * 100, { blinkLeft: 0.9, blinkRight: 0.9 }));
  assert.equal(run(session, frames).status, "FAILED");
});

test("one-eye wink is not a blink", () => {
  const session = new LivenessSession(["BLINK"], { stepTimeoutMs: 1000 });
  const frames = [face(0), ...Array.from({ length: 12 }, (_, i) => face(100 + i * 100, { blinkLeft: 0.9, blinkRight: 0.05 }))];
  assert.equal(run(session, frames).status, "FAILED");
});

test("a second face in view fails at once", () => {
  const session = new LivenessSession(["BLINK"]);
  const state = run(session, [face(0), face(100, { faces: 2 })]);
  assert.equal(state.status === "FAILED" && state.reason, "MULTIPLE_FACES");
});

test("no face for the grace period fails; a short dropout does not", () => {
  const brief = new LivenessSession(["BLINK"]);
  assert.equal(run(brief, [face(0), face(100, { faces: 0 }), face(600, { faces: 0 }), ...blink(800)]).status, "PASSED");
  const gone = new LivenessSession(["BLINK"]);
  const state = run(gone, [face(0), ...Array.from({ length: 20 }, (_, i) => face(100 + i * 100, { faces: 0 }))]);
  assert.equal(state.status === "FAILED" && state.reason, "NO_FACE");
});

test("a far-away face fails as too small", () => {
  const session = new LivenessSession(["BLINK"]);
  const state = run(session, Array.from({ length: 20 }, (_, i) => face(i * 100, { faceArea: 0.01 })));
  assert.equal(state.status === "FAILED" && state.reason, "FACE_TOO_SMALL");
});

test("a frozen or stalled stream fails", () => {
  const gap = new LivenessSession(["BLINK"]);
  assert.equal((() => { const s = run(gap, [face(0), face(3000)]); return s.status === "FAILED" && s.reason; })(), "STREAM_STALLED");
  const frozen = new LivenessSession(["BLINK"]);
  frozen.push(face(0));
  const s = frozen.tick(2000);
  assert.equal(s.status === "FAILED" && s.reason, "STREAM_STALLED");
  const lost = new LivenessSession(["BLINK"]);
  const l = lost.streamLost();
  assert.equal(l.status === "FAILED" && l.reason, "STREAM_STALLED");
});

test("a finished session does not change again", () => {
  const session = new LivenessSession(["BLINK"]);
  run(session, blink(0));
  assert.equal(session.push(face(400, { faces: 3 })).status, "PASSED");
});

test("challenges are two different ones and the order varies", () => {
  const orders = new Set<string>();
  for (let i = 0; i < 200; i += 1) {
    const picked = pickChallenges();
    assert.equal(picked.length, 2);
    assert.notEqual(picked[0], picked[1]);
    orders.add(picked.join(","));
  }
  assert.ok(orders.size >= 4, `only ${orders.size} orders seen`);
});

test("yaw follows the mirrored preview and survives degenerate input", () => {
  assert.ok(yawFromLandmarks(0.7, 0.3, 0.8) < -0.3); // nose toward image right = user's head toward screen left
  assert.ok(yawFromLandmarks(0.4, 0.3, 0.8) > 0.3);
  assert.equal(yawFromLandmarks(0.5, 0.5, 0.5), 0);
});

test("three failures pause new attempts for a minute", () => {
  const gate = new AttemptGate();
  for (const t of [0, 10, 20]) gate.recordFailure(t);
  assert.equal(gate.canStart(30), false);
  assert.ok(gate.waitMs(30) > 59_000);
  assert.equal(gate.canStart(60_001), true);
});

test("the prototype stores and sends nothing, and keeps a fallback", () => {
  const sources = ["liveness.ts", "faceModel.ts", "PrototypeApp.tsx"].map((f) => readFileSync(new URL(`../src/biometric/${f}`, import.meta.url), "utf8")).join("\n");
  for (const banned of ["fetch(", "XMLHttpRequest", "localStorage", "sessionStorage", "indexedDB", "toDataURL", "toBlob", "apiRequest", "sendBeacon", "WebSocket"]) {
    assert.equal(sources.includes(banned), false, `${banned} must not appear in the prototype`);
  }
  assert.ok(sources.includes("getTracks().forEach((track) => track.stop())"), "the camera is turned off when the check ends");
  assert.ok(sources.includes("passkey or authenticator app"), "the fallback is named");
});

test("only the prototype location may use the camera; the app keeps camera=()", () => {
  const conf = readFileSync(new URL("../nginx.conf", import.meta.url), "utf8");
  const [serverPart, rest] = conf.split("location /biometric-prototype/ {");
  assert.ok(rest, "prototype location exists");
  const block = rest.slice(0, rest.indexOf("\n    }\n"));
  assert.match(serverPart, /Permissions-Policy "camera=\(\),/);
  assert.match(block, /Permissions-Policy "camera=\(self\),/);
  assert.match(block, /try_files \$uri \$uri\/index\.html =404;/);
  for (const header of ["Content-Security-Policy", "X-Frame-Options", "X-Content-Type-Options", "Cross-Origin-Embedder-Policy", "Cache-Control \"no-store\""]) {
    assert.ok(block.includes(header), `${header} repeated in the prototype location`);
  }
  assert.ok(block.includes("connect-src 'self';") && block.includes("form-action 'none'"));
  const vite = readFileSync(new URL("../vite.config.ts", import.meta.url), "utf8");
  assert.ok(vite.includes('env.VITE_FACE_PROTOTYPE_ENABLED === "true"'), "page emitted only when the flag is on");
  const docker = readFileSync(new URL("../Dockerfile", import.meta.url), "utf8");
  assert.ok(docker.includes("ARG VITE_FACE_PROTOTYPE_ENABLED=false"), "off by default in the image");
});
