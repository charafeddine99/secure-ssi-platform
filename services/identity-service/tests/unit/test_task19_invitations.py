"""TASK 19: organization invitations, reviewed end to end; an invitation is only as good as its inviter today."""

from __future__ import annotations

from datetime import timedelta

import pytest

from app.application.services.organization_service import INVITATION_LIFETIME, INVITATIONS
from app.main import app
from tests.unit.test_organizations import ALICE, BOB, CAROL, World, person

DAN = person("e" * 24, "dan@uni.example")
ERIN = person("f" * 24, "erin@uni.example")


@pytest.fixture
def world():
    state = World()
    yield state
    app.dependency_overrides.clear()


def _invite(world: World, org: str, by, email: str, roles: list[str]) -> str:
    made = world.as_(by).post(f"/api/v1/organizations/{org}/invitations", json={"email": email, "roles": roles})
    assert made.status_code == 201, made.text
    return made.json()["invitationCode"]


def _accept(world: World, who, code: str):
    return world.as_(who).post("/api/v1/organization-invitations/accept", json={"invitationCode": code})


def test_the_code_is_stored_only_as_a_digest_and_never_listed(world: World) -> None:
    org = world.active_org()
    code = _invite(world, org, ALICE, BOB.username, ["VERIFIER_OPERATOR"])
    stored = world.service._db[INVITATIONS].find_one({"organizationId": org})
    assert code not in str(stored) and len(stored["codeHash"]) == 64
    listed = world.as_(ALICE).get(f"/api/v1/organizations/{org}/invitations").text
    assert code not in listed and stored["codeHash"] not in listed


def test_single_use_email_bound_and_expiring(world: World) -> None:
    org = world.active_org()
    code = _invite(world, org, ALICE, BOB.username, ["VERIFIER_OPERATOR"])
    assert _accept(world, CAROL, code).status_code in {400, 403, 404, 409}  # another address
    assert _accept(world, BOB, code).status_code == 200
    assert _accept(world, BOB, code).status_code in {400, 403, 404, 409}  # replay
    late = _invite(world, org, ALICE, DAN.username, ["VERIFIER_OPERATOR"])
    world.clock.value += INVITATION_LIFETIME + timedelta(seconds=1)
    assert _accept(world, DAN, late).status_code in {400, 403, 404, 409}


def test_the_roles_are_the_invitations_not_the_callers_choice(world: World) -> None:
    org = world.active_org()
    code = _invite(world, org, ALICE, BOB.username, ["VERIFIER_OPERATOR"])
    joined = world.as_(BOB).post("/api/v1/organization-invitations/accept",
                                 json={"invitationCode": code, "roles": ["ORG_ADMIN"]})
    assert joined.status_code in {200, 422}
    if joined.status_code == 422:  # unknown fields are refused outright; accept the plain way
        assert _accept(world, BOB, code).status_code == 200
    member = world.as_(ALICE).get(f"/api/v1/organizations/{org}/members").json()
    assert next(m for m in member if m["userId"] == BOB.id)["roles"] == ["VERIFIER_OPERATOR"]


def test_removing_the_inviter_withdraws_their_open_invitations(world: World) -> None:
    org = world.active_org()
    world.invite_and_join(org, ALICE, BOB, ["ORG_ADMIN"])
    pending = _invite(world, org, BOB, DAN.username, ["VERIFIER_OPERATOR"])
    bob = next(m for m in world.as_(ALICE).get(f"/api/v1/organizations/{org}/members").json() if m["userId"] == BOB.id)
    assert world.as_(ALICE).delete(f"/api/v1/organizations/{org}/members/{bob['membershipId']}").status_code in {200, 204}
    stored = world.service._db[INVITATIONS].find_one({"organizationId": org, "email": DAN.username})
    assert stored["status"] == "REVOKED" and stored["revokedReason"] == "INVITER_NO_LONGER_ALLOWED"
    assert _accept(world, DAN, pending).status_code in {400, 403, 404, 409}


def test_losing_the_invite_permission_withdraws_open_invitations(world: World) -> None:
    org = world.active_org()
    membership = world.invite_and_join(org, ALICE, BOB, ["ORG_ADMIN"])
    pending = _invite(world, org, BOB, DAN.username, ["VERIFIER_OPERATOR"])
    changed = world.as_(ALICE).put(f"/api/v1/organizations/{org}/members/{membership}/roles",
                                   json={"roles": ["VERIFIER_OPERATOR"]})
    assert changed.status_code == 200, changed.text
    assert _accept(world, DAN, pending).status_code in {400, 403, 404, 409}


def test_an_invitation_whose_inviter_lost_rights_fails_even_if_not_withdrawn(world: World) -> None:
    org = world.active_org()
    membership = world.invite_and_join(org, ALICE, BOB, ["ORG_ADMIN"])
    pending = _invite(world, org, BOB, ERIN.username, ["VERIFIER_OPERATOR"])
    # Simulate a change made outside the service (for example a restore): the invitation is still OPEN.
    world.service._db["organization_memberships"].update_one({"_id": membership}, {"$set": {"roles": ["ORG_AUDITOR"]}})
    assert world.service._db[INVITATIONS].find_one({"email": ERIN.username})["status"] == "OPEN"
    assert _accept(world, ERIN, pending).status_code in {400, 403, 404, 409}


def test_a_removed_member_loses_access_on_the_next_request(world: World) -> None:
    org = world.active_org()
    membership = world.invite_and_join(org, ALICE, BOB, ["ORG_AUDITOR"])
    assert world.as_(BOB).get(f"/api/v1/organizations/{org}").status_code == 200
    world.as_(ALICE).delete(f"/api/v1/organizations/{org}/members/{membership}")
    assert world.as_(BOB).get(f"/api/v1/organizations/{org}").status_code == 404
