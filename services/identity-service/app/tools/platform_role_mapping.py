"""Dry-run mapping of today's administrator accounts onto the P-02 platform duties. Never writes anything.

    python -m app.tools.platform_role_mapping [--output mapping.json]

Before P-02 one ``admin`` role held every platform duty. The new ``trust_reviewer`` and ``platform_auditor``
roles each hold one duty, and administrators keep all of theirs, so nothing changes until the owner decides.
This lists, for every account with a platform role, what it has done that belongs to each duty (trust
decisions, invitations), and flags what P-02 no longer allows:

- a platform account that is also a member or the applicant of an organization (an organization admin must
  not be platform staff);
- a trust decision on an organization the reviewer belonged to or applied for (self-approval).

The output holds account ids and counts only, no e-mail addresses. Changing anyone's role is a separate,
owner-approved step, done one account at a time.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from collections import Counter
from typing import Any

PLATFORM_ROLE_NAMES = ("admin", "trust_reviewer", "platform_auditor")


def build_mapping(database: Any) -> dict[str, Any]:
    staff = [u for u in database["users"].find({}) if set(PLATFORM_ROLE_NAMES) & set(u.get("roles", []))]
    memberships: dict[str, list[str]] = {}
    for row in database["organization_memberships"].find({}):
        memberships.setdefault(row.get("userId"), []).append(row.get("organizationId"))
    applied: dict[str, list[str]] = {}
    for row in database["organizations"].find({}):
        applied.setdefault((row.get("application") or {}).get("applicantUserId"), []).append(row.get("_id"))
    decisions: Counter[str] = Counter()
    for row in database["organizations"].find({}):
        if row.get("reviewerId"):
            decisions[row["reviewerId"]] += 1
    for row in database["organization_capabilities"].find({}):
        if row.get("decidedBy"):
            decisions[row["decidedBy"]] += 1
    invitations: Counter[str] = Counter(
        row.get("invitedBy") for row in database["admin_invitations"].find({}) if row.get("invitedBy")
    )

    accounts = []
    for user in staff:
        user_id = user["_id"]
        orgs = sorted(set(memberships.get(user_id, [])) | set(applied.get(user_id, [])))
        self_decided = []
        for org_id in orgs:
            org = database["organizations"].find_one({"_id": org_id}) or {}
            if org.get("reviewerId") == user_id:
                self_decided.append(org_id)
            for capability in database["organization_capabilities"].find({"organizationId": org_id}):
                if capability.get("decidedBy") == user_id:
                    self_decided.append(capability.get("_id"))
        flags = []
        if orgs:
            flags.append("PLATFORM_ACCOUNT_IN_ORGANIZATION")
        if self_decided:
            flags.append("DECIDED_OWN_ORGANIZATION")
        accounts.append({
            "userId": user_id,
            "currentRoles": sorted(user.get("roles", [])),
            "enabled": bool(user.get("enabled", True)),
            "trustDecisions": decisions[user_id],
            "adminInvitationsSent": invitations[user_id],
            "organizations": orgs,
            "selfDecided": self_decided,
            "proposal": "keep current roles; the owner decides whether to move this account to a narrower role",
            "flags": flags,
        })
    return {
        "dryRun": True,
        "writes": 0,
        "platformAccounts": len(accounts),
        "flagged": sum(1 for a in accounts if a["flags"]),
        "accounts": accounts,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Dry-run platform role mapping (read-only).")
    parser.add_argument("--output", default="-")
    args = parser.parse_args(argv)
    from pymongo import MongoClient

    client = MongoClient(os.environ["IDENTITY_MONGO_URI"], tz_aware=True, serverSelectionTimeoutMS=5000)
    mapping = build_mapping(client[os.environ.get("IDENTITY_MONGO_DATABASE", "secure_identity")])
    text = json.dumps(mapping, indent=1, default=str)
    if args.output == "-":
        print(text)
    else:
        with open(args.output, "w", encoding="utf-8") as handle:
            handle.write(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
