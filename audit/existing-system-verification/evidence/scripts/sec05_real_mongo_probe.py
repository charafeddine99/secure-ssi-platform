"""SEC-05 probe against the isolated stack's real MongoDB (run inside audit-20261121-identity-service-1).

Uses one throwaway collection in the service database (the service account may not create other
databases), dropped at the end, and a synthetic address key, so no platform record is read or
written. Sends 20 password-reset requests for one address at the same moment, then 20 more right
after the hourly window has ended, and counts how many pass the limit (3 per hour).
Optional: OLD_SOURCE_FILE (the pre-fix password_reset_service.py) runs the same probe on the old code.
Prints counts only.
"""

from __future__ import annotations

import json
import os
import sys
import threading
import types
from datetime import UTC, datetime, timedelta

from pymongo import MongoClient

THREADS = 20
REQUESTS = "sec05_probe_requests"


def load(source: str | None):
    if source is None:
        import app.application.services.password_reset_service as module
        return module
    module = types.ModuleType("old_password_reset_service")
    sys.modules[module.__name__] = module  # dataclasses look the module up while the class is built
    exec(compile(source, "old_password_reset_service.py", "exec"), module.__dict__)
    return module


class Counter:
    """Just what _count_request uses: the collection, the limit and the clock."""

    def __init__(self, collection, clock) -> None:
        self._requests = collection
        self._settings = types.SimpleNamespace(max_requests_per_hour=3)
        self._now = clock


def burst(module, counter: Counter, key: str) -> dict[str, int]:
    barrier = threading.Barrier(THREADS, timeout=5)
    outcomes: list[str] = []

    def run() -> None:
        barrier.wait()
        try:
            module.PasswordResetService._count_request(counter, key)
            outcomes.append("allowed")
        except module.PasswordResetRateLimitedError:
            outcomes.append("limited")

    workers = [threading.Thread(target=run) for _ in range(THREADS)]
    for w in workers:
        w.start()
    for w in workers:
        w.join(15)
    return {k: outcomes.count(k) for k in sorted(set(outcomes))}


def probe(module, database, label: str) -> dict:
    now = [datetime.now(UTC).replace(microsecond=0)]
    counter = Counter(database[REQUESTS], lambda: now[0])
    key = f"sec05-probe-{label}"
    first = burst(module, counter, key)
    stored_first = database[REQUESTS].find_one({"_id": key})["count"]
    now[0] += timedelta(seconds=3601)
    after_window = burst(module, counter, key)
    stored_after = database[REQUESTS].find_one({"_id": key})["count"]
    return {"code": label, "limit_per_hour": 3, "parallel_requests": THREADS,
            "first_window": first, "stored_count_first": stored_first,
            "after_window_end": after_window, "stored_count_after": stored_after,
            "documents_for_the_address": database[REQUESTS].count_documents({"_id": key})}


def main() -> None:
    client = MongoClient(os.environ["IDENTITY_MONGO_URI"], serverSelectionTimeoutMS=5000)
    database = client[os.environ["IDENTITY_MONGO_DATABASE"]]
    assert REQUESTS not in database.list_collection_names(), "probe collection already exists"
    try:
        out = [probe(load(None), database, "fixed")]
        old = os.environ.get("OLD_SOURCE_FILE")
        if old:
            out.append(probe(load(open(old, encoding="utf8").read()), database, "pre-fix"))
        print(json.dumps(out, indent=1))
    finally:
        database.drop_collection(REQUESTS)
        client.close()


if __name__ == "__main__":
    sys.exit(main())
