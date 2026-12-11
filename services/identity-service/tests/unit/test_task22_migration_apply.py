"""TASK 22: a reviewed plan is applied additively, can be rolled back, and never changes protected data."""

from __future__ import annotations

from copy import deepcopy

from app.application.services.organization_service import MEMBERSHIPS
from app.infrastructure.persistence.memory_db import MemoryDatabase
from app.tools.organization_migration_apply import apply_plan, fingerprint, rollback, main
from app.tools.organization_migration_plan import build_plan
from tests.unit.test_organization_migration_plan import seeded


def reviewed(db: MemoryDatabase) -> dict:
    plan = build_plan(db)
    for proposal in plan["proposedOrganizations"]:
        if proposal["proposedLegalName"] == "Example University":
            proposal.update(approvedForApply=True, organizationType="UNIVERSITY", orgAdmin="u1",
                            credentialTypes=["UniversityAffiliationCredential"])
    return plan


def _with_protected(db: MemoryDatabase) -> MemoryDatabase:
    db["credentials"].documents.append({"_id": "c1", "issuer": "did:web:uni.example", "holder": "u4"})
    db["holder_wallets"].documents.append({"_id": "w1", "userId": "u4"})
    return db


def test_dry_run_writes_nothing() -> None:
    db = _with_protected(seeded())
    def state() -> dict[str, list]:
        return {n: deepcopy(c.documents) for n, c in db.collections.items() if c.documents}

    before = state()
    report = apply_plan(db, reviewed(db), write=False)
    assert report["applied"] and state() == before


def test_only_reviewed_proposals_are_applied_and_users_credentials_wallets_stay_unchanged() -> None:
    db = _with_protected(seeded())
    before = fingerprint(db)
    plan = reviewed(db)
    report = apply_plan(db, plan, write=True)
    assert fingerprint(db) == before
    assert [a["proposedLegalName"] for a in report["applied"]] == ["Example University"]
    assert report["skipped"] == [] and report["manualReview"] >= 1  # conflicts stay in manual review
    assert report["verifierCapabilitiesLeftToOrganizations"] == ["Example University"]
    org = db["organizations"].find_one({"migrationBatch": report["batch"]})
    assert org["status"] == "SUBMITTED" and org["application"]["applicantUserId"] == "u1"
    members = {m["userId"]: m for m in db[MEMBERSHIPS].find({"organizationId": org["_id"]})}
    assert set(members) == {"u1", "u2"} and all(m["status"] == "PENDING" for m in members.values())
    assert "ORG_ADMIN" in members["u1"]["roles"] and "ORG_ADMIN" not in members["u2"]["roles"]
    cap = db["organization_capabilities"].find_one({"organizationId": org["_id"]})
    assert cap["type"] == "ISSUER" and cap["status"] == "PENDING" and cap["details"]["issuerDid"] == "did:web:uni.example"


def test_unreviewed_proposals_are_skipped() -> None:
    db = seeded()
    report = apply_plan(db, build_plan(db), write=False)
    assert not report["applied"] and all("approvedForApply" in s["reason"] for s in report["skipped"])


def test_placeholder_type_wrong_admin_and_staff_are_refused() -> None:
    db = seeded()
    plan = reviewed(db)
    proposal = plan["proposedOrganizations"][0]
    for change, reason in [({"organizationType": "OTHER_INSTITUTION"}, "type"), ({"orgAdmin": "u9"}, "orgAdmin")]:
        trial = deepcopy(plan)
        trial["proposedOrganizations"][0].update(change)
        report = apply_plan(db, trial, write=False)
        assert any(reason in s["reason"] for s in report["skipped"])
    db["users"].update_one({"_id": "u2"}, {"$set": {"roles": ["verifier", "admin"]}})
    report = apply_plan(db, plan, write=False)
    assert any("platform staff" in s["reason"] for s in report["skipped"]), proposal


def test_running_twice_does_not_double_members() -> None:
    db = seeded()
    apply_plan(db, reviewed(db), write=True)
    again = apply_plan(db, reviewed(db), write=True)
    assert not again["applied"] and "already belongs" in again["skipped"][-1]["reason"]


def test_rollback_removes_only_the_batch_and_keeps_reviewed_organizations() -> None:
    db = seeded()
    db["organizations"].documents.append({"_id": "org_other", "status": "SUBMITTED"})
    report = apply_plan(db, reviewed(db), write=True)
    assert rollback(db, report["batch"], write=False)["removed"]
    assert db["organizations"].find_one({"migrationBatch": report["batch"]}) is not None  # dry-run kept it
    undone = rollback(db, report["batch"], write=True)
    assert len(undone["removed"]) == 1 and db[MEMBERSHIPS].count_documents({}) == 0
    assert db["organizations"].find_one({"_id": "org_other"}) is not None
    second = apply_plan(db, reviewed(db), write=True)
    db["organizations"].find_one({"migrationBatch": second["batch"]})
    db["organizations"].update_one({"migrationBatch": second["batch"]}, {"$set": {"status": "ACTIVE"}})
    kept = rollback(db, second["batch"], write=True)
    assert kept["kept"] and not kept["removed"]


def test_writing_needs_the_database_name_twice_and_a_snapshot(monkeypatch, capsys, tmp_path) -> None:
    import pymongo

    monkeypatch.setenv("IDENTITY_MONGO_URI", "mongodb://unused")
    monkeypatch.setattr(pymongo, "MongoClient", lambda *a, **k: {"isolated": seeded()})
    assert main(["apply", "--database", "isolated", "--plan", "x", "--write"]) == 2
    assert "confirm-database" in capsys.readouterr().out
    assert main(["apply", "--database", "isolated", "--confirm-database", "isolated", "--plan", "x", "--write"]) == 2
    assert "snapshot" in capsys.readouterr().out


def test_trust_review_approval_activates_the_migrated_members() -> None:
    from datetime import UTC, datetime

    from app.application.services import organization_service as module
    from app.application.services.organization_service import OrganizationService
    from tests.unit.test_organizations import REVIEWER, REVIEWER_2

    db = seeded()
    report = apply_plan(db, reviewed(db), write=True)
    module._indexes_ready = False
    service = OrganizationService(db, clock=lambda: datetime.now(UTC), record=lambda *a: None)
    org = report["applied"][0]["organizationId"]
    db[MEMBERSHIPS].insert_one({"_id": "mem_x", "organizationId": org, "userId": "u9", "roles": ["ORG_AUDITOR"],
                                "status": "PENDING"})  # not from the plan: must stay pending
    service.decide_organization(REVIEWER, org, "APPROVE", entity_verified=True, entity_evidence="YÖK list entry 2026",
                                representative_verified=True, representative_evidence="rectorate letter 2026/1",
                                note="migrated")
    service.decide_organization(REVIEWER_2, org, "APPROVE", entity_verified=True, entity_evidence="YÖK list entry 2026",
                                representative_verified=True, representative_evidence="rectorate letter 2026/1",
                                note="migrated")
    statuses = {m["userId"]: m["status"] for m in db[MEMBERSHIPS].find({"organizationId": org})}
    assert statuses == {"u1": "ACTIVE", "u2": "ACTIVE", "u9": "PENDING"}
