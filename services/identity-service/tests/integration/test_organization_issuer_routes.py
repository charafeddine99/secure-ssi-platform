"""Issuer operations under organization enforcement, through the HTTP routes (offline).

The university's approved issuer DID is the synthetic did:web:issuer.example (the one the test signer holds);
the company's is did:web:foreign-issuer.example. Members act only for their own organization's DID; the global
issuer account role grants nothing while enforcement is on, and legacy mode keeps the earlier behaviour.
"""

import json
import uuid
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.api.v1.dependencies import (
    get_clock,
    get_credential_repository,
    get_credential_revocation_service,
    get_current_principal,
    get_status_list_service,
)
from app.api.v1.org_scope import get_organization_enforcement
from app.api.v1.organizations import get_organization_service
from app.application.services.organization_service import CAPABILITIES, MEMBERSHIPS, ORGANIZATIONS
from app.domain.auth import AuthenticatedPrincipal
from app.main import app
from tests.integration.test_credential_revocation_api import CREDENTIAL_ID, NOW, RevocationRuntime
from tests.unit.test_organization_authorization import ALICE, BOB, CAROL, DAVE, LEGACY_ISSUER, REVIEWER, Platform, person

UNSIGNED = json.loads((Path(__file__).parents[1] / "fixtures" / "unsigned-university-affiliation.vc.json")
                      .read_text(encoding="utf-8"))


def fresh() -> dict[str, Any]:
    """The fixture credential under a new id: signed credentials persist in the offline store."""
    return {"credential": {**UNSIGNED, "id": f"urn:uuid:{uuid.uuid4()}"}}


UNI_DID, CORP_DID = "did:web:issuer.example", "did:web:foreign-issuer.example"
OFFER = {"credentialConfigurationIds": ["UniversityAffiliationCredential"], "ttlSeconds": 600,
         "subjectData": {"degree": "Master of Science", "affiliation": "student", "programCode": "SYN-CS-2026",
                         "graduationYear": 2026}}
OUTSIDER = person("4" * 24, "outsider@example.test")


class Enforced:
    def __init__(self) -> None:
        self.platform = Platform()
        self.uni = self.platform.org(ALICE, "Uni", issuer_did=UNI_DID)
        self.corp = self.platform.org(CAROL, "Corp", issuer_did=CORP_DID)
        self.platform.join(ALICE, self.uni, BOB, ["ISSUER_OPERATOR"])
        self.platform.join(CAROL, self.corp, DAVE, ["ISSUER_MANAGER"])
        self.who: AuthenticatedPrincipal = BOB
        self.enforced = True
        self.revocation = RevocationRuntime()
        app.dependency_overrides.update({
            get_organization_service: lambda: self.platform.service,
            get_organization_enforcement: lambda: self.enforced,
            get_current_principal: lambda: self.who,
            get_clock: lambda: (lambda: NOW),
            get_credential_revocation_service: lambda: self.revocation.service,
            get_status_list_service: lambda: self.revocation.status_list_service,
            # Own store, so the result does not depend on what earlier tests left in the app.
            get_credential_repository: lambda: self.revocation.credential_repository,
        })
        self.client = TestClient(app, raise_server_exceptions=False)

    def as_(self, principal: AuthenticatedPrincipal) -> TestClient:
        self.who = principal
        return self.client

    def set_org(self, org: str, status: str) -> None:
        self.platform.db[ORGANIZATIONS].update_one({"_id": org}, {"$set": {"status": status}})

    def set_capability(self, org: str, status: str) -> None:
        self.platform.db[CAPABILITIES].update_one({"organizationId": org, "type": "ISSUER"}, {"$set": {"status": status}})


@pytest.fixture
def world() -> Iterator[Enforced]:
    state = Enforced()
    yield state
    app.dependency_overrides.clear()


def code(response: Any) -> str:
    return response.json().get("error", {}).get("code", "")


# ------------------------------------------------------------------ issuing (sign, offers, lists)
def test_member_with_an_active_issuer_capability_signs_for_the_organization(world: Enforced) -> None:
    signed = world.as_(BOB).post("/api/v1/credentials/sign", json=fresh())
    assert signed.status_code == 201, signed.text
    assert signed.json()["credential"]["issuer"] == UNI_DID


