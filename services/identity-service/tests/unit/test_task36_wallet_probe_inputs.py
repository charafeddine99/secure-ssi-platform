"""TASK 36 (ZAP): empty or oversized wallet ids get "not found" and an audit record, never a 500."""

import pytest

from app.application.services.holder_wallet_service import INVALID_WALLET_REFERENCE
from app.domain.holder_wallet import HolderWalletNotFoundError
from app.domain.persistence import AuditEventType
from tests.unit.test_holder_wallet_services import _services


@pytest.mark.parametrize("wallet_id", ["", "   ", "w" * 201])
def test_unusable_wallet_id_is_rejected_and_audited_under_a_placeholder(wallet_id: str) -> None:
    wallet_service, _, audit, _, _ = _services()

    with pytest.raises(HolderWalletNotFoundError):
        wallet_service.require_owned_active(
            wallet_id,
            owner_user_id="usr_local_holder",
            correlation_id="probe-1",
        )

    rejected = [
        event for event in audit.list_recent()
        if event.event_type == AuditEventType.HOLDER_OWNERSHIP_REJECTED
    ]
    assert len(rejected) == 1
    assert rejected[0].subject_id == INVALID_WALLET_REFERENCE
    assert rejected[0].actor_id == "usr_local_holder"


def test_ordinary_unknown_wallet_keeps_its_id_as_subject() -> None:
    wallet_service, _, audit, _, _ = _services()

    with pytest.raises(HolderWalletNotFoundError):
        wallet_service.require_owned_active(
            "wallet_unknown_0001",
            owner_user_id="usr_local_holder",
            correlation_id="probe-2",
        )

    rejected = [
        event for event in audit.list_recent()
        if event.event_type == AuditEventType.HOLDER_OWNERSHIP_REJECTED
    ]
    assert [event.subject_id for event in rejected] == ["wallet_unknown_0001"]
