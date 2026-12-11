"""STEP 6: the Trust Registry can no longer be written by hand as a back door.

- With dual control on (always in production-like environments), registering or changing a trust record by hand
  needs a second administrator's one-time approval for exactly that target.
- No hand-written record can claim to come from organization verification, and a record that the organization
  lifecycle owns cannot be changed by hand at all (change the organization instead).
- Lowering trust (suspend, revoke) stays possible for one administrator.
"""

from collections.abc import Iterator
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from app.api.v1.dependencies import (
    get_current_principal,
    get_dual_control_service,
    get_step_up_service,
    get_step_up_settings,
    get_trust_registry_service,
)
from app.application.services.dual_control_service import TRUST_REGISTRY_DIRECT_WRITE, DualControlService
from app.application.services.governance_trust_bridge import GOVERNANCE_SOURCE
from app.application.services.step_up_service import StepUpService
from app.application.services.trust_registry_service import TrustRegistryService
from app.config.step_up_settings import StepUpSettings
from app.domain.permissions import Role
from app.domain.trust_registry import TrustRole, TrustStatus
from app.infrastructure.persistence.memory_db import MemoryDatabase
from app.infrastructure.persistence.trust_registry_repository import InMemoryTrustRegistryRepository
from app.main import app
from tests.unit.test_organization_authorization import person

ADMIN_A = person("4a" * 12, "admin-a@platform.example", Role.ADMIN)
ADMIN_B = person("4b" * 12, "admin-b@platform.example", Role.ADMIN)
DID = "did:web:hand-registered.example"
BODY = {"issuerDid": DID, "organizationName": "Hand Registered", "permittedCredentialTypes": ["VerifiableCredential"],
        "validDays": 30}


class Registry:
    def __init__(self, *, dual_control: bool) -> None:
        settings = StepUpSettings(environment="test", required=False, dual_control_required=dual_control,
                                  token_secret="s" * 40, factor_key=b"f" * 32)
        self.registry = TrustRegistryService(InMemoryTrustRegistryRepository())
        self.dual = DualControlService(operations=MemoryDatabase()["dual_control_operations"],
                                       clock=lambda: datetime.now(UTC))
        step_up = StepUpService(factors=None, tokens=None, settings=settings, issuer="t",
                                clock=lambda: datetime.now(UTC))
        app.dependency_overrides.update({
            get_current_principal: lambda: ADMIN_A, get_step_up_service: lambda: step_up,
            get_step_up_settings: lambda: settings, get_dual_control_service: lambda: self.dual,
            get_trust_registry_service: lambda: self.registry,
        })
        self.client = TestClient(app, raise_server_exceptions=False)

    def approval(self, target: str, *, approver=ADMIN_B, kind: str = TRUST_REGISTRY_DIRECT_WRITE) -> dict[str, str]:
        operation = self.dual.request(operation_type=kind, target=target, reason="break-glass test",
                                      requested_by=ADMIN_A.id)
        _, token = self.dual.approve(operation.operation_id, approved_by=approver.id)
        return {"X-Dual-Control-Operation": operation.operation_id, "X-Dual-Control-Token": token}

    def governance_record(self) -> str:
        now = datetime.now(UTC)
        return self.registry.register_trusted_issuer(
            actor_id="bridge", issuer_did="did:web:verified-org.example", organization_name="Verified Org",
            roles=(TrustRole.ISSUER,), permitted_credential_types=("VerifiableCredential",), valid_from=now,
            valid_until=now + timedelta(days=30), trust_source=GOVERNANCE_SOURCE,
            audit_metadata={"organizationId": "org_1"}).id


@pytest.fixture
def strict() -> Iterator[Registry]:
    state = Registry(dual_control=True)
    yield state
    app.dependency_overrides.clear()


@pytest.fixture
def relaxed() -> Iterator[Registry]:
    state = Registry(dual_control=False)
    yield state
    app.dependency_overrides.clear()


