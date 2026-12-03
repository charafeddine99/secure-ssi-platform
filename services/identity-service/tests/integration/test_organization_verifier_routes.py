"""Verifier operations under organization enforcement, through the HTTP routes (offline).

OID4VP requests and presentation challenges belong to the organization: every member allowed to verify sees
them, nobody else does. The global verifier account role grants nothing while enforcement is on; personal
holder features are unaffected; legacy mode keeps the per-account behaviour.
"""

from collections.abc import Iterator
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.api.v1.dependencies import get_current_principal
from app.api.v1.org_scope import get_organization_enforcement
from app.api.v1.organizations import get_organization_service
from app.application.services.organization_service import CAPABILITIES, MEMBERSHIPS, ORGANIZATIONS
from app.domain.auth import AuthenticatedPrincipal
from app.domain.permissions import Role, permissions_for_roles
from app.main import app
from tests.unit.test_organization_authorization import ALICE, BOB, CAROL, DAVE, REVIEWER, Platform, person

REQUEST = {"purpose": "Check a diploma", "requestedCredentialTypes": ["QualifiedElectronicAttestationCredential"],
           "requestedFields": ["Sertifika Sahibi", "Unvan"], "ttlSeconds": 600}
CHALLENGE = {"domain": "verify.uni.example", "audience": "https://verify.uni.example", "lifetimeSeconds": 300}
OUTSIDER = person("4" * 24, "outsider@example.test")
COLLEAGUE = person("6" * 24, "colleague@uni.example")
UNI_ISSUER = person("7" * 24, "issuer-staff@uni.example")
LEGACY_VERIFIER = AuthenticatedPrincipal(id="8" * 24, username="legacy-verifier@example.test",
                                         display_name="legacy", roles=(Role.VERIFIER,),
                                         permissions=permissions_for_roles((Role.VERIFIER,)),
                                         authentication_source="test", session_id="s-legacy-verifier")


class Enforced:
    def __init__(self) -> None:
        self.platform = Platform()
        self.uni = self.platform.org(ALICE, "Uni", issuer_did="did:web:uni.example", client_id="verify.uni.example")
        self.corp = self.platform.org(CAROL, "Corp", client_id="verify.corp.example")
        self.platform.join(ALICE, self.uni, BOB, ["VERIFIER_OPERATOR"])
        self.platform.join(ALICE, self.uni, COLLEAGUE, ["VERIFIER_MANAGER"])
        self.platform.join(ALICE, self.uni, UNI_ISSUER, ["ISSUER_MANAGER"])
        self.platform.join(CAROL, self.corp, DAVE, ["VERIFIER_MANAGER"])
        self.who: AuthenticatedPrincipal = BOB
        self.enforced = True
        app.dependency_overrides.update({
            get_organization_service: lambda: self.platform.service,
            get_organization_enforcement: lambda: self.enforced,
            get_current_principal: lambda: self.who,
        })
        self.client = TestClient(app, raise_server_exceptions=False)

    def as_(self, principal: AuthenticatedPrincipal) -> TestClient:
        self.who = principal
        return self.client


@pytest.fixture
def world() -> Iterator[Enforced]:
    state = Enforced()
    yield state
    app.dependency_overrides.clear()


def code(response: Any) -> str:
    return response.json().get("error", {}).get("code", "")


def session_ids(response: Any) -> set[str]:
    assert response.status_code == 200, response.text
    return {item["sessionId"] for item in response.json()["items"]}


# ------------------------------------------------------------------ OID4VP requests
def test_requests_belong_to_the_organization(world: Enforced) -> None:
    made = world.as_(BOB).post("/api/v1/oid4vp/requests", json=REQUEST)
    assert made.status_code == 201, made.text
    session = made.json()["sessionId"]
    # A colleague allowed to verify sees and reads it; the other organization does not.
    assert session in session_ids(world.as_(COLLEAGUE).get("/api/v1/oid4vp/requests"))
    assert world.as_(COLLEAGUE).get(f"/api/v1/oid4vp/requests/{session}").status_code == 200
    assert session not in session_ids(world.as_(DAVE).get("/api/v1/oid4vp/requests"))
    assert world.as_(DAVE).get(f"/api/v1/oid4vp/requests/{session}").status_code == 404


@pytest.mark.parametrize("who", ["outsider", "legacy verifier", "issuer staff", "org admin", "platform admin"])
def test_without_a_verifying_membership_nothing_is_requested_or_read(world: Enforced, who: str) -> None:
    principal = {"outsider": OUTSIDER, "legacy verifier": LEGACY_VERIFIER, "issuer staff": UNI_ISSUER,
                 "org admin": ALICE, "platform admin": REVIEWER}[who]
    for method, path, body in (("post", "/api/v1/oid4vp/requests", REQUEST), ("get", "/api/v1/oid4vp/requests", None),
                               ("post", "/api/v1/presentation-challenges", CHALLENGE)):
        response = getattr(world.as_(principal), method)(path, **({"json": body} if body else {}))
        assert response.status_code == 403, (who, path, response.text)
        assert code(response) == "ORGANIZATION_PERMISSION_DENIED"


