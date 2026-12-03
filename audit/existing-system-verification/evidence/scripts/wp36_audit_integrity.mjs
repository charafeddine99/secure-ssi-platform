// Audit-chain integrity on the ISOLATED audit stack only (compose project audit-20261121). Synthetic data.
// Run it WITHOUT a reset, right after stages that never edit audit rows (wp34, wp35), so the source chain is
// expected to be clean. Phases are labelled in the output:
//   CLEAN    - the chain as the earlier stages left it must verify INTACT, with no rows outside the chain;
//   TAMPERED - one row is changed, removed or duplicated on purpose, detection is checked, and the row is put
//              back exactly as it was. The final check proves the chain is INTACT again with the same counts.
// Never run it after wp31_e2e (that stage deletes audit rows on purpose). Prints no secret and no row content.
// Usage: node --experimental-strip-types wp36_audit_integrity.mjs <results.json>
import { execFileSync } from "node:child_process";
import { readFileSync, writeFileSync } from "node:fs";
import { PROJECT, enroll, isolatedMongo, login } from "./wp31_lib.mjs";

const BASE = "http://localhost:29300";
const DIR = new URL(".", import.meta.url).pathname.replace(/^\/([A-Z]:)/, "$1");
const OUT = process.argv[2];
if (!OUT) throw new Error("usage: wp36_audit_integrity.mjs <results.json>");
const run = Date.now().toString(36);
const user = `auditor.${run}@wp36.test`;
const password = `Wp36-${Math.random().toString(36).slice(2)}-${run}`;
execFileSync("docker", ["exec", "-i", "-w", "/app", `${PROJECT}-identity-service-1`, "python", "-"], {
  input: readFileSync(`${DIR}seed_users.py`, "utf8").replace("json.load(sys.stdin)",
    `json.loads(${JSON.stringify(JSON.stringify({ [user]: { name: "auditor (synthetic)", role: "admin", password } }))})`),
  encoding: "utf8",
});
const results = [];
const report = (phase, name, pass, note = "") => {
  results.push({ phase, name, pass: Boolean(pass), note });
  console.log(`${pass ? "PASS" : "FAIL"} [${phase}] ${name}${note ? " | " + note : ""}`);
};
const admin = await login(BASE, user, password);
await enroll(admin);
const integrity = async () => (await admin("GET", "/api/v1/identity/audit/integrity")).data;
const chained = () => Number(isolatedMongo(`print(db.getSiblingDB("secure_identity").audit_events.countDocuments({chainSeq:{$exists:true}}))`));
const mongo = (body) => JSON.parse(isolatedMongo(`const d=db.getSiblingDB("secure_identity").audit_events; print(JSON.stringify((()=>{${body}})()))`));

// ------------------------------------------------------------------ CLEAN
const markers = mongo(`return d.countDocuments({$or:[{wp31Original:{$exists:true}},{eventType:"WP31_TAMPERED"}]})`);
report("CLEAN", "no left-over tamper markers from earlier stages", markers === 0, `markers=${markers}`);
const start = await integrity();
report("CLEAN", "chain verifies INTACT", start.status === "INTACT" && start.checked > 0, `checked=${start.checked}`);
report("CLEAN", "no audit row outside the chain", start.unchained === 0, `unchained=${start.unchained}`);
const shape = mongo(`const s=d.find({chainSeq:{$exists:true}},{chainSeq:1}).sort({chainSeq:1}).toArray().map(x=>x.chainSeq);
  return {n:s.length, first:s[0], last:s[s.length-1], gaps:s.filter((v,i)=>v!==i+1).length};`);
report("CLEAN", "sequence runs 1..N with no gap", shape.first === 1 && shape.last === shape.n && shape.gaps === 0, JSON.stringify(shape));
const unique = mongo(`return d.getIndexes().filter(i=>i.key.chainSeq===1 && i.unique).length`);
report("CLEAN", "a unique index guards the chain sequence", unique === 1);
const types = mongo(`const r={}; d.aggregate([{$group:{_id:"$eventType",n:{$sum:1}}}]).forEach(x=>r[x._id]=x.n); return r;`);
const has = (re) => Object.keys(types).filter((t) => re.test(t));
for (const [label, re] of [["organization review", /^ORGANIZATION_|^CAPABILITY_/], ["membership", /^MEMBERSHIP_/],
  ["issuer", /VC_SIGNED|CREDENTIAL_(ISSUED|OFFER|REVOKED)/], ["verifier", /PRESENTATION|VERIFICATION/], ["account security", /LOGIN|AUTH|MFA|AUTHENTICATOR|STEP_UP/]]) {
  const found = has(re);
  report("CLEAN", `${label} events are recorded`, found.length > 0, found.slice(0, 6).join(","));
}

