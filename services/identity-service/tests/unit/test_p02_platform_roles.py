"""P-02: the platform duties held by one ``admin`` role get two narrower roles.

- ``trust_reviewer`` reviews organization applications and capabilities, nothing else;
- ``platform_auditor`` reads the audit trail and the trust registry, nothing else, and nothing writes audit;
- ``admin`` keeps every permission it had (no automatic change to existing administrators);
- platform staff cannot apply for or join an organization, so an organization admin is never platform staff;
- an admin invitation names the platform role; invitations made before P-02 still mean ``admin``;
- the mapping tool only reads and flags what P-02 forbids.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from hashlib import sha256
from types import SimpleNamespace

import pytest
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient

from app.api.v1 import audit as audit_api
from app.api.v1.dependencies import get_audit_event_repository, get_current_principal
from app.api.v1.registration import INVITATIONS_COLLECTION, RegisterRequest, register_account
from app.domain.permissions import PLATFORM_ROLES, Permission, Role, permissions_for_roles
from app.infrastructure.persistence.memory_db import MemoryDatabase
from app.main import app
from app.tools.platform_role_mapping import build_mapping
from tests.unit.test_organizations import APPLICATION, World, person
from tests.unit.test_p01_email_verification import Hasher
from tests.unit.test_p01_email_verification import World as RegistrationWorld

P = Permission

# What ``admin`` could do before P-02; it must keep all of it.
ADMIN_BEFORE = {
    P.AUTH_SELF_READ, P.ADMIN_KEY_RECONCILE, P.ADMIN_OPERATIONS_READ, P.ADMIN_USERS_READ, P.ADMIN_USERS_WRITE,
    P.ADMIN_BACKUP_READ, P.ADMIN_BACKUP_WRITE, P.ADMIN_INCIDENTS_WRITE, P.TRUST_REGISTRY_READ,
    P.TRUST_REGISTRY_WRITE, P.TRUST_REVIEW_DECIDE, P.CREDENTIALS_VALIDATE, P.CREDENTIALS_VERIFY,
    P.PRESENTATIONS_READ, P.PRESENTATIONS_RECONCILE, P.WALLET_KEY_READ, P.WALLET_KEY_COMPROMISE,
    P.WALLET_KEY_DESTROY, P.WALLET_KEY_RECONCILE,
}


# --- permission matrix ------------------------------------------------------------------------------------

def test_trust_reviewer_holds_only_the_review_duty() -> None:
    assert set(permissions_for_roles([Role.TRUST_REVIEWER])) == {
        P.AUTH_SELF_READ, P.TRUST_REVIEW_DECIDE, P.TRUST_REGISTRY_READ}


def test_platform_auditor_only_reads() -> None:
    granted = set(permissions_for_roles([Role.PLATFORM_AUDITOR]))
    assert granted == {P.AUTH_SELF_READ, P.PLATFORM_AUDIT_READ, P.TRUST_REGISTRY_READ}
    assert not any(p.value.endswith((":write", ":decide", ":sign", ":revoke", ":destroy")) for p in granted)


def test_existing_administrators_keep_every_permission() -> None:
    granted = set(permissions_for_roles([Role.ADMIN]))
    assert ADMIN_BEFORE <= granted and granted - ADMIN_BEFORE == {P.PLATFORM_AUDIT_READ}


def test_no_role_outside_the_platform_gets_a_platform_duty() -> None:
    for role in set(Role) - PLATFORM_ROLES:
        granted = set(permissions_for_roles([role]))
        assert not granted & {P.TRUST_REVIEW_DECIDE, P.PLATFORM_AUDIT_READ, P.ADMIN_USERS_WRITE}, role


# --- audit API: read for the auditor, nothing to write ----------------------------------------------------

class EmptyAudit:
    def list_recent(self, *, event_type=None, limit=100):  # noqa: ANN001
        return []


@pytest.fixture
def audit_client():
    app.dependency_overrides[get_audit_event_repository] = EmptyAudit
    try:
        yield TestClient(app, raise_server_exceptions=False)
    finally:
        app.dependency_overrides.clear()


@pytest.mark.parametrize(("role", "status"), [
    (Role.PLATFORM_AUDITOR, 200), (Role.ADMIN, 200), (Role.TRUST_REVIEWER, 403), (Role.HOLDER, 403),
    (Role.ISSUER, 403),
])
def test_only_auditors_and_administrators_read_the_audit_trail(audit_client: TestClient, role: Role, status: int) -> None:
    who = person("a" * 24, "staff@platform.example", role)
    app.dependency_overrides[get_current_principal] = lambda: who
    assert audit_client.get("/api/v1/audit/logs").status_code == status


def test_the_audit_api_has_no_way_to_change_records() -> None:
    methods = {m for route in audit_api.router.routes if isinstance(route, APIRoute) for m in route.methods}
    assert methods == {"GET"}


# --- trust review and separation of duties ----------------------------------------------------------------

@pytest.fixture
def world():
    state = World()
    yield state
    app.dependency_overrides.clear()


def test_trust_reviewer_reviews_but_cannot_administer(world: World) -> None:
    reviewer = person("7" * 24, "reviewer@platform.example", Role.TRUST_REVIEWER)
    org = world.as_(person("a" * 24, "alice@uni.example")).post(
        "/api/v1/organizations/applications", json=APPLICATION).json()["organizationId"]
    assert world.as_(reviewer).get("/api/v1/trust-review/organizations").status_code == 200
    decided = world.as_(reviewer).post(f"/api/v1/trust-review/organizations/{org}/decision", json={
        "decision": "APPROVE", "entityVerified": True, "entityEvidence": "Official list",
        "representativeVerified": True, "representativeEvidence": "Signed letter of authority", "note": "ok"})
    # STEP 5: the first approval is recorded; a second, different reviewer makes it verified.
    assert decided.status_code == 200 and decided.json()["status"] == "PENDING_MANUAL_REVIEW"
    second = person("6" * 24, "reviewer2@platform.example", Role.TRUST_REVIEWER)
    decided = world.as_(second).post(f"/api/v1/trust-review/organizations/{org}/decision", json={
        "decision": "APPROVE", "entityVerified": True, "entityEvidence": "Official list",
        "representativeVerified": True, "representativeEvidence": "Signed letter of authority", "note": "ok"})
    assert decided.status_code == 200 and decided.json()["status"] == "VERIFIED"
    assert ("ORGANIZATION_DECIDED", org) in world.events  # critical approvals are audited
    assert world.as_(reviewer).get("/api/v1/admin/users").status_code == 403
    assert world.as_(reviewer).post("/api/v1/admin/invitations", json={"email": "x@platform.example"}).status_code == 403


@pytest.mark.parametrize("role", sorted(PLATFORM_ROLES))
def test_platform_staff_cannot_apply_for_or_join_an_organization(world: World, role: Role) -> None:
    staff = person("8" * 24, "staff@uni.example", role)
    applied = world.as_(staff).post("/api/v1/organizations/applications", json=APPLICATION)
    assert applied.status_code == 403 and applied.json()["error"]["code"] == "ORGANIZATION_PERMISSION_DENIED"
    org = world.active_org()
    made = world.as_(person("a" * 24, "alice@uni.example")).post(
        f"/api/v1/organizations/{org}/invitations", json={"email": staff.username, "roles": ["ORG_ADMIN"]})
    assert made.status_code == 201
    joined = world.as_(staff).post("/api/v1/organization-invitations/accept",
                                   json={"invitationCode": made.json()["invitationCode"]})
    assert joined.status_code == 403
    assert world.as_(staff).get("/api/v1/organizations/mine").json() == []


# --- invitations carry the platform role ------------------------------------------------------------------

def _invite(database: MemoryDatabase, email: str, code: str, role: str | None) -> None:
    document = {"_id": sha256(code.encode()).hexdigest(), "email": email, "invitedBy": "x" * 24,
                "approvedBy": "y" * 24,  # STEP 5: a second administrator approved it
                "expiresAt": datetime.now(UTC) + timedelta(days=1), "usedAt": None, "createdAt": datetime.now(UTC)}
    if role is not None:
        document["role"] = role
    database[INVITATIONS_COLLECTION].insert_one(document)


@pytest.mark.parametrize(("stored", "expected"), [
    ("trust_reviewer", Role.TRUST_REVIEWER), ("platform_auditor", Role.PLATFORM_AUDITOR),
    ("admin", Role.ADMIN), (None, Role.ADMIN),  # an invitation from before P-02 means admin
])
def test_the_invitation_decides_the_platform_role(stored: str | None, expected: Role) -> None:
    world = RegistrationWorld(required=False)
    code = "c" * 32
    email = "invited@platform.example"
    _invite(world.database, email, code, stored)
    register_account(
        RegisterRequest(email=email, display_name="Invited", password="Long-Enough-Passphrase-2026!",
                        role="admin", invitation_code=code),
        settings=SimpleNamespace(environment="development", user_provider="mongodb"),
        users=world.users, hasher=Hasher(),
        manager=SimpleNamespace(database=world.database), audit_events=world.audit,
        verification=world.service, notifier=world.notifier, dispatcher=SimpleNamespace(submit=lambda *a, **k: None),
    )
    assert world.users.get_by_username(email).roles == (expected,)


def test_an_invitation_names_only_platform_roles() -> None:
    from app.api.v1.registration import InviteRequest

    assert InviteRequest(email="a@platform.example").role == "admin"
    assert InviteRequest(email="a@platform.example", role="platform_auditor").role == "platform_auditor"
    for wrong in ("holder", "issuer", "ORG_ADMIN", "root"):
        with pytest.raises(ValueError):
            InviteRequest(email="a@platform.example", role=wrong)


# --- dry-run mapping --------------------------------------------------------------------------------------

def test_mapping_flags_platform_accounts_in_organizations_and_writes_nothing() -> None:
    database = MemoryDatabase()
    database["users"].insert_one({"_id": "u-admin", "username": "a@p.example", "roles": ["admin"], "enabled": True})
    database["users"].insert_one({"_id": "u-mixed", "username": "m@p.example", "roles": ["admin"], "enabled": True})
    database["users"].insert_one({"_id": "u-holder", "username": "h@p.example", "roles": ["holder"], "enabled": True})
    database["organizations"].insert_one({"_id": "org1", "application": {"applicantUserId": "u-mixed"},
                                          "reviewerId": "u-mixed"})
    database["organization_memberships"].insert_one({"_id": "m1", "organizationId": "org1", "userId": "u-mixed"})
    database["organization_capabilities"].insert_one({"_id": "cap1", "organizationId": "org1", "decidedBy": "u-admin"})
    database["admin_invitations"].insert_one({"_id": "i1", "invitedBy": "u-admin"})
    before = {name: [dict(d) for d in database[name].find({})] for name in
              ("users", "organizations", "organization_memberships", "organization_capabilities", "admin_invitations")}

    mapping = build_mapping(database)

    assert mapping["dryRun"] is True and mapping["writes"] == 0 and mapping["platformAccounts"] == 2
    by_id = {a["userId"]: a for a in mapping["accounts"]}
    assert by_id["u-admin"]["flags"] == [] and by_id["u-admin"]["trustDecisions"] == 1
    assert by_id["u-admin"]["adminInvitationsSent"] == 1
    assert by_id["u-mixed"]["flags"] == ["PLATFORM_ACCOUNT_IN_ORGANIZATION", "DECIDED_OWN_ORGANIZATION"]
    assert "a@p.example" not in str(mapping) and "m@p.example" not in str(mapping)
    after = {name: [dict(d) for d in database[name].find({})] for name in before}
    assert after == before