@pytest.mark.parametrize("status", ["SUBMITTED", "REJECTED", "SUSPENDED", "REVOKED"])
def test_an_organization_that_is_not_active_verifies_nothing(world: Enforced, status: str) -> None:
    world.platform.db[ORGANIZATIONS].update_one({"_id": world.uni}, {"$set": {"status": status}})
    response = world.as_(BOB).post("/api/v1/oid4vp/requests", json=REQUEST)
    assert response.status_code == 409 and code(response) == "ORGANIZATION_STATE_CONFLICT"


@pytest.mark.parametrize("status", ["SUSPENDED", "REVOKED"])
def test_without_an_active_verifier_capability_nothing_is_verified(world: Enforced, status: str) -> None:
    world.platform.db[CAPABILITIES].update_one({"organizationId": world.uni, "type": "VERIFIER"},
                                               {"$set": {"status": status}})
    assert world.as_(BOB).post("/api/v1/oid4vp/requests", json=REQUEST).status_code == 409
    assert world.as_(BOB).post("/api/v1/presentation-challenges", json=CHALLENGE).status_code == 409


def test_a_removed_verifier_loses_the_organizations_requests(world: Enforced) -> None:
    session = world.as_(BOB).post("/api/v1/oid4vp/requests", json=REQUEST).json()["sessionId"]
    world.platform.db[MEMBERSHIPS].update_one({"userId": BOB.id, "organizationId": world.uni},
                                              {"$set": {"status": "REMOVED"}})
    assert world.as_(BOB).get(f"/api/v1/oid4vp/requests/{session}").status_code == 403


def test_a_verifier_in_two_organizations_chooses_and_sees_each_separately(world: Enforced) -> None:
    world.platform.join(CAROL, world.corp, BOB, ["VERIFIER_OPERATOR"])
    unchosen = world.as_(BOB).post("/api/v1/oid4vp/requests", json=REQUEST)
    assert unchosen.status_code == 409 and "choose" in unchosen.json()["error"]["message"]
    for_corp = world.as_(BOB).post(f"/api/v1/oid4vp/requests?organizationId={world.corp}", json=REQUEST)
    assert for_corp.status_code == 201, for_corp.text
    session = for_corp.json()["sessionId"]
    assert session in session_ids(world.as_(DAVE).get("/api/v1/oid4vp/requests"))
    assert session not in session_ids(world.as_(BOB).get(f"/api/v1/oid4vp/requests?organizationId={world.uni}"))
    assert world.as_(BOB).get(f"/api/v1/oid4vp/requests/{session}?organizationId={world.uni}").status_code == 404


def test_choosing_someone_elses_organization_is_404(world: Enforced) -> None:
    response = world.as_(DAVE).get(f"/api/v1/oid4vp/requests?organizationId={world.uni}")
    assert response.status_code == 404 and code(response) == "ORGANIZATION_NOT_FOUND"


# ------------------------------------------------------------------ challenges and presentation verification
def test_challenges_belong_to_the_organization(world: Enforced) -> None:
    made = world.as_(BOB).post("/api/v1/presentation-challenges", json=CHALLENGE)
    assert made.status_code == 201, made.text
    challenge = made.json()["challengeId"]
    assert world.as_(COLLEAGUE).get(f"/api/v1/presentation-challenges/{challenge}").status_code == 200
    assert world.as_(DAVE).get(f"/api/v1/presentation-challenges/{challenge}").status_code == 404
    assert world.as_(OUTSIDER).get(f"/api/v1/presentation-challenges/{challenge}").status_code == 404


def test_presentation_verification_needs_the_organization(world: Enforced) -> None:
    body = {"presentation": {"id": "urn:uuid:no-such-presentation"}, "expectedChallenge": "c" * 32,
            "expectedDomain": "verify.uni.example"}
    for principal in (OUTSIDER, LEGACY_VERIFIER, UNI_ISSUER):
        assert world.as_(principal).post("/api/v1/presentations/verify", json=body).status_code == 403
    world.platform.db[ORGANIZATIONS].update_one({"_id": world.uni}, {"$set": {"status": "SUSPENDED"}})
    assert world.as_(BOB).post("/api/v1/presentations/verify", json=body).status_code == 409


# ------------------------------------------------------------------ personal features and legacy mode
def test_personal_holder_features_do_not_need_an_organization(world: Enforced) -> None:
    holder = person("9" * 24, "holder@example.test")
    assert world.as_(holder).get("/api/v1/oid4vci/offers").status_code == 200
    assert world.as_(holder).get("/api/v1/organizations/mine").status_code == 200


def test_legacy_mode_keeps_the_account_scope(world: Enforced) -> None:
    world.enforced = False
    made = world.as_(LEGACY_VERIFIER).post("/api/v1/oid4vp/requests", json=REQUEST)
    assert made.status_code == 201, made.text
    assert made.json()["sessionId"] in session_ids(world.as_(LEGACY_VERIFIER).get("/api/v1/oid4vp/requests"))
    # An organization role alone carries no global verifier permission in legacy mode.
    assert world.as_(BOB).post("/api/v1/oid4vp/requests", json=REQUEST).status_code == 403
