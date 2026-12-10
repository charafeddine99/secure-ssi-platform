"""TASK 1 probe on the isolated stack's MongoDB (pipe into audit-20261121-identity-service-1: python - < this file).

A throwaway collection, dropped at the end: only unused challenges past purgeAfter are removed;
consumed ones and records written before the change (no purgeAfter) stay.
"""
import json, os, time
from datetime import UTC, datetime, timedelta
from pymongo import ASCENDING, IndexModel, MongoClient

db = MongoClient(os.environ["IDENTITY_MONGO_URI"])[os.environ["IDENTITY_MONGO_DATABASE"]]
NAME = "task1_challenge_ttl_probe"
assert NAME not in db.list_collection_names()
c = db[NAME]
now = datetime.now(UTC)
try:
    # copies of the stack's existing challenge records (written before the change: no purgeAfter)
    legacy = list(db["presentation_challenges"].find({}))
    if legacy:
        c.insert_many(legacy)
    c.insert_many([
        {"_id": "unused-past", "status": "EXPIRED", "purgeAfter": now - timedelta(minutes=5)},
        {"_id": "unused-future", "status": "ISSUED", "purgeAfter": now + timedelta(days=1)},
        {"_id": "consumed", "status": "CONSUMED", "purgeAfter": None},
        {"_id": "legacy-expired", "status": "EXPIRED", "expiresAt": now - timedelta(days=30)},
    ])
    before = c.count_documents({})
    # the old non-TTL expiresAt index stays; the TTL index is on a different field
    c.create_indexes([IndexModel([("expiresAt", ASCENDING)], name="ix_presentation_challenges_expires_at"),
                      IndexModel([("purgeAfter", ASCENDING)], expireAfterSeconds=0, name="ttl_presentation_challenges_unused")])
    deadline = time.time() + 150
    while time.time() < deadline and c.count_documents({"_id": "unused-past"}):
        time.sleep(5)
    print(json.dumps({
        "legacy_records_copied": len(legacy),
        "documents_before": before,
        "documents_after": c.count_documents({}),
        "unused_past_purged": c.count_documents({"_id": "unused-past"}) == 0,
        "unused_future_kept": c.count_documents({"_id": "unused-future"}) == 1,
        "consumed_kept": c.count_documents({"_id": "consumed"}) == 1,
        "legacy_records_kept": c.count_documents({"purgeAfter": {"$exists": False}}),
        "seconds_waited": round(150 - (deadline - time.time())),
    }, indent=1))
finally:
    db.drop_collection(NAME)
