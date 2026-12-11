"""Move stored organizations onto the verification lifecycle (STEP 2). PREPARED, NOT APPLIED.

    python -m app.tools.organization_lifecycle_migration plan     --database <name>
    python -m app.tools.organization_lifecycle_migration apply    --database <name> --confirm-database <name>
           --snapshot <path of a snapshot taken just before> [--valid-days 365] [--write]
    python -m app.tools.organization_lifecycle_migration rollback --batch <id> --database <name>
           --confirm-database <name> [--write]

The service already reads the old values, so nothing breaks while this has not run: a stored ``ACTIVE`` is read
as VERIFIED, and a stored ``SUBMITTED`` is in the PENDING_MANUAL_REVIEW queue. Until it runs, those
organizations have no verification expiry. Applying it:

- ``ACTIVE`` -> ``VERIFIED``; ``SUSPENDED`` stays. Both get a Verification Record (method ``MANUAL_REVIEW``,
  from the stored trust review, marked ``migrated``) and an expiry ``--valid-days`` from the time of the
  migration, so no organization expires on the day it is migrated;
- ``SUBMITTED`` -> ``PENDING_MANUAL_REVIEW`` with an ``AUTOMATED`` / ``UNAVAILABLE`` record, as a new
  application gets today;
- ``REJECTED`` and ``REVOKED`` keep their status; a REVOKED one gets a record of its earlier review.

Never touched: users, memberships, capabilities, credentials, wallets, keys, the trust registry, audit events.
Every write carries ``migrationBatch``; the old status is kept in ``lifecycleMigration.previousStatus`` and
rollback puts it back and removes the batch's records. Without ``--write`` every command only reports. The
real owner database needs the owner's explicit approval; the tool insists on the database name typed twice
and a snapshot file before it writes.
"""

from __future__ import annotations

import argparse
import json
import os
import secrets
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

ORGANIZATIONS = "organizations"
VERIFICATION_RECORDS = "organization_verification_records"
MIGRATION_ACTOR = "migration"
_MOVES = {"ACTIVE": "VERIFIED", "SUBMITTED": "PENDING_MANUAL_REVIEW"}
_REVIEWED = {"ACTIVE", "SUSPENDED", "REVOKED"}


def _aware(value: datetime) -> datetime:
    return value if value.tzinfo else value.replace(tzinfo=UTC)


def plan(database: Any) -> list[dict[str, Any]]:
    """What would change, one entry per organization that is not on the lifecycle yet."""
    out = []
    for organization in database[ORGANIZATIONS].find({}).sort("_id", 1):
        if organization.get("lifecycleMigration"):
            continue
        status = organization.get("status")
        reviewed = status in _REVIEWED and not organization.get("verification")
        if status not in _MOVES and not reviewed:
            continue
        out.append({"organizationId": organization["_id"], "from": status, "to": _MOVES.get(status, status),
                    "verificationRecord": "MANUAL_REVIEW" if reviewed else "AUTOMATED_UNAVAILABLE",
                    "expires": status in {"ACTIVE", "SUSPENDED"}})
    return out


