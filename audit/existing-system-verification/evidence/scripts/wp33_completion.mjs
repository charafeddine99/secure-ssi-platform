// Product completion (2026-11-28) live checks on the ISOLATED audit stack only (project audit-20261121):
// password reset by e-mail (development "file" provider), security notices, security-key management
// through the real UI with a virtual authenticator, the factor hold after a reset, the password-spraying
// guard and the recovery owner notice. Synthetic accounts only. Prints no token, password or secret.
// Usage: node --experimental-strip-types wp33_completion.mjs <screenshot dir> <results.json>
import { spawn, spawnSync, execFileSync } from "node:child_process";
import { createHash } from "node:crypto";
import { mkdirSync, readFileSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import { PROJECT, docker, enroll, isolatedMongo, login, sleep, stepUp } from "./wp31_lib.mjs";

const BASE = "http://localhost:29300";
const DIR = new URL(".", import.meta.url).pathname.replace(/^\/([A-Z]:)/, "$1");
const SHOTS = process.argv[2];
const OUT = process.argv[3];
const SCRATCH = process.env.WP31_SCRATCH;
const PORT = 9378;
const IDC = `${PROJECT}-identity-service-1`;
const GWC = `${PROJECT}-api-gateway-1`;
mkdirSync(SHOTS, { recursive: true });

const run = Date.now().toString(36);
const pw = (tag) => `Pc-${tag}-${Math.random().toString(36).slice(2)}-${run}-phrase`;
const names = ["api", "ui", "keys", "hold", "fresh"];
const email = (n) => `${n}.${run}@wp31.test`;
const accounts = Object.fromEntries(names.map((n) => [email(n), { name: `${n} (synthetic)`, role: "holder", password: pw(n) }]));
execFileSync("docker", ["exec", "-i", "-w", "/app", IDC, "python", "-"], {
  input: readFileSync(`${DIR}seed_users.py`, "utf8").replace("json.load(sys.stdin)", `json.loads(${JSON.stringify(JSON.stringify(accounts))})`), encoding: "utf8",
});
const passwordOf = (n) => accounts[email(n)].password;

const results = [];
const consoleErrors = [];
const report = (name, pass, note = "") => { results.push({ name, pass: Boolean(pass), note }); console.log(`${pass ? "PASS" : "FAIL"} ${name}${note ? " | " + note : ""}`); };
const sha256 = (value) => createHash("sha256").update(value).digest("hex");

// ---- raw API calls: no automatic retry, so 429 answers are seen as they are
async function api(method, path, body, cookie = "", extra = {}) {
  const headers = { origin: BASE, "x-ssi-client": "web", "sec-fetch-site": "same-origin", accept: "application/json", ...extra };
  if (cookie) headers.cookie = cookie;
  if (body !== undefined) headers["content-type"] = "application/json";
  const res = await fetch(BASE + path, { method, headers, body: body === undefined ? undefined : JSON.stringify(body) });
  const text = await res.text();
  let data; try { data = JSON.parse(text); } catch { data = text; }
  const set = res.headers.get("set-cookie");
  return { status: res.status, data, headers: res.headers, cookie: set ? set.split(";")[0] : "" };
}

// ---- e-mail written by the development "file" provider inside the isolated identity container
function decodeBody(raw) {
  const split = raw.indexOf("\n\n");
  const head = raw.slice(0, split);
  let body = raw.slice(split + 2);
  if (/Content-Transfer-Encoding:\s*quoted-printable/i.test(head)) {
    body = body.replace(/=\r?\n/g, "").replace(/=([0-9A-F]{2})/g, (_m, h) => String.fromCharCode(parseInt(h, 16)));
  } else if (/Content-Transfer-Encoding:\s*base64/i.test(head)) {
    body = Buffer.from(body.replace(/\s+/g, ""), "base64").toString("utf8");
  }
  const header = (name) => (new RegExp(`^${name}: (.*)$`, "mi").exec(head) || [])[1] || "";
  return { to: header("To"), subject: header("Subject"), body };
}
function mails() {
  const out = docker("exec", IDC, "sh", "-c", 'for f in /tmp/identity-mail/*.eml; do [ -f "$f" ] && { echo "=== $f"; cat "$f"; }; done; true');
  return out.split(/^=== /m).filter((chunk) => chunk.trim()).map((chunk) => decodeBody(chunk.slice(chunk.indexOf("\n") + 1).replace(/\r\n/g, "\n")));
}
const mailsTo = (address) => mails().filter((m) => m.to === address);
const tokenIn = (message) => (/reset-password#token=([A-Za-z0-9_-]{32,128})/.exec(message?.body ?? "") || [])[1] ?? null;
async function newestToken(address, before) {
  for (let i = 0; i < 40; i += 1) {
    const list = mailsTo(address).filter((m) => m.subject === "Reset your Secure SSI password");
    if (list.length > before) return tokenIn(list[list.length - 1]);
    await sleep(250);
  }
  return null;
}
const countResets = (address) => mailsTo(address).filter((m) => m.subject === "Reset your Secure SSI password").length;
function containerLogs(name) {
  const out = spawnSync("docker", ["logs", name], { encoding: "utf8", maxBuffer: 64 * 1024 * 1024 });
  return `${out.stdout}\n${out.stderr}`;
}
function mongoJson(script) {
  return JSON.parse(isolatedMongo(`const d=db.getSiblingDB("secure_identity");print(JSON.stringify(${script}))`));
}

// ---- headless Edge through the DevTools protocol (same approach as wp31_browser.mjs)
const edge = spawn("C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe", [
  "--headless=new", `--remote-debugging-port=${PORT}`, `--user-data-dir=${join(SCRATCH, `edge-pc-${run}`)}`,
  "--window-size=1440,900", "--hide-scrollbars", "--no-first-run", "about:blank",
], { stdio: "ignore" });
let ws;
for (let i = 0; i < 80 && !ws; i += 1) {
  try {
    const page = (await (await fetch(`http://127.0.0.1:${PORT}/json`)).json()).find((t) => t.type === "page");
    if (page) ws = new WebSocket(page.webSocketDebuggerUrl);
  } catch { await sleep(250); }
}
await new Promise((r) => ws.addEventListener("open", r, { once: true }));
let id = 0;
const pending = new Map();
ws.addEventListener("message", (event) => {
  const msg = JSON.parse(event.data);
  if (msg.id && pending.has(msg.id)) { pending.get(msg.id)(msg); pending.delete(msg.id); return; }
  if (msg.method === "Runtime.exceptionThrown") consoleErrors.push(msg.params.exceptionDetails.text);
  if (msg.method === "Runtime.consoleAPICalled" && msg.params.type === "error") {
    consoleErrors.push(msg.params.args.map((a) => a.value ?? a.description ?? "").join(" ").slice(0, 160));
  }
});
const send = (method, params = {}) => new Promise((resolve, reject) => {
  id += 1;
  pending.set(id, (m) => (m.error ? reject(new Error(`${method}: ${m.error.message}`)) : resolve(m.result)));
  ws.send(JSON.stringify({ id, method, params }));
});
const evaluate = async (expression) => {
  const r = await send("Runtime.evaluate", { expression, awaitPromise: true, returnByValue: true });
  if (r.exceptionDetails) throw new Error(`page: ${r.exceptionDetails.text} ${r.exceptionDetails.exception?.description ?? ""}`.slice(0, 300));
  return r.result.value;
};
await send("Page.enable"); await send("Runtime.enable"); await send("DOM.enable"); await send("Network.enable");
await send("Network.setCacheDisabled", { cacheDisabled: true });
const visible = `(e)=>{const r=e.getBoundingClientRect();return r.width>0&&r.height>0&&getComputedStyle(e).visibility!=="hidden"}`;
async function rectOf(selectorJs) {
  return evaluate(`(()=>{const e=(${selectorJs})();if(!e)return null;e.scrollIntoView({block:"center",behavior:"instant"});const r=e.getBoundingClientRect();return {x:r.x+r.width/2,y:r.y+r.height/2,disabled:!!e.disabled}})()`);
}
async function mouseClick(point) {
  for (const type of ["mouseMoved", "mousePressed", "mouseReleased"]) {
    await send("Input.dispatchMouseEvent", { type, x: point.x, y: point.y, button: type === "mouseMoved" ? "none" : "left", clickCount: type === "mouseMoved" ? 0 : 1 });
  }
}
const byText = (label, tag = "button,a") => `()=>[...document.querySelectorAll(${JSON.stringify(tag)})].filter(${visible}).reverse().find(e=>e.textContent.trim().startsWith(${JSON.stringify(label)}))`;
const byAria = (label) => `()=>[...document.querySelectorAll("button")].filter(${visible}).find(e=>e.getAttribute("aria-label")===${JSON.stringify(label)})`;
async function waitFor(selectorJs, ms = 15000) {
  const end = Date.now() + ms;
  for (;;) {
    const r = await rectOf(selectorJs);
    if (r) return r;
    if (Date.now() > end) throw new Error(`timeout waiting for ${selectorJs.slice(0, 90)}`);
    await sleep(200);
  }
}
async function clickOn(selectorJs) {
  const end = Date.now() + 15000;
  for (;;) {
    const r = await waitFor(selectorJs);
    if (!r.disabled) { await mouseClick(r); return; }
    if (Date.now() > end) throw new Error(`stayed disabled: ${selectorJs.slice(0, 90)}`);
    await sleep(200);
  }
}
const click = (label, tag) => clickOn(byText(label, tag));
const fieldByLabel = (label) => `()=>{const l=[...document.querySelectorAll("label")].filter(${visible}).reverse().find(x=>x.textContent.trim().startsWith(${JSON.stringify(label)}));return l?(document.getElementById(l.htmlFor)||l.querySelector("input,textarea,select")):null}`;
async function type(label, value) {
  const r = await waitFor(fieldByLabel(label));
  await mouseClick(r);
  await send("Input.dispatchKeyEvent", { type: "rawKeyDown", key: "a", code: "KeyA", windowsVirtualKeyCode: 65, modifiers: 2, commands: ["selectAll"] });
  await send("Input.dispatchKeyEvent", { type: "keyUp", key: "a", code: "KeyA", windowsVirtualKeyCode: 65, modifiers: 2 });
  await send("Input.insertText", { text: value });
}
const text = () => evaluate("document.body.innerText");
async function waitText(pattern, ms = 20000) {
  const end = Date.now() + ms;
  const re = new RegExp(pattern);
  for (;;) {
    if (re.test(await text())) return true;
    if (Date.now() > end) throw new Error(`timeout waiting for text: ${pattern}`);
    await sleep(250);
  }
}
async function go(path) { await send("Page.navigate", { url: BASE + path }); await sleep(900); }
let shot = 0;
async function screenshot(name) {
  const { data } = await send("Page.captureScreenshot", { format: "png" });
  shot += 1;
  writeFileSync(join(SHOTS, `${String(shot).padStart(2, "0")}-${name}.png`), Buffer.from(data, "base64"));
}
async function signIn(user, pass) {
  await go("/login");
  await type("Username", user);
  await type("Password", pass);
  await send("Input.dispatchKeyEvent", { type: "keyDown", key: "Enter", code: "Enter", windowsVirtualKeyCode: 13, text: "\r" });
  await send("Input.dispatchKeyEvent", { type: "keyUp", key: "Enter", code: "Enter", windowsVirtualKeyCode: 13 });
  await sleep(1500);
  await waitFor(`()=>location.pathname!=="/login"?document.body:null`);
}
async function signOut() {
  await send("Network.clearBrowserCookies");
  await evaluate(`(()=>{ try { localStorage.clear(); sessionStorage.clear(); } catch {} })()`);
}
const keyNames = () => evaluate(`[...document.querySelectorAll('[aria-label="Your passkeys and security keys"] li .fw-bold')].map(e=>e.textContent.trim())`);
// A DELETE from the signed-in page itself (session cookie, same origin), without any step-up token.
const deleteWithoutToken = () => evaluate(`(async () => {
  const h = { "content-type": "application/json", "x-ssi-client": "web", accept: "application/json" };
  const list = await (await fetch("/api/v1/identity/auth/webauthn/credentials", { headers: h, credentials: "include" })).json();
  const del = await fetch("/api/v1/identity/auth/webauthn/credentials/" + list.items[0].id, { method: "DELETE", headers: h, credentials: "include" });
  return { status: del.status, keys: list.items.length };
})()`);

try {
  // ================= Password reset by e-mail (API) =================
  const availability = await api("GET", "/api/v1/identity/auth/password-reset");
  report("reset is available with the file provider and a web origin", availability.status === 200 && availability.data.available === true);
  const apiSession = await api("POST", "/api/v1/identity/auth/token", { username: email("api"), password: passwordOf("api") });
  report("synthetic account signs in with its first password", apiSession.status === 200);
  const before = countResets(email("api"));
  const known = await api("POST", "/api/v1/identity/auth/password-reset/request", { email: email("api") });
  const unknown = await api("POST", "/api/v1/identity/auth/password-reset/request", { email: `nobody.${run}@wp31.test` });
  report("known and unknown addresses get the same 202 answer", known.status === 202 && unknown.status === 202 && JSON.stringify(known.data) === JSON.stringify(unknown.data));
  report("the answer promises to try, never claims a sent message", /will be sent/.test(known.data.message ?? "") && !/has been sent|was sent/.test(known.data.message ?? ""));
  const token = await newestToken(email("api"), before);
  report("a reset message reaches the account's address with a fragment link", Boolean(token), token ? "link uses #token=" : "no message");
  report("no message goes to an unknown address", mailsTo(`nobody.${run}@wp31.test`).length === 0);
  const stored = mongoJson(`d.password_reset_tokens.find({}, {_id:0, tokenHash:1}).toArray()`);
  report("the database keeps only the SHA-256 of the token", stored.some((row) => row.tokenHash === sha256(token)) && !JSON.stringify(stored).includes(token));
  const weak = await api("POST", "/api/v1/identity/auth/password-reset/confirm", { token, newPassword: `${email("api")}-${email("api")}` });
  report("a weak new password is refused (422) and does not use up the link", weak.status === 422);
  const newPassword = pw("api2");
  const confirmed = await api("POST", "/api/v1/identity/auth/password-reset/confirm", { token, newPassword });
  report("the link sets the new password (204)", confirmed.status === 204);
  const reused = await api("POST", "/api/v1/identity/auth/password-reset/confirm", { token, newPassword: pw("api3") });
  report("the link works once (reuse is refused)", reused.status === 400 && reused.data?.error?.code === "PASSWORD_RESET_LINK_INVALID");
  const oldSession = await api("GET", "/api/v1/identity/auth/me", undefined, apiSession.cookie);
  report("the session from before the reset no longer works", oldSession.status === 401, `status ${oldSession.status}`);
  report("the old password no longer signs in", (await api("POST", "/api/v1/identity/auth/token", { username: email("api"), password: passwordOf("api") })).status === 401);
  report("the new password signs in", (await api("POST", "/api/v1/identity/auth/token", { username: email("api"), password: newPassword })).status === 200);
  const forged = await api("POST", "/api/v1/identity/auth/password-reset/confirm", { token: "A".repeat(43), newPassword: pw("x") });
  report("a made-up token is refused", forged.status === 400);
  for (let i = 0; i < 2; i += 1) await api("POST", "/api/v1/identity/auth/password-reset/request", { email: email("api") });
  const limited = await api("POST", "/api/v1/identity/auth/password-reset/request", { email: email("api") });
  report("the fourth request in an hour for one address is limited (429 + Retry-After)", limited.status === 429 && Number(limited.headers.get("retry-after")) > 0);
  await sleep(1500);
  const completedMail = mailsTo(email("api")).find((m) => m.subject === "Your Secure SSI password was reset");
  report("a 'password was reset' notice is written", Boolean(completedMail));
  report("notices carry no token or password", !mailsTo(email("api")).filter((m) => m.subject !== "Reset your Secure SSI password").some((m) => m.body.includes(token) || m.body.includes(newPassword)));
  const logs = containerLogs(IDC) + containerLogs(GWC);
  report("neither the token nor a password appears in identity or gateway logs", !logs.includes(token) && !logs.includes(newPassword) && !logs.includes(passwordOf("api")));
  const notices = mongoJson(`d.security_notifications.find({}, {_id:0, kind:1, status:1, reason:1, provider:1}).toArray()`);
  report("notice records say what was sent, with no message text", notices.some((n) => n.kind === "PASSWORD_RESET_REQUESTED" && n.status === "sent") && notices.some((n) => n.kind === "PASSWORD_RESET_COMPLETED" && n.status === "sent") && !JSON.stringify(notices).includes("token="));

  // ================= Factor hold after a reset (API) =================
  const hold = await login(BASE, email("hold"), passwordOf("hold"));
  await enroll(hold);
  const holdId = (await hold("GET", "/api/v1/identity/auth/me")).data.id;
  const holdBefore = countResets(email("hold"));
  await api("POST", "/api/v1/identity/auth/password-reset/request", { email: email("hold") });
  const holdToken = await newestToken(email("hold"), holdBefore);
  const holdPassword = pw("hold2");
  const holdReset = await api("POST", "/api/v1/identity/auth/password-reset/confirm", { token: holdToken, newPassword: holdPassword });
  // Session revocation compares whole seconds (JWT iat): a token issued in the same second counts as revoked.
  await sleep(1500);
  const held = await login(BASE, email("hold"), holdPassword);
  held.totpSecret = hold.totpSecret;
  held.lastCounter = hold.lastCounter;
  const mfa = await held("GET", "/api/v1/identity/auth/mfa");
  report("after a reset the account's factor list is unchanged (TOTP still enrolled)", holdReset.status === 204 && mfa.data.enrolled === true);
  report("after a reset, binding a new factor needs an existing one even with the global flag off", mfa.data.factorBindingStepUpRequired === true);
  const noProof = await held("POST", "/api/v1/identity/auth/webauthn/register/options", { password: holdPassword });
  report("adding a security key with only the new password is refused", noProof.status === 403, `status ${noProof.status}`);
  const proof = await stepUp(held, "account.factor.bind", holdId);
  const withProof = await held("POST", "/api/v1/identity/auth/webauthn/register/options", { password: holdPassword }, proof);
  report("with a step-up from the existing authenticator app it is allowed", withProof.status === 200, `status ${withProof.status}`);

  // ================= Password reset through the UI =================
  await go("/login");
  await click("Forgot your password?", "a");
  await waitText("Forgot your password\\?");
  await screenshot("forgot-password");
  await type("E-mail address", email("ui"));
  const uiBefore = countResets(email("ui"));
  await click("Send reset link");
  await waitText("Check your inbox");
  report("the forgot-password page shows the generic answer", true);
  const uiToken = await newestToken(email("ui"), uiBefore);
  await send("Page.navigate", { url: `${BASE}/reset-password#token=${uiToken}` });
  await waitText("Choose a new password");
  const href = await evaluate("location.href");
  report("the reset page removes the token from the address bar at once", !href.includes(uiToken) && !href.includes("token="), href.replace(BASE, ""));
  await screenshot("reset-password");
  const uiPassword = pw("ui2");
  await type("New password", uiPassword);
  await type("Repeat the new password", uiPassword);
  await click("Set new password");
  await waitText("Your new password is set");
  await screenshot("reset-done");
  await signIn(email("ui"), uiPassword);
  report("the new password signs in through the UI", true);
  await signOut();

  // ================= Security keys through the UI (virtual authenticators) =================
  await send("WebAuthn.enable", { enableUI: false });
  const options = { protocol: "ctap2", transport: "internal", hasResidentKey: true, hasUserVerification: true, isUserVerified: true, automaticPresenceSimulation: true };
  const first = (await send("WebAuthn.addVirtualAuthenticator", { options })).authenticatorId;
  await signIn(email("keys"), passwordOf("keys"));
  await go("/account/security");
  await waitText("Passkeys and security keys");
  await type("Password to add a key", passwordOf("keys"));
  await click("Register a key");
  await waitText("You can confirm sensitive actions with this key", 20000);
  report("first key registered through the real WebAuthn API", (await keyNames()).length === 1);
  const onlyRemove = await rectOf(byAria(`Remove ${(await keyNames())[0]}`));
  report("the only key cannot be removed from the UI (button disabled)", onlyRemove?.disabled === true);
  await send("WebAuthn.removeVirtualAuthenticator", { authenticatorId: first });
  await send("WebAuthn.addVirtualAuthenticator", { options: { ...options, transport: "usb" } });
  await type("Name for the new key (optional)", "Second key");
  await type("Password to add a key", passwordOf("keys"));
  await click("Add another key");
  await waitText("Second key", 20000);
  report("a second, named key is added", (await keyNames()).includes("Second key"));
  await clickOn(byAria("Rename Security key"));
  await type("Key name", "Laptop key");
  await click("Save");
  await waitText("Laptop key");
  report("a key is renamed", (await keyNames()).includes("Laptop key"));
  const bare = await deleteWithoutToken();
  report("with two keys, removal without a step-up token is refused (403)", bare.status === 403 && bare.keys === 2, `status ${bare.status}`);
  await screenshot("two-keys");
  await clickOn(byAria("Remove Laptop key"));
  await waitText("Remove this key\\?");
  await screenshot("remove-confirm");
  await click("Cancel");
  await sleep(500);
  report("cancelling the confirmation removes nothing", (await keyNames()).length === 2);
  const walletsBefore = mongoJson(`[d.holder_wallets.countDocuments({}), d.managed_keys.countDocuments({})]`);
  await clickOn(byAria("Remove Laptop key"));
  await click("Remove key");
  await waitText("Confirm with your authenticator");
  await click("Use passkey or security key");
  await waitText("was removed", 20000);
  await screenshot("key-removed");
  report("removal asks for a step-up and then removes the key", JSON.stringify(await keyNames()) === JSON.stringify(["Second key"]));
  const walletsAfter = mongoJson(`[d.holder_wallets.countDocuments({}), d.managed_keys.countDocuments({})]`);
  report("wallet and managed SSI keys are untouched", JSON.stringify(walletsBefore) === JSON.stringify(walletsAfter));
  const last = await evaluate(`(async () => {
    const b64u = (buf) => btoa(String.fromCharCode(...new Uint8Array(buf))).replace(/\\+/g, "-").replace(/\\//g, "_").replace(/=+$/, "");
    const unb64u = (s) => Uint8Array.from(atob(s.replace(/-/g, "+").replace(/_/g, "/") + "=".repeat((4 - s.length % 4) % 4)), (c) => c.charCodeAt(0));
    const h = { "content-type": "application/json", "x-ssi-client": "web", accept: "application/json" };
    const list = await (await fetch("/api/v1/identity/auth/webauthn/credentials", { headers: h, credentials: "include" })).json();
    const ref = list.items[0].id;
    const opts = await (await fetch("/api/v1/identity/auth/webauthn/step-up/options", { method: "POST", headers: h, credentials: "include", body: JSON.stringify({ action: "account.factor.remove", resource: ref }) })).json();
    const cred = await navigator.credentials.get({ publicKey: { challenge: unb64u(opts.challenge), rpId: opts.rpId, allowCredentials: (opts.allowCredentials || []).map((c) => ({ type: "public-key", id: unb64u(c.id) })), userVerification: opts.userVerification, timeout: opts.timeout } });
    const credential = { id: cred.id, rawId: b64u(cred.rawId), type: cred.type, clientExtensionResults: {}, response: { clientDataJSON: b64u(cred.response.clientDataJSON), authenticatorData: b64u(cred.response.authenticatorData), signature: b64u(cred.response.signature), userHandle: cred.response.userHandle ? b64u(cred.response.userHandle) : null } };
    const verify = await fetch("/api/v1/identity/auth/webauthn/step-up/verify", { method: "POST", headers: h, credentials: "include", body: JSON.stringify({ action: "account.factor.remove", resource: ref, credential }) });
    const token = (await verify.json()).stepUpToken;
    const del = await fetch("/api/v1/identity/auth/webauthn/credentials/" + ref, { method: "DELETE", headers: { ...h, "x-step-up-token": token }, credentials: "include" });
    return { verify: verify.status, status: del.status, code: (await del.json()).error?.code, ref };
  })()`);
  report("the backend refuses to remove the last key even with a valid removal token (409)", last.verify === 200 && last.status === 409 && last.code === "LAST_AUTHENTICATOR", `verify ${last.verify}, delete ${last.status} ${last.code}`);
  report("the last key is still registered", (await keyNames()).length === 1);
  const other = await login(BASE, email("api"), newPassword);
  const foreign = await other("DELETE", `/api/v1/identity/auth/webauthn/credentials/${last.ref}`);
  report("another account cannot remove this key (404, nothing revealed)", foreign.status === 404);
  const audit = mongoJson(`d.audit_events.countDocuments({eventType: "AUTHENTICATOR_UNBOUND"})`);
  report("the removal is in the audit trail", audit >= 1, `${audit} event(s)`);
  await sleep(1000);
  const keysMail = mailsTo(email("keys")).map((m) => m.subject);
  report("key added and key removed notices are written", keysMail.includes("A security key was added to your Secure SSI account") && keysMail.includes("A security key was removed from your Secure SSI account"));
  const keysId = (await (await login(BASE, email("keys"), passwordOf("keys")))("GET", "/api/v1/identity/auth/me")).data.id;
  await signOut();

  // ================= Recovery owner notice (recovery -> identity, real grant) =================
  docker("exec", "-w", "/app", `${PROJECT}-recovery-service-1`, "python", "-c",
    `from app.core.config import load_settings\nfrom app.infrastructure.managed_keys.identity_gateway import IdentityManagedKeyRecoveryGateway\nIdentityManagedKeyRecoveryGateway(load_settings()).notify_owner(event="RECOVERY_REQUESTED", wallet_id="wallet_${"x".repeat(20)}", owner_user_id="${keysId}", request_id="recovery_live_${run}")`);
  await sleep(1500);
  report("a recovery request e-mails the wallet owner through identity", mailsTo(email("keys")).some((m) => m.subject === "A wallet recovery was started on your Secure SSI account"));

  // ================= Password-spraying guard (gateway, threshold 5 in this run) =================
  // Start with an empty per-IP "sensitive" window (30 a minute), so only the spraying guard can answer 429 here.
  await sleep(61_000);
  const known1 = await api("POST", "/api/v1/identity/auth/token", { username: email("keys"), password: passwordOf("keys") });
  for (let i = 0; i < 5; i += 1) {
    const r = await api("POST", "/api/v1/identity/auth/token", { username: `spray${i}.${run}@wp31.test`, password: "Spring2026!" });
    if (r.status !== 401) report(`spray attempt ${i} reached identity`, false, `status ${r.status}`);
  }
  const paused = await api("POST", "/api/v1/identity/auth/token", { username: `spray9.${run}@wp31.test`, password: "Spring2026!" });
  report("five different failing accounts pause this address's sign-in (429 SIGN_IN_PAUSED)", paused.status === 429 && paused.data?.error?.code === "SIGN_IN_PAUSED" && Number(paused.headers.get("retry-after")) <= 30, `status ${paused.status}`);
  const knownDuring = await api("POST", "/api/v1/identity/auth/token", { username: email("keys"), password: passwordOf("keys") });
  report("an account that signed in from this address still signs in during the pause", known1.status === 200 && knownDuring.status === 200);
  const freshDuring = await api("POST", "/api/v1/identity/auth/token", { username: email("fresh"), password: passwordOf("fresh") });
  report("a first-time account from the same address waits (shared-NAT cost, temporary)", freshDuring.status === 429);
  // A non-sign-in call with the session from before the pause (password-reset shares the per-IP "sensitive" bucket).
  const other2 = await api("GET", "/api/v1/identity/auth/me", undefined, knownDuring.cookie);
  report("only sign-in is paused; other calls still work", other2.status === 200, `status ${other2.status}`);
  await sleep(31_000);
  const freshAfter = await api("POST", "/api/v1/identity/auth/token", { username: email("fresh"), password: passwordOf("fresh") });
  report("after the cool-down the same account signs in (no permanent block)", freshAfter.status === 200, `status ${freshAfter.status}`);
} catch (error) {
  report("completion run stopped", false, String(error).slice(0, 300));
  await screenshot("failure").catch(() => null);
} finally {
  writeFileSync(OUT, JSON.stringify({ run, results, consoleErrors }, null, 1));
  const passed = results.filter((r) => r.pass).length;
  console.log(`\nTOTAL pass=${passed} fail=${results.length - passed} consoleErrors=${consoleErrors.length}`);
  edge.kill();
  process.exit(results.length === passed ? 0 : 1);
}
