"""Read-only report: which existing accounts have evidence of a confirmed e-mail address (owner decision of
2026-12-12: existing accounts are never marked confirmed in bulk, and uncertain ones are reported first).

    python -m app.tools.email_verification_report [--ids]

Categories, per account (deleted accounts are counted apart):
- CONFIRMED: a verification record with ``verifiedAt``: the address was confirmed with a link or code.
- PENDING: registered under required verification and not confirmed yet.
- NO_EVIDENCE: no verification record (created before verification was on, seeded, invited staff, ...).
  Nothing says whether the address works; these accounts are neither confirmed nor locked by this report.
Counts are split by role. With --ids the NO_EVIDENCE and PENDING account ids are listed; addresses and names
are never printed. Nothing is written.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from collections import Counter
from typing import Any

from app.application.services.email_verification_service import EMAIL_VERIFICATION_STATE_COLLECTION


def build_report(database: Any, *, include_ids: bool = False) -> dict[str, Any]:
    states = {str(s["_id"]): s for s in database[EMAIL_VERIFICATION_STATE_COLLECTION].find({})}
    totals: Counter[str] = Counter()
    by_role: dict[str, Counter[str]] = {}
    ids: dict[str, list[str]] = {"NO_EVIDENCE": [], "PENDING": []}
    deleted = 0
    for user in database["users"].find({}):
        if user.get("deletedAt") is not None:
            deleted += 1
            continue
        account_id = str(user["_id"])
        state = states.get(account_id)
        if state and state.get("verifiedAt") is not None:
            category = "CONFIRMED"
        elif state and state.get("required"):
            category = "PENDING"
        else:
            category = "NO_EVIDENCE"
        totals[category] += 1
        for role in user.get("roles") or ["(none)"]:
            by_role.setdefault(role, Counter())[category] += 1
        if category in ids:
            ids[category].append(account_id)
    report: dict[str, Any] = {
        "mode": "read-only report (nothing written)",
        "totals": {key: totals.get(key, 0) for key in ("CONFIRMED", "PENDING", "NO_EVIDENCE")},
        "byRole": {role: dict(counter) for role, counter in sorted(by_role.items())},
        "deletedAccountsSkipped": deleted,
        "note": "NO_EVIDENCE accounts are not marked confirmed and are not locked; the owner decides next steps.",
    }
    if include_ids:
        report["accountIds"] = ids
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Read-only e-mail confirmation report for existing accounts.")
    parser.add_argument("--ids", action="store_true", help="list account ids of PENDING and NO_EVIDENCE accounts")
    args = parser.parse_args(argv)
    from pymongo import MongoClient

    client = MongoClient(os.environ["IDENTITY_MONGO_URI"], tz_aware=True, serverSelectionTimeoutMS=5000)
    database = client[os.environ.get("IDENTITY_MONGO_DATABASE", "secure_identity")]
    print(json.dumps(build_report(database, include_ids=args.ids), indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
