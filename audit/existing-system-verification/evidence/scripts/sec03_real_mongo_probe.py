"""SEC-03 probe on the isolated stack's real MongoDB: 20 parallel failed sign-ins for one synthetic key.

Run with the identity image, on the isolated stack's network, with its MongoDB settings and the
code under test on PYTHONPATH (repo checkout, or /app for the image's pre-fix code). One throwaway
collection, dropped at the end; no account, session or platform record is read or written.
Prints counts only.
"""

import json
import os
import threading

from pymongo import MongoClient

from app.infrastructure.auth.login_throttle import LoginThrottle, LoginThrottleSettings

NAME = "sec03_probe_login_throttle"
db = MongoClient(os.environ["IDENTITY_MONGO_URI"], serverSelectionTimeoutMS=5000)[os.environ["IDENTITY_MONGO_DATABASE"]]
assert NAME not in db.list_collection_names(), "probe collection already exists"
try:
    settings = LoginThrottleSettings(enabled=True, max_failures=5, window_seconds=900,
                                     base_delay_seconds=30, max_delay_seconds=900)
    throttle = LoginThrottle(settings, collection=db[NAME])
    barrier = threading.Barrier(20, timeout=10)
    delays = []

    def run():
        barrier.wait()
        delays.append(throttle.record_failure("login:sec03-probe"))

    threads = [threading.Thread(target=run) for _ in range(20)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(15)
    record = db[NAME].find_one({"_id": "login:sec03-probe"}) or {}
    print(json.dumps({
        "code": os.environ.get("PROBE_LABEL", "?"),
        "parallel_failures": 20, "threshold": 5,
        "stored_failure_count": record.get("failures"),
        "failures_that_started_a_block": sum(d is not None for d in delays),
        "blocked_after_burst_seconds": throttle.retry_after("login:sec03-probe"),
    }))
finally:
    db.drop_collection(NAME)