def test_another_organization_cannot_sign_under_this_did(world: Enforced) -> None:
    refused = world.as_(DAVE).post("/api/v1/credentials/sign", json=fresh())
    assert refused.status_code == 403  # Corp acts as did:web:foreign-issuer.example only


@pytest.mark.parametrize("who", ["outsider", "legacy issuer", "org admin", "platform admin"])
def test_without_an_issuing_membership_nothing_is_signed_or_offered(world: Enforced, who: str) -> None:
    principal = {"outsider": OUTSIDER, "legacy issuer": LEGACY_ISSUER, "org admin": ALICE, "platform admin": REVIEWER}[who]
    for path, body in (("/api/v1/credentials/sign", {"credential": UNSIGNED}), ("/api/v1/oid4vci/offers", OFFER)):
        response = world.as_(principal).post(path, json=body)
        assert response.status_code == 403, (who, path, response.text)
        assert code(response) == "ORGANIZATION_PERMISSION_DENIED"


@pytest.mark.parametrize("status", ["SUBMITTED", "REJECTED", "SUSPENDED", "REVOKED"])
def test_an_organization_that_is_not_active_issues_nothing(world: Enforced, status: str) -> None:
    world.set_org(world.uni, status)
    for path, body in (("/api/v1/credentials/sign", {"credential": UNSIGNED}), ("/api/v1/oid4vci/offers", OFFER)):
        response = world.as_(BOB).post(path, json=body)
        assert response.status_code == 409 and code(response) == "ORGANIZATION_STATE_CONFLICT", (status, path)


@pytest.mark.parametrize("status", ["PENDING", "SUSPENDED", "REVOKED", "REJECTED"])
def test_without_an_active_issuer_capability_nothing_is_issued(world: Enforced, status: str) -> None:
    world.set_capability(world.uni, status)
    assert world.as_(BOB).post("/api/v1/credentials/sign", json=fresh()).status_code == 409


def test_a_removed_member_is_refused_on_the_next_request(world: Enforced) -> None:
    assert world.as_(BOB).post("/api/v1/oid4vci/offers", json=OFFER).status_code == 201
    world.platform.db[MEMBERSHIPS].update_one({"userId": BOB.id, "organizationId": world.uni},
                                              {"$set": {"status": "REMOVED"}})
    assert world.as_(BOB).post("/api/v1/oid4vci/offers", json=OFFER).status_code == 403


def test_offers_are_made_and_listed_per_organization(world: Enforced) -> None:
    made = world.as_(BOB).post("/api/v1/oid4vci/offers", json=OFFER)
    assert made.status_code == 201, made.text
    offer_id = made.json()["offerId"]
    listed = world.as_(BOB).get("/api/v1/oid4vci/offers?as_issuer=true").json()
    assert offer_id in {offer["offerId"] for offer in listed}
    assert world.as_(BOB).get(f"/api/v1/oid4vci/offers/{offer_id}").status_code == 200
    # Another organization's issuer neither lists nor reads it.
    world.platform.db[CAPABILITIES].update_one({"organizationId": world.corp, "type": "ISSUER"},
                                               {"$set": {"details.issuerDid": "did:web:corp-only.example"}})
    corp_list = world.as_(DAVE).get("/api/v1/oid4vci/offers?as_issuer=true").json()
    assert offer_id not in {offer["offerId"] for offer in corp_list}
    assert world.as_(DAVE).get(f"/api/v1/oid4vci/offers/{offer_id}").status_code == 404
    assert world.as_(OUTSIDER).get(f"/api/v1/oid4vci/offers/{offer_id}").status_code == 404


def test_issued_list_and_reissuance_queue_need_the_organization(world: Enforced) -> None:
    for path in ("/api/v1/credentials/issued", "/api/v1/reissuance-requests/issuer"):
        assert world.as_(BOB).get(path).status_code == 200, path
        assert world.as_(OUTSIDER).get(path).status_code == 403, path
        assert world.as_(LEGACY_ISSUER).get(path).status_code == 403, path
    for action in ("approve", "reject"):  # deciding a reissuance request acts for the organization too
        assert world.as_(LEGACY_ISSUER).post(f"/api/v1/reissuance-requests/req_{'x' * 20}/{action}").status_code == 403


