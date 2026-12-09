"""WP-33: account-security, organization and key-state events, tenant scope and the new rules."""

from datetime import timedelta

import pytest
from pydantic import ValidationError

from app.intelligence.rules import RULES, RULESET_VERSION
from app.intelligence.schema import SecurityEvent
from app.intelligence.taxonomy import EVENT_TYPES, REQUIRED_DOMAINS
from tests.test_wp31_intelligence import NOW, event, store  # noqa: F401  (fixture)

NEW_TYPES = {
    "auth.login.throttled", "auth.login.unverified_email", "auth.token.rejected", "auth.password.changed",
    "auth.password_reset.requested", "auth.password_reset.completed", "auth.authenticator.bound",
    "auth.authenticator.unbound", "presentation.reconciliation_failed", "wallet.locked", "wallet.disabled",
    "key.creation_failed", "key.suspended", "key.revoked", "key.destruction_scheduled", "key.reconciliation_failed",
    "organization.applied", "organization.decided", "membership.invited", "membership.joined",
    "membership.changed", "capability.requested", "capability.decided", "backup.expired",
}


def test_new_event_types_are_known_and_categorised():
    assert NEW_TYPES <= set(EVENT_TYPES)
    assert {EVENT_TYPES[t].category for t in NEW_TYPES if t.startswith(("organization.", "membership.", "capability."))} == {"organization"}


def test_new_domains_name_known_types():
    for domain in ("Account security changes", "Organizations and memberships"):
        _, types = REQUIRED_DOMAINS[domain]
        assert set(types) <= set(EVENT_TYPES)


def test_organization_ref_is_accepted_only_in_reference_shape():
    accepted = event(1, "capability.decided", organization_ref="org:3f2a9c1e-0b7d-4e55-9a10-7c1d2e3f4a5b")
    assert accepted["organization_ref"].startswith("org:")
    for bad in ("3f2a9c1e", "org:<script>", "org:" + "a" * 81):
        with pytest.raises(ValidationError):
            event(2, "capability.decided", organization_ref=bad)


def test_unknown_fields_are_still_refused():
    with pytest.raises(ValidationError):
        SecurityEvent.model_validate({**event(3), "organization_id": "raw-id"})


def test_ruleset_version_moved_with_the_new_rules():
    ids = {rule.rule_id for rule in RULES}
    assert {"AUTH-04", "ACC-01"} <= ids
    assert RULESET_VERSION == "ssi-rules-1.2"


def test_passkey_removed_after_password_reset_opens_a_suspected_takeover(store):  # noqa: F811
    actor = "actor:" + "a" * 40
    store.ingest(event(10, "auth.password_reset.completed", at=NOW - timedelta(hours=2), actor_ref=actor), NOW)
    store.ingest(event(11, "auth.authenticator.unbound", actor_ref=actor), NOW)
    incidents = store.incident_rows("SYNTHETIC_TEST", 10)
    assert [i["rule_id"] for i in incidents] == ["ACC-01"]
    assert incidents[0]["detection_state"] == "SUSPECTED_ATTACK"


def test_passkey_removal_without_a_reset_opens_nothing(store):  # noqa: F811
    store.ingest(event(20, "auth.authenticator.unbound", actor_ref="actor:" + "b" * 40), NOW)
    assert store.incident_rows("SYNTHETIC_TEST", 10) == []


def test_reset_older_than_a_day_does_not_count(store):  # noqa: F811
    actor = "actor:" + "c" * 40
    store.ingest(event(30, "auth.password_reset.completed", at=NOW - timedelta(hours=30), actor_ref=actor), NOW)
    store.ingest(event(31, "auth.authenticator.unbound", actor_ref=actor), NOW)
    assert store.incident_rows("SYNTHETIC_TEST", 10) == []


def test_repeated_throttling_opens_auth_04_once(store):  # noqa: F811
    actor = "actor:" + "d" * 40
    for n in range(5):
        store.ingest(event(40 + n, "auth.login.throttled", at=NOW - timedelta(minutes=5 - n), actor_ref=actor), NOW)
    incidents = store.incident_rows("SYNTHETIC_TEST", 10)
    assert [i["rule_id"] for i in incidents] == ["AUTH-04"]
    assert incidents[0]["signal_count"] == 3
