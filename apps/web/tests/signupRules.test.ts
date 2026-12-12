import { test } from "node:test";
import assert from "node:assert/strict";
import {
  confirmationProblem,
  emailProblem,
  nameProblem,
  passwordProblem,
  passwordStrength,
} from "../src/lib/signupRules.ts";

test("a name of one word or any script is accepted", () => {
  for (const name of ["Al", "Cher", "Ayşe Yılmaz", "Ελένη", "محمد", "  Jo  ", "x".repeat(200)]) {
    assert.equal(nameProblem(name), null, name);
  }
});

test("empty, too long and control-character names are refused, as on the server", () => {
  assert.match(nameProblem("   ") ?? "", /2 to 200/);
  assert.match(nameProblem("x".repeat(201)) ?? "", /at most 200/);
  assert.match(nameProblem("Bad\u0000Name") ?? "", /cannot be used/);
  assert.match(nameProblem("Evil\u202eeman") ?? "", /cannot be used/);
});

test("passwords: 15 characters, spaces and Unicode allowed, no composition rule", () => {
  assert.match(passwordProblem("only14chars!!!", "a@example.test") ?? "", /15/);
  assert.equal(passwordProblem("correct horse battery staple", "a@example.test"), null);
  assert.equal(passwordProblem("çok güzel bir şifre cümlesi", "a@example.test"), null);
  assert.equal(passwordProblem("lowercase only but quite long", "a@example.test"), null);
  assert.match(passwordProblem("my-password-is-long-enough", "a@example.test") ?? "", /common/);
  assert.match(passwordProblem("alice.smith-horse-staple-9", "alice.smith@example.test") ?? "", /account name/);
});

test("the confirmation must match exactly", () => {
  assert.equal(confirmationProblem("same value", "same value"), null);
  assert.match(confirmationProblem("same value", "same value ") ?? "", /different/);
});

test("the strength indicator depends on length and the refusal rules only", () => {
  assert.equal(passwordStrength("short", "a@example.test"), "too-short");
  assert.equal(passwordStrength("my-password-is-long-enough", "a@example.test"), "refused");
  assert.equal(passwordStrength("fifteen chars ok", "a@example.test"), "acceptable");
  assert.equal(passwordStrength("correct horse battery staple", "a@example.test"), "strong");
});

test("e-mail addresses need a domain with a dot", () => {
  assert.equal(emailProblem(" holder@example.test "), null);
  assert.match(emailProblem("holder@localhost") ?? "", /valid/);
});
