"""Sign-ups that never confirmed their e-mail address: plan (default) or remove. See
app/application/services/unconfirmed_account_cleanup.py for the exact rules.

    python -m app.tools.unconfirmed_accounts                     # read-only plan: count and account ids
    python -m app.tools.unconfirmed_accounts --apply --database <name>

--apply removes only when --database repeats the configured database name, so a command copied to the wrong
environment does nothing. Output has account ids and dates only: no addresses or names. Run it against an
isolated copy first, and never against a live database without the owner's approval.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import UTC, datetime


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Plan or remove never-confirmed sign-ups (7 days).")
    parser.add_argument("--apply", action="store_true", help="remove the planned accounts (default: plan only)")
    parser.add_argument("--database", default="", help="with --apply: must equal the configured database name")
    args = parser.parse_args(argv)
    from pymongo import MongoClient

    from app.application.services import unconfirmed_account_cleanup as cleanup

    name = os.environ.get("IDENTITY_MONGO_DATABASE", "secure_identity")
    if args.apply and args.database != name:
        print(f"Refused: --database must be {name!r} to apply.", file=sys.stderr)
        return 2
    client = MongoClient(os.environ["IDENTITY_MONGO_URI"], tz_aware=True, serverSelectionTimeoutMS=5000)
    database = client[name]
    now = datetime.now(UTC)
    if not args.apply:
        candidates = cleanup.plan(database, now)
        print(json.dumps({"mode": "plan (nothing removed)", "count": len(candidates),
                          "accounts": [{"accountId": c.account_id, "pendingSince": c.pending_since.isoformat()}
                                       for c in candidates]}, indent=1))
        return 0
    from app.api.v1.dependencies import get_audit_event_repository, get_mongo_connection_manager
    from app.domain.persistence import AuditEvent, AuditEventType
    from app.infrastructure.persistence.mappers import new_object_id

    audit = get_audit_event_repository(get_mongo_connection_manager())

    def record(account_id: str) -> None:
        stamp = datetime.now(UTC)
        audit.append(AuditEvent(
            id=new_object_id(), event_type=AuditEventType.ACCOUNT_UNCONFIRMED_REMOVED, subject_id=account_id,
            actor_id=None, correlation_id=None, metadata={"reason": "e-mail not confirmed within 7 days"},
            created_at=stamp, updated_at=stamp, version=1,
        ))

    removed = cleanup.purge(database, now, record_removal=record)
    print(json.dumps({"mode": "applied", "removed": len(removed), "accountIds": removed}, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
