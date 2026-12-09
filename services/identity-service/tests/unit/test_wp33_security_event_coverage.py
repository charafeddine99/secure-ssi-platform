"""WP-33: account-security, organization and key-state audit events reach security intelligence."""

import re
from datetime import UTC, datetime
from pathlib import Path

import pytest

from app.application.services.security_event_forwarder import EVENT_MAP, to_security_event
from app.domain.persistence import AuditEventType

KEY = b"k" * 32
NOW = datetime(2026, 12, 9, 12, 0, tzinfo=UTC)
TAXONOMY = Path(__file__).resolve().parents[3] / "fraud-service" / "app" / "intelligence" / "taxonomy.py"

# Bookkeeping that carries no security signal of its own (successful routine steps, previews, reconciler
# housekeeping). Listed so a new audit type must be either mapped or consciously left here.
NOT_FORWARDED = {
    "VC_VERIFIED", "TOKEN_ISSUED", "STATUS_CHECKED", "PRESENTATION_SUBMITTED",
    "PRESENTATION_CONSENT_REQUESTED", "PRESENTATION_CONSENT_APPROVED", "CONSENT_GRANTED", "WALLET_CREATED",
    "CHALLENGE_ISSUED", "CHALLENGE_CONSUMED", "PRESENTATION_RECONCILED", "MANAGED_KEY_REQUESTED",
    "PROVIDER_KEY_CREATED", "MANAGED_KEY_ACTIVATED", "KEY_ROTATION_REQUESTED", "SUCCESSOR_KEY_CREATED",
    "MANAGED_KEY_RESUMED", "KEY_DESTRUCTION_CANCELLED", "KEY_RECONCILIATION_CLAIMED",
    "KEY_RECONCILIATION_COMPLETED", "WALLET_RESTORE_PREVIEWED", "EMAIL_VERIFICATION_SENT", "EMAIL_VERIFIED",
}


def _fraud_types() -> set[str]:
    if not TAXONOMY.exists():
        pytest.skip("fraud-service source is not mounted next to identity-service")
    source = TAXONOMY.read_text(encoding="utf-8")
    body = source[source.index("EVENT_TYPES"):source.index("REQUIRED_DOMAINS")]
    return {name.replace("__", ".") for name in re.findall(r"^\s+([a-z0-9_]+)=\(", body, re.M)}


def audit(event_type, **fields):
    return {"_id": "a" * 24, "eventType": event_type, "subjectId": "subject-raw", "actorId": "user-raw",
            "correlationId": None, "metadata": {}, "createdAt": NOW, "chainSeq": 1, **fields}


def test_every_audit_type_is_forwarded_or_consciously_left_out():
    every = {member.value for member in AuditEventType}
    assert every - set(EVENT_MAP) - NOT_FORWARDED == set()
    assert not NOT_FORWARDED & set(EVENT_MAP)


def test_every_forwarded_type_is_known_to_the_fraud_service():
    assert set(EVENT_MAP.values()) <= _fraud_types()


@pytest.mark.parametrize("audit_type, expected", [
    ("PASSWORD_RESET_COMPLETED", "auth.password_reset.completed"),
    ("AUTHENTICATOR_UNBOUND", "auth.authenticator.unbound"),
    ("LOGIN_THROTTLED", "auth.login.throttled"),
    ("CAPABILITY_DECIDED", "capability.decided"),
    ("MANAGED_KEY_REVOKED", "key.revoked"),
])
def test_new_types_map(audit_type, expected):
    assert to_security_event(audit(audit_type), key=KEY, origin="SYNTHETIC_TEST")["event_type"] == expected


def test_reset_and_passkey_removal_share_one_actor_so_acc_01_can_correlate():
    reset = to_security_event(audit("PASSWORD_RESET_COMPLETED", subjectId="u1", actorId="u1"), key=KEY, origin="OPERATIONAL")
    unbound = to_security_event(audit("AUTHENTICATOR_UNBOUND", subjectId="u1", actorId="u1",
                                      metadata={"method": "webauthn"}), key=KEY, origin="OPERATIONAL")
    assert reset["actor_ref"] == unbound["actor_ref"] and reset["actor_ref"].startswith("actor:")
    assert unbound["attributes"] == {"action": "webauthn"}


def test_throttled_sign_in_names_the_account_like_a_failed_one():
    failed = to_security_event(audit("LOGIN_FAILURE", subjectId="alice", actorId=None), key=KEY, origin="OPERATIONAL")
    throttled = to_security_event(audit("LOGIN_THROTTLED", subjectId="alice", actorId=None), key=KEY, origin="OPERATIONAL")
    assert failed["actor_ref"] == throttled["actor_ref"] and throttled["resource_ref"] is None


def test_organization_scope_comes_only_from_audit_metadata_and_must_look_like_an_id():
    tagged = to_security_event(audit("MEMBERSHIP_CHANGED", metadata={"organizationId": "org_abc12345"}),
                               key=KEY, origin="OPERATIONAL")
    assert tagged["organization_ref"] == "org:org_abc12345"
    for bad in ("org with spaces", "x", "a" * 200, 42, None):
        event = to_security_event(audit("MEMBERSHIP_CHANGED", metadata={"organizationId": bad}),
                                  key=KEY, origin="OPERATIONAL")
        assert event["organization_ref"] is None
    assert to_security_event(audit("LOGIN_FAILURE"), key=KEY, origin="OPERATIONAL")["organization_ref"] is None


def test_decision_text_passes_only_when_code_shaped():
    ok = to_security_event(audit("ORGANIZATION_DECIDED", metadata={"decision": "APPROVE"}), key=KEY, origin="OPERATIONAL")
    free = to_security_event(audit("ORGANIZATION_DECIDED", metadata={"decision": "approve because <b>x</b>"}),
                             key=KEY, origin="OPERATIONAL")
    assert ok["attributes"] == {"action": "APPROVE"} and free["attributes"] == {}
