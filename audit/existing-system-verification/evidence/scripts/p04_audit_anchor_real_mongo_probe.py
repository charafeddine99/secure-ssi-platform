"""P-04 real MongoDB probe: chain events, publish a checkpoint, cut the tail, verify again via the CLI."""
import json, os, subprocess, sys
from datetime import UTC, datetime
from bson import ObjectId
from pymongo import MongoClient
from app.config.revocation_ledger_settings import load_revocation_ledger_settings
from app.infrastructure.persistence.audit_chain import AuditChain, derive_chain_key
from app.infrastructure.persistence.indexes import AUDIT_EVENTS_COLLECTION

col = MongoClient(os.environ["IDENTITY_MONGO_URI"], tz_aware=True)["p04probe"][AUDIT_EVENTS_COLLECTION]
chain = AuditChain(col, derive_chain_key(load_revocation_ledger_settings().mac_key))
for _ in range(6):
    chain.insert({"_id": ObjectId(), "eventType": "LOGIN", "metadata": {}, "createdAt": datetime.now(UTC)})
env = {**os.environ, "IDENTITY_MONGO_DATABASE": "p04probe"}
def cli(action):
    out = subprocess.run([sys.executable, "-m", "app.tools.audit_checkpoint", action, "--store", "/tmp/anchor/cp.jsonl"],
                         env=env, capture_output=True, text=True)
    body = json.loads(out.stdout)
    return out.returncode, body["status"], body.get("written"), body["chain_head"], body["anchored_sequence"]
print("verify before any checkpoint:", cli("verify"))
print("publish:", cli("publish"))
print("chain alone after cutting 2 newest:", end=" ")
for _ in range(2):
    col.delete_one({"_id": col.find().sort("chainSeq", -1).limit(1)[0]["_id"]})
print(chain.verify().status)
print("verify after cut:", cli("verify"))
print("publish after cut (must refuse):", cli("publish"))
print("checkpoint lines:", len(open("/tmp/anchor/cp.jsonl").read().splitlines()))