def apply(database: Any, *, valid_days: int, write: bool, now: datetime | None = None) -> dict[str, Any]:
    now = now or datetime.now(UTC)
    batch = "lifecycle_" + secrets.token_hex(6)
    entries = plan(database)
    report: dict[str, Any] = {"batch": batch, "write": write, "changes": entries}
    if not write:
        return report
    for entry in entries:
        organization = database[ORGANIZATIONS].find_one({"_id": entry["organizationId"]})
        review = organization.get("review") or {}
        record_id = "ver_" + secrets.token_urlsafe(12)
        valid_until = now + timedelta(days=valid_days) if entry["expires"] else None
        if entry["verificationRecord"] == "MANUAL_REVIEW":
            record = {"method": "MANUAL_REVIEW", "outcome": "VERIFIED", "actor": review.get("reviewerId") or MIGRATION_ACTOR,
                      "detail": "migrated: trust review stored before the verification lifecycle",
                      "evidence": {key: review.get(key) for key in ("entityVerified", "entityEvidence",
                                                                     "representativeVerified", "representativeEvidence")},
                      "validFrom": review.get("decidedAt") or organization.get("updatedAt"), "validUntil": valid_until}
        else:
            record = {"method": "AUTOMATED", "outcome": "UNAVAILABLE", "actor": MIGRATION_ACTOR,
                      "detail": "migrated: no automated verification source; a trust reviewer checks by hand",
                      "evidence": {}, "validFrom": None, "validUntil": None}
        database[VERIFICATION_RECORDS].insert_one({"_id": record_id, "organizationId": organization["_id"], **record,
                                                   "createdAt": now, "migrationBatch": batch})
        changes: dict[str, Any] = {
            "status": entry["to"], "updatedAt": now,
            "lifecycleMigration": {"batch": batch, "previousStatus": entry["from"], "at": now},
            "history": [*organization.get("history", []),
                        {"status": entry["to"], "by": MIGRATION_ACTOR, "at": now, "from": entry["from"],
                         "reason": "verification lifecycle migration"}],
        }
        if entry["expires"]:
            changes["verification"] = {"recordId": record_id, "method": "MANUAL_REVIEW",
                                       "verifiedAt": record["validFrom"], "validUntil": valid_until}
        result = database[ORGANIZATIONS].update_one({"_id": organization["_id"], "status": entry["from"]},
                                                    {"$set": changes})
        if result.matched_count != 1:  # changed meanwhile: undo this record, report, go on
            database[VERIFICATION_RECORDS].delete_one({"_id": record_id})
            entry["skipped"] = "changed during the migration"
    return report


def rollback(database: Any, batch: str, *, write: bool) -> dict[str, Any]:
    rows = list(database[ORGANIZATIONS].find({"lifecycleMigration.batch": batch}))
    report: dict[str, Any] = {"batch": batch, "write": write, "restored": [], "refused": []}
    for organization in rows:
        moved = organization["lifecycleMigration"]
        expected = _MOVES.get(moved["previousStatus"], moved["previousStatus"])
        if organization["status"] != expected:  # decided on since; rolling back would undo a real decision
            report["refused"].append(organization["_id"])
            continue
        report["restored"].append(organization["_id"])
        if write:
            database[ORGANIZATIONS].update_one(
                {"_id": organization["_id"], "status": expected},
                {"$set": {"status": moved["previousStatus"], "verification": None,
                          "history": [h for h in organization.get("history", [])
                                      if h.get("reason") != "verification lifecycle migration"],
                          "lifecycleMigration": None}})
            database[VERIFICATION_RECORDS].delete_many({"organizationId": organization["_id"], "migrationBatch": batch})
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Move organizations onto the verification lifecycle.")
    parser.add_argument("action", choices=("plan", "apply", "rollback"))
    parser.add_argument("--database", required=True)
    parser.add_argument("--confirm-database", default="")
    parser.add_argument("--snapshot", help="path of the snapshot taken just before applying")
    parser.add_argument("--batch")
    parser.add_argument("--valid-days", type=int, default=365)
    parser.add_argument("--write", action="store_true", help="without it, nothing is written")
    args = parser.parse_args(argv)
    if not 30 <= args.valid_days <= 1095:
        print(json.dumps({"refused": "--valid-days must be 30 to 1095"}))
        return 2
    from pymongo import MongoClient

    database = MongoClient(os.environ["IDENTITY_MONGO_URI"], tz_aware=True,
                           serverSelectionTimeoutMS=5000)[args.database]
    if args.action == "plan":
        print(json.dumps(plan(database), indent=1, default=str))
        return 0
    if args.write and args.confirm_database != args.database:
        print(json.dumps({"refused": "type the database name again with --confirm-database"}))
        return 2
    if args.action == "apply":
        if args.write and not (args.snapshot and Path(args.snapshot).is_file()):
            print(json.dumps({"refused": "take a snapshot first and pass it with --snapshot"}))
            return 2
        report = apply(database, valid_days=args.valid_days, write=args.write)
    else:
        if not args.batch:
            print(json.dumps({"refused": "--batch is required"}))
            return 2
        report = rollback(database, args.batch, write=args.write)
    print(json.dumps(report, indent=1, default=str))
    return 0


if __name__ == "__main__":
    sys.exit(main())
