import { test } from "node:test";
import assert from "node:assert/strict";
import { createHash, createHmac } from "node:crypto";
import { readFileSync } from "node:fs";
import { solveProofOfWork } from "../src/lib/proofOfWork.ts";

const sha256 = (text: string) => createHash("sha256").update(text).digest("hex");

test("the solver finds the number the server hid and returns the ALTCHA payload", async () => {
  const salt = "a1b2c3?expires=4102444800";
  const challenge = sha256(`${salt}1234`);
  const signature = createHmac("sha256", "k".repeat(40)).update(challenge).digest("hex");
  const payload = await solveProofOfWork({ algorithm: "SHA-256", challenge, maxnumber: 2000, salt, signature });
  assert.deepEqual(JSON.parse(atob(payload)), { algorithm: "SHA-256", challenge, number: 1234, salt, signature });
});

test("an unknown algorithm or an unsolvable challenge fails instead of sending a guess", async () => {
  await assert.rejects(solveProofOfWork({ algorithm: "MD5", challenge: "x", maxnumber: 10, salt: "s", signature: "y" }));
  await assert.rejects(solveProofOfWork({ algorithm: "SHA-256", challenge: "0".repeat(64), maxnumber: 10, salt: "s", signature: "y" }));
});

test("the payload fields match what the identity service checks", () => {
  const service = readFileSync(new URL("../../../services/identity-service/app/application/services/sign_up_challenge_service.py", import.meta.url), "utf8");
  assert.match(service, /fields = \{"algorithm": str, "challenge": str, "salt": str, "signature": str, "number": int\}/);
  assert.match(service, /ALGORITHM = "SHA-256"/);
});
