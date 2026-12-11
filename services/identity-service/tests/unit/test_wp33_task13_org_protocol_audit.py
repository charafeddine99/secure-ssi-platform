"""WP-33 / TASK 13: an organization's audit view lists its own credential issue and verify events.

Those events are written by the protocol services without an organization tag. They are linked on the
server: issue events by the organization's did:web while its issuer capability was ACTIVE, verify events
by verification sessions the organization owns. Nothing is linked from client input.
"""

from __future__ import annotations

from datetime import timedelta

import pytest

from app.domain.persistence import AuditEvent, AuditEventType
from app.infrastructure.persistence.mappers import new_object_id
from tests.unit.test_organizations import ALICE, CAROL, REVIEWER, World
from tests.unit.test_p03_organization_audit import AUDITOR, world  # noqa: F401  (fixture)
from tests.support.capability_evidence import APPROVAL_BODY, authorizations

DID = "did:web:uni.example"


def _append(world: World, event_type: str, actor: str, metadata: dict[str, str], at=None) -> str:  # noqa: F811
    when = at or world.clock()
    event_id = new_object_id()
    world.repository.append(AuditEvent(id=event_id, event_type=AuditEventType(event_type), subject_id="cred-1",
                                       actor_id=actor, correlation_id=None, metadata=metadata, created_at=when,
                                       updated_at=when, version=1))
    world.clock.value += timedelta(seconds=1)
    return str(event_id)


def _issuer(world: World, org: str, did: str, who=ALICE) -> str:  # noqa: F811
    cap = world.as_(who).post(f"/api/v1/organizations/{org}/capabilities", json={
        "type": "ISSUER", "credentialTypes": ["UniversityDegree"], "authorizations": authorizations(["UniversityDegree"]), "purpose": "Diplomas", "issuerDid": did}).json()
    return cap["capabilityId"]


def _decide(world: World, cap: str, decision: str) -> None:  # noqa: F811
    answer = world.as_(REVIEWER).post(f"/api/v1/trust-review/capabilities/{cap}/decision",
                                      json={**APPROVAL_BODY, "decision": decision, "note": "reviewed"})
    assert answer.status_code == 200, answer.text
    world.clock.value += timedelta(seconds=1)


def _items(world: World, who=AUDITOR, org=None, query: str = "?pageSize=100"):  # noqa: F811
    answer = world.as_(who).get(f"/api/v1/organizations/{org or world.org}/audit{query}")
    assert answer.status_code == 200, answer.text
    return answer.json()["items"]


def test_issue_events_count_only_while_the_issuer_capability_is_active(world: World) -> None:  # noqa: F811
    cap = _issuer(world, world.org, DID)
    before = _append(world, "VC_SIGNED", DID, {"claim_profile": "UniversityDegree", "holder_did": "did:key:zHolder"})
    _decide(world, cap, "APPROVE")
    during = _append(world, "VC_SIGNED", DID, {"claim_profile": "UniversityDegree", "holder_did": "did:key:zHolder"})
    _decide(world, cap, "SUSPEND")
    suspended = _append(world, "VC_SIGNED", DID, {"claim_profile": "UniversityDegree"})
    other = _append(world, "VC_SIGNED", "did:web:other.example", {"claim_profile": "UniversityDegree"})
    items = {item["eventId"]: item for item in _items(world)}
    assert during in items and not {before, suspended, other} & set(items)
    entry = items[during]
    assert entry["eventType"] == "VC_SIGNED" and entry["actor"]["kind"] == "ORGANIZATION"
    assert entry["details"] == {"claim_profile": "UniversityDegree"}  # the holder DID is never shown
    assert entry.get("subject") is None


def test_verify_events_come_from_the_organizations_own_sessions(world: World) -> None:  # noqa: F811
    sessions = world.service._db["verification_sessions"]
    sessions.insert_one({"_id": "s1", "sessionId": "sess-mine", "ownerUserId": world.org, "createdAt": world.clock()})
    sessions.insert_one({"_id": "s2", "sessionId": "sess-theirs", "ownerUserId": "another-org", "createdAt": world.clock()})
    mine = _append(world, "VC_VERIFIED", "did:web:verifier.platform.eudi",
                   {"session_id": "sess-mine", "policy_result": "ACCEPT", "holder_did": "did:key:zHolder"})
    rejected = _append(world, "PRESENTATION_REJECTED", "did:web:verifier.platform.eudi",
                       {"session_id": "sess-mine", "policy_result": "REJECT"})
    theirs = _append(world, "VC_VERIFIED", "did:web:verifier.platform.eudi", {"session_id": "sess-theirs"})
    items = {item["eventId"]: item for item in _items(world)}
    assert {mine, rejected} <= set(items) and theirs not in items
    assert items[mine]["details"] == {"policy_result": "ACCEPT"}


def test_event_type_filter_and_date_range_still_apply(world: World) -> None:  # noqa: F811
    cap = _issuer(world, world.org, DID)
    _decide(world, cap, "APPROVE")
    issued = _append(world, "VC_SIGNED", DID, {"claim_profile": "UniversityDegree"})
    only_issue = _items(world, query="?pageSize=100&eventType=VC_SIGNED")
    assert [item["eventId"] for item in only_issue] == [issued]
    assert _items(world, query="?pageSize=100&eventType=MEMBERSHIP_JOINED") and all(
        item["eventType"] == "MEMBERSHIP_JOINED" for item in _items(world, query="?pageSize=100&eventType=MEMBERSHIP_JOINED"))
    later = (world.clock() + timedelta(days=1)).isoformat()
    assert _items(world, query=f"?pageSize=100&eventType=VC_SIGNED&from={later.replace('+', '%2B')}") == []


def test_another_organization_never_sees_these_events(world: World) -> None:  # noqa: F811
    cap = _issuer(world, world.org, DID)
    _decide(world, cap, "APPROVE")
    issued = _append(world, "VC_SIGNED", DID, {"claim_profile": "UniversityDegree"})
    other = world.active_org(applicant=CAROL, name="Example Corp")
    theirs = _items(world, who=CAROL, org=other)
    assert issued not in {item["eventId"] for item in theirs}
    assert world.as_(CAROL).get(f"/api/v1/organizations/{world.org}/audit").status_code == 404


@pytest.mark.parametrize("hostile", ["?organizationId=other", "?issuerDid=did:web:other.example", "?sessionId=sess-x"])
def test_client_supplied_links_are_ignored(world: World, hostile: str) -> None:  # noqa: F811
    _append(world, "VC_SIGNED", "did:web:other.example", {"claim_profile": "X"})
    world.service._db["verification_sessions"].insert_one({"_id": "s3", "sessionId": "sess-x", "ownerUserId": "x", "createdAt": world.clock()})
    _append(world, "VC_VERIFIED", "did:web:verifier", {"session_id": "sess-x"})
    kinds = {item["eventType"] for item in _items(world, query="?pageSize=100&" + hostile[1:])}
    assert not kinds & {"VC_SIGNED", "VC_VERIFIED"}
