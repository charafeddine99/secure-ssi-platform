"""P-04: outside checkpoints catch what the hash chain alone cannot (a cut-off tail), and fail closed."""

from __future__ import annotations

import json
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path

import pytest
from bson import ObjectId
from fastapi.testclient import TestClient

from app.api.v1.dependencies import get_audit_checkpoint_service, get_current_principal
from app.application.services.audit_checkpoint import (
    AuditCheckpointService,
    CheckpointStoreError,
    FileCheckpointStore,
    MemoryCheckpointStore,
    derive_checkpoint_key,
)
from app.domain.permissions import Role
from app.infrastructure.persistence.audit_chain import AuditChain, derive_chain_key
from app.infrastructure.persistence.memory_db import MemoryCollection
from app.main import app
from tests.unit.test_organizations import person

ROOT = b"r" * 32


def _event() -> dict:
    return {"_id": ObjectId(), "eventType": "LOGIN", "metadata": {}, "createdAt": datetime.now(UTC)}


class Audit:
    def __init__(self, store=None, events: int = 3) -> None:
        self.collection = MemoryCollection()
        self.chain = AuditChain(self.collection, derive_chain_key(ROOT))
        self.store = store or MemoryCheckpointStore()
        self.service = AuditCheckpointService(self.chain, self.store, derive_checkpoint_key(ROOT),
                                              clock=lambda: datetime(2026, 12, 8, 20, 0, tzinfo=UTC))
        self.add(events)

    def add(self, count: int = 1) -> None:
        for _ in range(count):
            self.chain.insert(_event())

    def drop_newest(self, count: int = 1) -> None:
        for _ in range(count):
            newest = max(self.collection.documents, key=lambda d: d["chainSeq"])
            self.collection.documents.remove(newest)


def test_the_hash_chain_alone_misses_a_cut_off_tail() -> None:
    audit = Audit(events=5)
    audit.drop_newest(2)
    assert audit.chain.verify().status == "INTACT"  # the gap P-04 closes


def test_checkpoints_detect_a_cut_off_tail() -> None:
    audit = Audit(events=5)
    report, written = audit.service.publish()
    assert report.status == "INTACT" and written.chain_sequence == 5
    audit.drop_newest(1)
    detected = audit.service.verify()
    assert detected.status == "TRUNCATED" and not detected.healthy and "1 checkpointed" in detected.detail


def test_events_after_the_last_checkpoint_are_fine_and_get_the_next_one() -> None:
    audit = Audit()
    audit.service.publish()
    audit.add(4)
    assert audit.service.verify().status == "INTACT"
    _, second = audit.service.publish()
    assert second.number == 2 and second.chain_sequence == 7 and second.previous == audit.store.items[0].digest


def test_a_rewritten_chain_is_caught_even_when_it_verifies_on_its_own() -> None:
    audit = Audit()
    audit.service.publish()
    # Someone with the chain key rebuilds the whole chain with different content: it verifies on its own.
    audit.collection.documents.clear()
    audit.add(3)
    assert audit.chain.verify().status == "INTACT"
    assert audit.service.verify().status == "REWRITTEN"


@pytest.mark.parametrize("tamper", ["edit", "drop_middle", "reorder", "forge_seal"])
def test_tampered_checkpoints_are_detected(tamper: str) -> None:
    audit = Audit()
    for _ in range(3):
        audit.service.publish()
        audit.add(1)
    items = audit.store.items
    if tamper == "edit":
        items[1] = replace(items[1], chain_sequence=items[1].chain_sequence - 1)
    elif tamper == "drop_middle":
        del items[1]
    elif tamper == "reorder":
        items[0], items[1] = items[1], items[0]
    else:
        other = AuditCheckpointService(audit.chain, MemoryCheckpointStore(), derive_checkpoint_key(b"x" * 32),
                                       clock=lambda: datetime.now(UTC))
        _, forged = other.publish()
        items.append(replace(forged, number=4, previous=items[-1].digest))
    assert audit.service.verify().status == "CHECKPOINTS_TAMPERED"


def test_nothing_is_written_when_the_chain_or_the_anchor_fails() -> None:
    audit = Audit(events=4)
    audit.service.publish()
    audit.drop_newest(1)
    report, written = audit.service.publish()
    assert report.status == "TRUNCATED" and written is None and len(audit.store.items) == 1

    broken = Audit()
    broken.collection.documents[1]["metadata"] = {"changed": True}
    report, written = broken.service.publish()
    assert report.status == "CHAIN_BROKEN" and written is None and broken.store.items == []


def test_an_unreadable_store_fails_closed() -> None:
    class Broken(MemoryCheckpointStore):
        def read_all(self):
            raise CheckpointStoreError("down")

    audit = Audit(store=Broken())
    report, written = audit.service.publish()
    assert report.status == "STORE_UNAVAILABLE" and not report.healthy and written is None


def test_restore_from_an_older_backup_is_reported_not_hidden() -> None:
    audit = Audit(events=3)
    backup = [dict(d) for d in audit.collection.documents]
    audit.add(3)
    audit.service.publish()
    audit.collection.documents[:] = backup  # restore the older database, checkpoints kept outside
    report = audit.service.verify()
    assert report.status == "TRUNCATED" and report.anchored_sequence == 6 and report.chain_head == 3


def test_file_store_appends_lines_and_reads_them_back(tmp_path: Path) -> None:
    path = tmp_path / "anchor" / "checkpoints.jsonl"
    audit = Audit(store=FileCheckpointStore(path))
    audit.service.publish()
    audit.add(2)
    audit.service.publish()
    lines = path.read_text().splitlines()
    assert len(lines) == 2 and json.loads(lines[1])["previous"] == json.loads(lines[0])["digest"]
    assert audit.service.verify().status == "INTACT" and audit.service.verify().write_once is False
    path.write_text(lines[0] + "\n")  # someone removes the newest checkpoint line ...
    audit.drop_newest(2)              # ... and the matching events
    assert audit.service.verify().status == "INTACT"  # the documented limit of a non-WORM store
    path.write_text("not json\n")
    assert audit.service.verify().status == "STORE_UNAVAILABLE"


def test_first_run_has_no_checkpoint_and_says_so() -> None:
    audit = Audit()
    report = audit.service.verify()
    assert report.status == "NO_CHECKPOINT" and report.checkpoints == 0


@pytest.mark.parametrize(("role", "status"), [(Role.PLATFORM_AUDITOR, 200), (Role.ADMIN, 200), (Role.HOLDER, 403)])
def test_anchor_endpoint_is_read_only_and_needs_audit_read(role: Role, status: int) -> None:
    audit = Audit()
    audit.service.publish()
    audit.drop_newest(1)
    app.dependency_overrides[get_current_principal] = lambda: person("a" * 24, "staff@platform.example", role)
    app.dependency_overrides[get_audit_checkpoint_service] = lambda: audit.service
    try:
        client = TestClient(app, raise_server_exceptions=False)
        answer = client.get("/api/v1/audit/anchor")
        assert answer.status_code == status
        if status == 200:
            assert answer.json()["status"] == "TRUNCATED" and answer.json()["healthy"] is False
        assert client.post("/api/v1/audit/anchor").status_code == 405
        app.dependency_overrides[get_audit_checkpoint_service] = lambda: None
        if status == 200:
            assert client.get("/api/v1/audit/anchor").json()["status"] == "NOT_CONFIGURED"
    finally:
        app.dependency_overrides.clear()
