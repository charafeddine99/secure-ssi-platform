"""TASK 25: a QR request is bound to the first wallet that answers it, and the verifier can cancel it.

This is binding, not proximity: nothing here measures where the wallet is, and no location or biometric data
is collected. The other relay defences stay as they were: unguessable session id, nonce and client_id in the
proof, single use, short expiry.
"""

from __future__ import annotations

from typing import Any, cast

import pytest

from app.application.services.oid4vp_service import Oid4vpService
from app.domain.oid4vp import SessionAlreadyConsumedError, VerificationSessionStatus
from app.infrastructure.persistence.oid4vp_repository import MongoVerificationSessionRepository
from tests.support.fake_mongo import FakeCollection
from tests.unit.test_consent_and_privacy import (
    DummyStatusListService,
    DummyVerifierPresentationService,
    FakeAuditRepository,
    _create_sample_session,
)

FIRST = "did:key:z6MkFirstWallet"
SECOND = "did:key:z6MkSecondWallet"


def service_with(session_id: str) -> Oid4vpService:
    repo = MongoVerificationSessionRepository(cast(Any, FakeCollection(unique_fields=("sessionId",))))
    repo.add(_create_sample_session(session_id))
    return Oid4vpService(session_repository=repo, credential_repository=None,  # type: ignore[arg-type]
                         audit_repository=FakeAuditRepository(),  # type: ignore[arg-type]
                         verifier_presentation_service=DummyVerifierPresentationService(),  # type: ignore[arg-type]
                         status_list_service=DummyStatusListService())  # type: ignore[arg-type]


def approve(service: Oid4vpService, session_id: str, holder: str):
    return service.record_consent(session_id=session_id, holder_did=holder, action="APPROVE",
                                  approved_credentials=["urn:uuid:cred-1"], approved_claims={"affiliation": "x"})


def test_a_second_wallet_cannot_take_over_an_answered_request() -> None:
    sid = "session_task25_binding_00001"
    service = service_with(sid)
    approve(service, sid, FIRST)
    with pytest.raises(SessionAlreadyConsumedError, match="another wallet"):
        approve(service, sid, SECOND)
    assert service.get_session(sid).consent_decision.holder_did == FIRST


def test_a_second_wallet_cannot_cancel_it_either_but_the_first_can_change_its_mind() -> None:
    sid = "session_task25_binding_00002"
    service = service_with(sid)
    approve(service, sid, FIRST)
    with pytest.raises(SessionAlreadyConsumedError):
        service.record_consent(session_id=sid, holder_did=SECOND, action="REJECT")
    approve(service, sid, FIRST)  # same wallet, answered again before presenting
    updated, _ = service.record_consent(session_id=sid, holder_did=FIRST, action="REJECT")
    assert updated.status == VerificationSessionStatus.REJECTED


def test_a_cancelled_request_takes_no_answer() -> None:
    sid = "session_task25_binding_00003"
    service = service_with(sid)
    service.reject_session(sid, reason="Cancelled by the verifier", actor_id="verifier")
    with pytest.raises(SessionAlreadyConsumedError):
        approve(service, sid, FIRST)


def test_the_cancel_route_belongs_to_the_owning_verifier() -> None:
    import inspect

    from app.api.v1 import oid4vp

    source = inspect.getsource(oid4vp.cancel_verification_session)
    assert "get_session_for_owner" in source and "verifier_scope" in source