def test_one_admin_cannot_register_an_issuer_by_hand(strict: Registry) -> None:
    assert strict.client.post("/api/v1/trust-registry/issuers", json=BODY).status_code == 403
    assert strict.registry.get_trust_record(DID) is None


def test_a_second_admins_approval_for_that_issuer_allows_it_once(strict: Registry) -> None:
    headers = strict.approval(DID)
    made = strict.client.post("/api/v1/trust-registry/issuers", json=BODY, headers=headers)
    assert made.status_code == 201, made.text
    assert made.json()["auditMetadata"]["breakGlass"] is True
    again = strict.client.post("/api/v1/trust-registry/issuers", json={**BODY, "issuerDid": DID + "-2"},
                               headers=headers)
    assert again.status_code == 403  # single use, and bound to the approved target


def test_an_approval_for_another_target_or_operation_does_not_count(strict: Registry) -> None:
    other = strict.approval("did:web:someone-else.example")
    assert strict.client.post("/api/v1/trust-registry/issuers", json=BODY, headers=other).status_code == 403
    wrong_kind = strict.approval(DID, kind="KEY_COMPROMISE")
    assert strict.client.post("/api/v1/trust-registry/issuers", json=BODY, headers=wrong_kind).status_code == 403


def test_nobody_can_approve_their_own_break_glass_request(strict: Registry) -> None:
    from app.application.services.dual_control_service import DualControlError

    with pytest.raises(DualControlError):
        strict.approval(DID, approver=ADMIN_A)


def test_a_hand_written_record_cannot_claim_to_come_from_organization_verification(relaxed: Registry) -> None:
    for source in (GOVERNANCE_SOURCE, "organization_governance "):
        refused = relaxed.client.post("/api/v1/trust-registry/issuers", json={**BODY, "trustSource": source})
        assert refused.status_code == 403
    assert relaxed.registry.get_trust_record(DID) is None


def test_a_governance_record_cannot_be_changed_by_hand(relaxed: Registry) -> None:
    record = relaxed.governance_record()
    widened = relaxed.client.put(f"/api/v1/trust-registry/issuers/{record}",
                                 json={"permittedCredentialTypes": ["VerifiableCredential", "MedicalLicense"]})
    assert widened.status_code == 409
    stored = relaxed.registry.get_trust_record_by_id(record)
    assert stored.permitted_credential_types == ("VerifiableCredential",)


def test_lowering_trust_stays_a_single_admin_action(strict: Registry) -> None:
    record = strict.governance_record()
    suspended = strict.client.post(f"/api/v1/trust-registry/issuers/{record}/suspend",
                                   json={"reason": "incident under investigation"})
    assert suspended.status_code == 200, suspended.text
    assert strict.registry.get_trust_record_by_id(record).trust_status == TrustStatus.SUSPENDED


def test_hand_updates_also_need_the_second_admin(strict: Registry) -> None:
    made = strict.client.post("/api/v1/trust-registry/issuers", json=BODY, headers=strict.approval(DID))
    record = made.json()["id"]
    body = {"permittedCredentialTypes": ["VerifiableCredential", "MedicalLicense"]}
    assert strict.client.put(f"/api/v1/trust-registry/issuers/{record}", json=body).status_code == 403
    changed = strict.client.put(f"/api/v1/trust-registry/issuers/{record}", json=body, headers=strict.approval(record))
    assert changed.status_code == 200, changed.text


def test_production_settings_turn_dual_control_on() -> None:
    import base64

    from app.config.step_up_settings import load_step_up_settings

    production = load_step_up_settings({"IDENTITY_ENVIRONMENT": "production", "IDENTITY_STEP_UP_SECRET": "p" * 40,
                                        "IDENTITY_MFA_FACTOR_KEY_BASE64": base64.b64encode(b"k" * 32).decode()})
    assert production.dual_control_required is True