// ------------------------------------------------------------------ TAMPERED (each change is undone)
const mid = Math.max(2, Math.floor(shape.n / 2));
const changed = mongo(`const e=d.findOne({chainSeq:${mid}}); d.updateOne({_id:e._id},{$set:{wp36Original:e.eventType,eventType:"WP36_TAMPERED"}}); return 1;`);
let r = await integrity();
report("TAMPERED", "a changed row is detected at its sequence", changed === 1 && r.status === "BROKEN" && r.first_broken_sequence === mid, `first_broken=${r.first_broken_sequence}`);
mongo(`const e=d.findOne({eventType:"WP36_TAMPERED"}); d.updateOne({_id:e._id},{$set:{eventType:e.wp36Original},$unset:{wp36Original:""}}); return 1;`);
r = await integrity();
report("TAMPERED", "restoring the row makes the chain INTACT again", r.status === "INTACT" && r.checked === chained());

const removed = mongo(`const e=d.findOne({chainSeq:${mid}}); d.deleteOne({_id:e._id}); return EJSON.serialize(e);`);
r = await integrity();
report("TAMPERED", "a missing row in the middle is detected", r.status === "BROKEN" && r.first_broken_sequence === mid, `first_broken=${r.first_broken_sequence}`);
mongo(`d.insertOne(EJSON.deserialize(${JSON.stringify(removed)})); return 1;`);
r = await integrity();
report("TAMPERED", "re-inserting the row makes the chain INTACT again", r.status === "INTACT" && r.checked === chained());

const dup = mongo(`const e=d.findOne({chainSeq:${mid}}); delete e._id; try { d.insertOne(e); return "inserted"; } catch (x) { return x.code; }`);
report("TAMPERED", "a duplicate sequence number is refused by the database", dup === 11000, `result=${dup}`);
r = await integrity();
report("TAMPERED", "the chain is unchanged after the refused duplicate", r.status === "INTACT" && r.checked === chained());

const unchainedCopy = mongo(`const e=d.findOne({chainSeq:${mid}}); delete e._id; delete e.chainSeq; delete e.chainPrev; delete e.chainHash; e.wp36Copy=true; d.insertOne(e); return 1;`);
r = await integrity();
report("TAMPERED", "a row written outside the chain is counted as unchained", unchainedCopy === 1 && r.unchained === 1, `unchained=${r.unchained}`);
mongo(`return d.deleteMany({wp36Copy:true}).deletedCount;`);

// Removing the newest rows leaves a shorter chain that still links up: a hash chain alone cannot see truncation.
const tail = mongo(`const e=d.find({chainSeq:{$exists:true}}).sort({chainSeq:-1}).limit(1).next(); d.deleteOne({_id:e._id}); return EJSON.serialize(e);`);
r = await integrity();
report("TAMPERED", "tail truncation (limitation, recorded): the shorter chain still verifies", r.status === "INTACT" && r.checked === chained(),
  `status=${r.status} checked=${r.checked}; no external head anchor for the audit chain`);
const back = mongo(`try { d.insertOne(EJSON.deserialize(${JSON.stringify(tail)})); return 1; } catch (x) { return x.code; }`);
report("TAMPERED", "the removed newest row is put back", back === 1, `result=${back}`);

// ------------------------------------------------------------------ CLEAN again
const end = await integrity();
const left = mongo(`return d.countDocuments({$or:[{wp36Original:{$exists:true}},{wp36Copy:true},{eventType:"WP36_TAMPERED"}]})`);
report("CLEAN", "after the tamper phase the chain is INTACT with no marker left", end.status === "INTACT" && left === 0 && end.unchained === 0,
  `checked=${end.checked} (start ${start.checked}) markers=${left}`);
writeFileSync(OUT, JSON.stringify({ run, startChecked: start.checked, endChecked: end.checked, eventTypes: types, results }, null, 1));
console.log(`done: ${results.filter((x) => x.pass).length} pass, ${results.filter((x) => !x.pass).length} fail`);
