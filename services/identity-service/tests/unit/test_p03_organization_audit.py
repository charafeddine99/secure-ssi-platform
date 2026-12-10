"""P-03: an organization's admins and auditors read their own organization's audit trail, nothing else.

Runs the real Mongo audit repository on the in-memory collection, through the HTTP API.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from app.api.v1.dependencies import get_audit_event_repository
from app.api.v1.organizations import ORGANIZATION_EVENT_TYPES
from app.domain.persistence import AuditEvent, AuditEventType
from app.infrastructure.persistence.mappers import new_object_id
from app.infrastructure.persistence.memory_db import MemoryCollection
from app.infrastructure.persistence.repositories import MongoAuditEventRepository
from app.main import app
from tests.unit.test_organizations import ALICE, BOB, CAROL, MALLORY, REVIEWER, World, person

AUDITOR = person("5" * 24, "auditor@uni.example")
ISSUER_OP = person("6" * 24, "operator@uni.example")


@pytest.fixture
def world():
    state = World()
    repository = MongoAuditEventRepository(MemoryCollection())

    def record(event_type: str, subject: str, actor: str, metadata: dict[str, str]) -> None:
        now = state.clock()
        repository.append(AuditEvent(id=new_object_id(), event_type=AuditEventType(event_type), subject_id=subject,
                                     actor_id=actor, correlation_id=None, metadata=metadata, created_at=now,
                                     updated_at=now, version=1))
        state.clock.value += timedelta(seconds=1)

    state.service._record = record
    state.repository = repository
    app.dependency_overrides[get_audit_event_repository] = lambda: repository
    org = state.active_org()
    state.invite_and_join(org, ALICE, AUDITOR, ["ORG_AUDITOR"])
    state.invite_and_join(org, ALICE, ISSUER_OP, ["ISSUER_OPERATOR"])
    state.org = org
    yield state
    app.dependency_overrides.clear()


def _audit(world: World, who: Any, query: str = "") -> Any:
    return world.as_(who).get(f"/api/v1/organizations/{world.org}/audit{query}")


def test_admins_and_auditors_read_their_organization(world: World) -> None:
    for who in (ALICE, AUDITOR):
        answer = _audit(world, who)
        assert answer.status_code == 200, answer.text
        kinds = [item["eventType"] for item in answer.json()["items"]]
        assert kinds[0] == "MEMBERSHIP_JOINED" and "ORGANIZATION_APPLIED" in kinds and "ORGANIZATION_DECIDED" in kinds
        assert answer.headers["cache-control"] == "no-store"


def test_members_without_audit_permission_are_refused(world: World) -> None:
    refused = _audit(world, ISSUER_OP)
    assert refused.status_code == 403 and refused.json()["error"]["code"] == "ORGANIZATION_PERMISSION_DENIED"


@pytest.mark.parametrize("outsider", [MALLORY, REVIEWER, BOB])
def test_outsiders_and_platform_staff_get_404(world: World, outsider: Any) -> None:
    # A non-member cannot even learn that the organization exists; platform staff use the platform audit log.
    assert _audit(world, outsider).status_code == 404


def test_one_organization_never_sees_another(world: World) -> None:
    other = world.active_org(applicant=CAROL, name="Example Corp")
    world.as_(CAROL).post(f"/api/v1/organizations/{other}/invitations", json={"email": "x@corp.example", "roles": ["ORG_AUDITOR"]})
    mine = _audit(world, ALICE, "?pageSize=100").json()["items"]
    theirs = world.as_(CAROL).get(f"/api/v1/organizations/{other}/audit?pageSize=100").json()["items"]
    assert {i["eventId"] for i in mine}.isdisjoint({i["eventId"] for i in theirs})
    assert "MEMBERSHIP_INVITED" in [i["eventType"] for i in theirs]
    assert world.as_(ALICE).get(f"/api/v1/organizations/{other}/audit").status_code == 404
    assert world.as_(CAROL).get(f"/api/v1/organizations/{world.org}/audit").status_code == 404


def test_actors_are_masked_and_details_limited(world: World) -> None:
    body = _audit(world, AUDITOR, "?pageSize=100").text
    for secret in (ALICE.id, AUDITOR.id, REVIEWER.id, ALICE.username, REVIEWER.username, "Letter confirmed by phone"):
        assert secret not in body
    items = _audit(world, AUDITOR, "?pageSize=100").json()["items"]
    decided = next(i for i in items if i["eventType"] == "ORGANIZATION_DECIDED")
    assert decided["actor"] == {"kind": "PLATFORM", "reference": None, "roles": []}
    assert decided["details"] == {"decision": "APPROVE"}
    applied = next(i for i in items if i["eventType"] == "ORGANIZATION_APPLIED")
    assert applied["actor"]["kind"] == "MEMBER" and applied["actor"]["roles"] == ["ORG_ADMIN"]
    assert applied["actor"]["reference"].startswith("m-")


def test_filter_by_type_and_date_and_page(world: World) -> None:
    joined = _audit(world, ALICE, "?eventType=MEMBERSHIP_JOINED").json()["items"]
    assert [i["eventType"] for i in joined] == ["MEMBERSHIP_JOINED", "MEMBERSHIP_JOINED"]
    first = _audit(world, ALICE, "?pageSize=2").json()
    second = _audit(world, ALICE, "?pageSize=2&page=2").json()
    assert first["hasMore"] is True and len(first["items"]) == 2
    assert {i["eventId"] for i in first["items"]}.isdisjoint({i["eventId"] for i in second["items"]})
    everything = _audit(world, ALICE, "?pageSize=100").json()["items"]
    cut = datetime.fromisoformat(everything[1]["createdAt"])
    since = _audit(world, ALICE, "?pageSize=100&from=" + cut.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")).json()["items"]
    assert [i["eventId"] for i in since] == [i["eventId"] for i in everything[:2]]
    future = (datetime.now(UTC) + timedelta(days=400)).strftime("%Y-%m-%dT%H:%M:%SZ")
    assert _audit(world, ALICE, "?pageSize=100&from=" + future).json()["items"] == []


@pytest.mark.parametrize("query", [
    "?eventType=CREDENTIAL_ISSUED", "?eventType=anything", "?pageSize=0", "?pageSize=101", "?page=0",
    "?from=2026-12-02T00:00:00Z&to=2026-12-01T00:00:00Z", "?from=2024-01-01T00:00:00Z&to=2026-01-01T00:00:00Z",
])
def test_bad_filters_are_refused_not_widened(world: World, query: str) -> None:
    assert _audit(world, ALICE, query).status_code in (400, 422)


def test_the_trail_is_read_only(world: World) -> None:
    for method in ("post", "put", "patch", "delete"):
        answer = getattr(world.as_(ALICE), method)(f"/api/v1/organizations/{world.org}/audit")
        assert answer.status_code == 405


def test_suspended_organizations_can_still_be_audited(world: World) -> None:
    world.service._db["organizations"].update_one({"_id": world.org}, {"$set": {"status": "SUSPENDED"}})
    assert _audit(world, AUDITOR).status_code == 200


def test_every_listed_type_is_written_with_the_organization_id() -> None:
    import inspect

    from app.application.services import organization_service

    from app.api.v1.organizations import _PROTOCOL_EVENTS

    source = inspect.getsource(organization_service)
    # Issue and verify events are linked on the server, not tagged (WP-33 / TASK 13).
    for event_type in (t for t in ORGANIZATION_EVENT_TYPES if t not in _PROTOCOL_EVENTS):
        assert f'_record("{event_type}"' in source
