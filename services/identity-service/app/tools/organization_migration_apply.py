"""Apply a reviewed legacy-to-organization plan, roll it back, or check that nothing else changed (TASK 22).

    python -m app.tools.organization_migration_apply apply    --plan reviewed.json --database <name>
           --confirm-database <name> --snapshot <path of a snapshot taken just before> [--write]
    python -m app.tools.organization_migration_apply rollback --batch <id> --database <name>
           --confirm-database <name> [--write]
    python -m app.tools.organization_migration_apply fingerprint --database <name>

Without ``--write`` every command only reports what it would do. The plan comes from
``organization_migration_plan`` and must be reviewed by a person first: a proposal is applied only when the
reviewer set ``approvedForApply: true``, an ``organizationType`` other than the placeholder, and an
``orgAdmin`` that is one of its members. Everything else is skipped and listed.

What applying writes, and nothing more (additive):
- one organization per approved proposal, status SUBMITTED: it still goes through trust review (entity and
  representative checks) like any application; the chosen org admin is its applicant;
- one PENDING membership per member (the org admin gets ORG_ADMIN as well); they become ACTIVE only when
  trust review approves the organization;
- one PENDING issuer capability when the group has exactly one issuer did:web. Verifier capabilities are not
  created: the client id, redirect URIs and claims are the organization's own request, made later in the
  workspace.

Never touched: users and their global roles, DIDs, credentials, wallets, keys, audit events. Every written
document carries ``migrationBatch``; rollback removes exactly those, and refuses an organization that trust
review has already decided on. ``fingerprint`` hashes the protected collections so a before/after comparison
proves they did not change. The real owner database needs the owner's explicit approval; this tool cannot tell
the two apart, so it insists on the database name being typed twice and on a snapshot file.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import secrets
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

ORGANIZATIONS = "organizations"
MEMBERSHIPS = "organization_memberships"
CAPABILITIES = "organization_capabilities"
#: Collections the migration must never change, compared before and after.
PROTECTED = ("users", "credentials", "holder_wallets", "wallet_backups", "managed_keys", "credential_status_entries",
             "status_lists", "trust_registry")
_PLACEHOLDER_TYPE = "OTHER_INSTITUTION"
_TYPES = {"UNIVERSITY", "GOVERNMENT", "COMPANY", "NONPROFIT", "CERTIFICATION_BODY", "OTHER_INSTITUTION"}


def fingerprint(database: Any) -> dict[str, dict[str, Any]]:
    """Count and content hash per protected collection (documents sorted by id, values as text)."""
    out = {}
    for name in PROTECTED:
        documents = sorted(database[name].find({}), key=lambda d: str(d.get("_id")))
        digest = hashlib.sha256()
        for document in documents:
            digest.update(json.dumps(document, sort_keys=True, default=str).encode())
        out[name] = {"count": len(documents), "sha256": digest.hexdigest()}
    return out


def _check(proposal: dict[str, Any]) -> str:
    if proposal.get("approvedForApply") is not True:
        return "not approved by a reviewer (approvedForApply)"
    kind = proposal.get("organizationType")
    if kind not in _TYPES or kind == _PLACEHOLDER_TYPE and not proposal.get("organizationTypeConfirmed"):
        return "organization type not set by the reviewer"
    members = {m["userId"] for m in proposal.get("members", [])}
    if proposal.get("orgAdmin") not in members:
        return "orgAdmin must be one of the members"
    if len(proposal.get("issuerDids") or []) > 1:
        return "several issuer DIDs: manual review"
    return ""


def apply_plan(database: Any, plan: dict[str, Any], *, write: bool, clock=lambda: datetime.now(UTC)) -> dict[str, Any]:
    batch = "mig_" + secrets.token_urlsafe(8)
    now = clock()
    report: dict[str, Any] = {"batch": batch, "write": write, "applied": [], "skipped": [],
                              "manualReview": len(plan.get("manualReview", [])),
                              "verifierCapabilitiesLeftToOrganizations": []}
    for proposal in plan.get("proposedOrganizations", []):
        name = proposal.get("proposedLegalName", "?")
        problem = _check(proposal)
        members = proposal.get("members", [])
        if not problem:
            taken = {m["userId"] for m in members if database[MEMBERSHIPS].find_one(
                {"userId": m["userId"], "status": {"$in": ["PENDING", "ACTIVE"]}})}
            staff = {m["userId"] for m in members if {"admin", "trust_reviewer", "platform_auditor"} & set(
                (database["users"].find_one({"_id": m["userId"]}) or {}).get("roles", []))}
            if taken:
                problem = "a member already belongs to an organization"
            elif staff:
                problem = "a member is platform staff (P-02: staff never join organizations)"
        if problem:
            report["skipped"].append({"proposedLegalName": name, "reason": problem})
            continue
        org_id = "org_" + secrets.token_urlsafe(12)
        admin = proposal["orgAdmin"]
        types = {c["type"] for c in proposal.get("capabilities", [])}
        organization = {
            "_id": org_id, "legalName": name, "organizationType": proposal["organizationType"],
            "jurisdiction": proposal.get("jurisdiction") or "TR", "registrationReference": None,
            "officialDomain": None, "website": None,
            "officialContact": proposal.get("officialContact") or "to be confirmed in trust review",
            "status": "SUBMITTED",
            "application": {"applicantUserId": admin, "applicantTitle": "migrated legacy account",
                            "authorityEvidence": "legacy account; authority to be checked in trust review",
                            "requestedCapabilities": sorted(types), "intendedUse": "migrated from legacy roles",
                            "submittedAt": now},
            "review": None, "history": [{"status": "SUBMITTED", "by": "migration", "at": now}],
            "createdAt": now, "updatedAt": now, "migrationBatch": batch,
        }
        memberships = [{
            "_id": "mem_" + secrets.token_urlsafe(12), "organizationId": org_id, "userId": m["userId"],
            "roles": sorted(set(m.get("proposedRoles", [])) | ({"ORG_ADMIN"} if m["userId"] == admin else set())),
            "status": "PENDING", "invitedBy": None, "createdAt": now, "acceptedAt": None, "migrationBatch": batch,
        } for m in members]
        capabilities = []
        dids = proposal.get("issuerDids") or []
        if "ISSUER" in types and len(dids) == 1 and dids[0].startswith("did:web:"):
            capabilities.append({
                "_id": "cap_" + secrets.token_urlsafe(12), "organizationId": org_id, "type": "ISSUER",
                "status": "PENDING", "details": {"credentialTypes": sorted(proposal.get("credentialTypes") or
                                                                           ["VerifiableCredential"]),
                                                 "purpose": "migrated legacy issuer", "issuerDid": dids[0]},
                "requestedBy": admin, "history": [{"status": "PENDING", "by": "migration", "at": now}],
                "createdAt": now, "updatedAt": now, "migrationBatch": batch})
        if "VERIFIER" in types:
            report["verifierCapabilitiesLeftToOrganizations"].append(name)
        if write:
            database[ORGANIZATIONS].insert_one(organization)
            for membership in memberships:
                database[MEMBERSHIPS].insert_one(membership)
            for capability in capabilities:
                database[CAPABILITIES].insert_one(capability)
        report["applied"].append({"proposedLegalName": name, "organizationId": org_id, "members": len(memberships),
                                  "issuerCapability": bool(capabilities)})
    return report


def rollback(database: Any, batch: str, *, write: bool) -> dict[str, Any]:
    """Remove what one batch wrote. An organization trust review already decided on is left, with its rows."""
    report: dict[str, Any] = {"batch": batch, "write": write, "removed": [], "kept": []}
    for organization in database[ORGANIZATIONS].find({"migrationBatch": batch}):
        if organization.get("status") != "SUBMITTED" or organization.get("review"):
            report["kept"].append({"organizationId": organization["_id"], "reason": "already reviewed"})
            continue
        if write:
            for name in (CAPABILITIES, MEMBERSHIPS):
                database[name].delete_many({"organizationId": organization["_id"], "migrationBatch": batch})
            database[ORGANIZATIONS].delete_one({"_id": organization["_id"], "migrationBatch": batch})
        report["removed"].append(organization["_id"])
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Apply / roll back a reviewed organization migration plan.")
    parser.add_argument("action", choices=("apply", "rollback", "fingerprint"))
    parser.add_argument("--database", required=True)
    parser.add_argument("--confirm-database", default="")
    parser.add_argument("--plan")
    parser.add_argument("--batch")
    parser.add_argument("--snapshot", help="path of the snapshot taken just before applying")
    parser.add_argument("--write", action="store_true", help="without it, nothing is written")
    args = parser.parse_args(argv)
    from pymongo import MongoClient

    database = MongoClient(os.environ["IDENTITY_MONGO_URI"], tz_aware=True,
                           serverSelectionTimeoutMS=5000)[args.database]
    if args.action == "fingerprint":
        print(json.dumps(fingerprint(database), indent=1))
        return 0
    if args.write and args.confirm_database != args.database:
        print(json.dumps({"refused": "type the database name again with --confirm-database"}))
        return 2
    if args.action == "apply":
        if args.write and not (args.snapshot and Path(args.snapshot).is_file()):
            print(json.dumps({"refused": "take a snapshot first and pass it with --snapshot"}))
            return 2
        plan = json.loads(Path(args.plan).read_text(encoding="utf-8"))
        before = fingerprint(database)
        report = apply_plan(database, plan, write=args.write)
        report["protectedUnchanged"] = fingerprint(database) == before
    else:
        report = rollback(database, args.batch, write=args.write)
    print(json.dumps(report, indent=1, default=str))
    return 0 if report.get("protectedUnchanged", True) else 2


if __name__ == "__main__":
    sys.exit(main())