# ------------------------------------------------------------------ choosing among several organizations
def test_a_person_in_two_issuing_organizations_chooses_and_is_checked(world: Enforced) -> None:
    world.platform.join(CAROL, world.corp, BOB, ["ISSUER_OPERATOR"])
    unchosen = world.as_(BOB).post("/api/v1/credentials/sign", json=fresh())
    assert unchosen.status_code == 409 and "choose" in unchosen.json()["error"]["message"]
    chosen = world.as_(BOB).post(f"/api/v1/credentials/sign?organizationId={world.uni}", json=fresh())
    assert chosen.status_code == 201, chosen.text
    # Acting for the company, the university's DID is not theirs to sign under.
    wrong = world.as_(BOB).post(f"/api/v1/credentials/sign?organizationId={world.corp}",
                                json=fresh())
    assert wrong.status_code == 403


def test_selecting_an_organization_one_does_not_belong_to_is_404(world: Enforced) -> None:
    response = world.as_(BOB).post(f"/api/v1/oid4vci/offers?organizationId={world.corp}", json=OFFER)
    assert response.status_code == 404 and code(response) == "ORGANIZATION_NOT_FOUND"
    assert world.as_(BOB).post("/api/v1/oid4vci/offers?organizationId=not-an-id", json=OFFER).status_code == 422


# ------------------------------------------------------------------ revocation and history
def test_only_a_member_allowed_to_revoke_revokes_the_organizations_credential(world: Enforced) -> None:
    reason = {"reason": "Issued in error"}
    # An issuer operator may issue but not revoke.
    assert world.as_(BOB).post(f"/api/v1/credentials/{CREDENTIAL_ID}/revoke", json=reason).status_code == 403
    # The company's manager may revoke, but only the company's credentials.
    assert world.as_(DAVE).post(f"/api/v1/credentials/{CREDENTIAL_ID}/revoke", json=reason).status_code == 403
    manager = person("5" * 24, "manager@uni.example")
    world.platform.join(ALICE, world.uni, manager, ["ISSUER_MANAGER"])
    revoked = world.as_(manager).post(f"/api/v1/credentials/{CREDENTIAL_ID}/revoke", json=reason)
    assert revoked.status_code == 200 and revoked.json()["status"] == "REVOKED", revoked.text
    other = world.as_(DAVE).post("/api/v1/credentials/urn:uuid:other-issuer-cred-999/revoke", json=reason)
    assert other.status_code == 200, other.text  # foreign-issuer.example is the company's DID


def test_revocation_refused_for_suspended_organizations_and_global_roles(world: Enforced) -> None:
    reason = {"reason": "Issued in error"}
    world.set_org(world.corp, "SUSPENDED")
    assert world.as_(DAVE).post("/api/v1/credentials/urn:uuid:other-issuer-cred-999/revoke", json=reason).status_code == 409
    assert world.as_(LEGACY_ISSUER).post(f"/api/v1/credentials/{CREDENTIAL_ID}/revoke", json=reason).status_code == 403
    assert world.as_(REVIEWER).post(f"/api/v1/credentials/{CREDENTIAL_ID}/revoke", json=reason).status_code == 403


def test_history_is_for_the_issuing_organization_and_platform_operations(world: Enforced) -> None:
    manager = person("5" * 24, "manager@uni.example")
    world.platform.join(ALICE, world.uni, manager, ["ISSUER_MANAGER"])
    assert world.as_(manager).get(f"/api/v1/credentials/{CREDENTIAL_ID}/history").status_code == 200
    assert world.as_(DAVE).get(f"/api/v1/credentials/{CREDENTIAL_ID}/history").status_code == 403
    assert world.as_(OUTSIDER).get(f"/api/v1/credentials/{CREDENTIAL_ID}/history").status_code == 403
    assert world.as_(REVIEWER).get(f"/api/v1/credentials/{CREDENTIAL_ID}/history").status_code == 200


# ------------------------------------------------------------------ legacy mode unchanged
def test_legacy_mode_keeps_the_account_scope(world: Enforced) -> None:
    world.enforced = False
    legacy = AuthenticatedPrincipal(**{**LEGACY_ISSUER.__dict__, "issuer_did": UNI_DID})
    assert world.as_(legacy).post("/api/v1/credentials/sign", json=fresh()).status_code == 201
    assert world.as_(LEGACY_ISSUER).post("/api/v1/credentials/sign", json=fresh()).status_code == 403  # other DID
    # A personal account that only holds an organization role has no global issuer permission there.
    assert world.as_(BOB).post("/api/v1/credentials/sign", json=fresh()).status_code == 403
