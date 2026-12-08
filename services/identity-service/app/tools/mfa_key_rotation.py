"""Rotate the key that seals TOTP secrets (TASK 28).

    python -m app.tools.mfa_key_rotation status   --database <name>
    python -m app.tools.mfa_key_rotation rewrap   --database <name> --confirm-database <name> --journal <file> [--write]
    python -m app.tools.mfa_key_rotation rollback --database <name> --confirm-database <name> --journal <file> [--write]

Rotation, step by step (also in infrastructure/production/RUNBOOK.md):
1. Create a new 32-byte key in the secret manager. Set it as IDENTITY_MFA_FACTOR_KEY_BASE64 with a new
   IDENTITY_MFA_FACTOR_KEY_ID, and move the old key to IDENTITY_MFA_FACTOR_PREVIOUS_KEYS (``id:base64``).
   Restart: new enrolments use the new key, old records still open with the previous key.
2. ``status`` shows how many records each key seals and whether any cannot be opened.
3. ``rewrap`` re-encrypts every record still under an older key with the current key. Without ``--write``
   it only counts. Each change is guarded (the stored value must still be the one read), so a user who
   enrols meanwhile is never overwritten. The journal keeps the old and new sealed values, never a secret.
4. When ``status`` shows nothing under the old key, remove it from IDENTITY_MFA_FACTOR_PREVIOUS_KEYS. Keep the
   old key in escrow until the journal is no longer needed.
Rollback: ``rollback`` puts the old sealed values back from the journal (only where the record still holds the
value the rewrap wrote); the old key must still be configured as current or previous.

Recovery: a record that no configured key opens is reported, never changed; that user re-enrols their
authenticator through account recovery (controlled re-enrolment). Nothing here deletes a factor.

The journal holds sealed values only; keep it with the same care as a backup. Run against the owner database
only with the owner's approval, after a snapshot; test on an isolated copy first.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from collections import Counter
from pathlib import Path
from typing import Any

from app.application.services.step_up_service import MFA_FACTORS_COLLECTION, FactorCipher
from app.domain.persistence import PersistenceUnavailableError

FIELDS = ("secret", "pendingSecret")


def status(collection: Any, cipher: FactorCipher) -> dict[str, Any]:
    by_key: Counter[str] = Counter()
    unreadable = 0
    for document in collection.find({}):
        for field in FIELDS:
            value = document.get(field)
            if not value:
                continue
            by_key[FactorCipher.key_id_of(value) or "unversioned"] += 1
            try:
                cipher.open(document["userId"], value)
            except PersistenceUnavailableError:
                unreadable += 1
    return {"currentKeyId": cipher.current_key_id, "sealedValuesByKey": dict(by_key), "unreadable": unreadable}


def rewrap(collection: Any, cipher: FactorCipher, *, write: bool, journal: Path | None) -> dict[str, Any]:
    report = {"write": write, "rewrapped": 0, "alreadyCurrent": 0, "unreadable": 0, "changedMeanwhile": 0}
    lines = []
    for document in collection.find({}):
        for field in FIELDS:
            value = document.get(field)
            if not value:
                continue
            if FactorCipher.key_id_of(value) == cipher.current_key_id:
                report["alreadyCurrent"] += 1
                continue
            try:
                secret = cipher.open(document["userId"], value)
            except PersistenceUnavailableError:
                report["unreadable"] += 1  # left as it is: the user re-enrols through recovery
                continue
            sealed = cipher.seal(document["userId"], secret)
            del secret
            if write:
                result = collection.update_one({"_id": document["_id"], field: value}, {"$set": {field: sealed}})
                if result.matched_count != 1:
                    report["changedMeanwhile"] += 1
                    continue
                lines.append(json.dumps({"id": str(document["_id"]), "field": field, "old": value, "new": sealed}))
            report["rewrapped"] += 1
    if write and journal is not None:
        with journal.open("a", encoding="utf-8") as handle:
            for line in lines:
                handle.write(line + "\n")
    return report


def rollback(collection: Any, journal: Path, *, write: bool, id_of=lambda value: value) -> dict[str, Any]:
    report = {"write": write, "restored": 0, "changedSince": 0}
    for line in journal.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        entry = json.loads(line)
        if write:
            result = collection.update_one({"_id": id_of(entry["id"]), entry["field"]: entry["new"]},
                                           {"$set": {entry["field"]: entry["old"]}})
            if result.matched_count != 1:
                report["changedSince"] += 1
                continue
        report["restored"] += 1
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Rotate the MFA factor key (re-wrap TOTP secrets).")
    parser.add_argument("action", choices=("status", "rewrap", "rollback"))
    parser.add_argument("--database", required=True)
    parser.add_argument("--confirm-database", default="")
    parser.add_argument("--journal")
    parser.add_argument("--write", action="store_true")
    args = parser.parse_args(argv)
    if args.write and args.confirm_database != args.database:
        print(json.dumps({"refused": "type the database name again with --confirm-database"}))
        return 2
    if args.action != "status" and not args.journal:
        print(json.dumps({"refused": "give --journal (rewrap writes it, rollback reads it)"}))
        return 2
    from pymongo import MongoClient

    from app.config.step_up_settings import load_step_up_settings

    cipher = FactorCipher(load_step_up_settings())
    collection = MongoClient(os.environ["IDENTITY_MONGO_URI"], tz_aware=True,
                             serverSelectionTimeoutMS=5000)[args.database][MFA_FACTORS_COLLECTION]
    if args.action == "status":
        report = status(collection, cipher)
    elif args.action == "rewrap":
        report = rewrap(collection, cipher, write=args.write, journal=Path(args.journal))
    else:
        report = rollback(collection, Path(args.journal), write=args.write)
    print(json.dumps(report, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
