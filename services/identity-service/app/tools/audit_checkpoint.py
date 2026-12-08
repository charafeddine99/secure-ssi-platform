"""Publish or verify outside checkpoints of the audit chain (P-04).

    python -m app.tools.audit_checkpoint verify  --store <path outside the database volume>
    python -m app.tools.audit_checkpoint publish --store <path outside the database volume>

Run ``publish`` on a schedule (for example every 15 minutes) and ``verify`` after every restore. Exit codes:
0 healthy, 2 not healthy (truncated, rewritten, tampered checkpoints, broken chain, store unavailable). A
non-zero exit must raise an alert; nothing here treats a failed check as accepted, and nothing here writes
to the audit events. The output holds sequence numbers and statuses only.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from dataclasses import asdict
from datetime import UTC, datetime

from app.application.services.audit_checkpoint import (
    AuditCheckpointService,
    FileCheckpointStore,
    derive_checkpoint_key,
)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Audit chain checkpoints (outside anchor).")
    parser.add_argument("action", choices=("verify", "publish"))
    parser.add_argument("--store", default=os.environ.get("IDENTITY_AUDIT_CHECKPOINT_PATH", ""))
    args = parser.parse_args(argv)
    if not args.store:
        print(json.dumps({"status": "NOT_CONFIGURED", "detail": "give --store or IDENTITY_AUDIT_CHECKPOINT_PATH"}))
        return 2
    from pymongo import MongoClient

    from app.config.revocation_ledger_settings import load_revocation_ledger_settings
    from app.infrastructure.persistence.audit_chain import AuditChain, derive_chain_key
    from app.infrastructure.persistence.indexes import AUDIT_EVENTS_COLLECTION

    root = load_revocation_ledger_settings().mac_key
    client = MongoClient(os.environ["IDENTITY_MONGO_URI"], tz_aware=True, serverSelectionTimeoutMS=5000)
    collection = client[os.environ.get("IDENTITY_MONGO_DATABASE", "secure_identity")][AUDIT_EVENTS_COLLECTION]
    service = AuditCheckpointService(AuditChain(collection, derive_chain_key(root)), FileCheckpointStore(args.store),
                                     derive_checkpoint_key(root), clock=lambda: datetime.now(UTC))
    if args.action == "verify":
        report, written = service.verify(), None
    else:
        report, written = service.publish()
    print(json.dumps({**asdict(report), "written": written.number if written else None}, indent=1))
    return 0 if report.healthy else 2


if __name__ == "__main__":
    sys.exit(main())
