"""WP-33: admins drill down from an incident or a chart to the source events, read-only."""

from datetime import timedelta

from app.core import security
from app.main import app
from tests.test_wp31_intelligence import NOW, admin, client, event, store  # noqa: F401  (fixtures)

BASE = "/api/v1/fraud/intel"


def _fill(store):  # noqa: F811
    actor = "actor:" + "a" * 40
    for n in range(6):
        store.ingest(event(n, "auth.login.failure", at=NOW - timedelta(minutes=6 - n), actor_ref=actor), NOW)
    store.ingest(event(50, "capability.decided", organization_ref="org:org_abc12345"), NOW)
    store.ingest(event(51, "capability.decided", organization_ref="org:org_other999"), NOW)
    store.ingest(event(52, "auth.login.failure", at=NOW - timedelta(hours=30)), NOW)


def test_events_list_is_filtered_bounded_and_described(store, client, admin):  # noqa: F811
    _fill(store)
    answer = client.get(f"{BASE}/events", params={"origin": "SYNTHETIC_TEST", "hours": 24, "event_type": "auth.login.failure"})
    assert answer.status_code == 200, answer.text
    body = answer.json()
    assert len(body["items"]) == 6 and body["truncated"] is False  # the 30-hour-old event is outside the window
    first = body["items"][0]
    assert first["category"] == "authentication" and first["severity"] == "LOW"
    assert "_id" not in first and "ingested_at" in first


def test_events_filter_by_server_derived_organization(store, client, admin):  # noqa: F811
    _fill(store)
    body = client.get(f"{BASE}/events", params={"origin": "SYNTHETIC_TEST", "organization_ref": "org:org_abc12345"}).json()
    assert [item["event_id"] for item in body["items"]] == ["event:00000050"]


def test_events_refuse_unknown_types_and_pattern_filters(store, client, admin):  # noqa: F811
    assert client.get(f"{BASE}/events", params={"event_type": "auth.*"}).status_code == 422
    assert client.get(f"{BASE}/events", params={"organization_ref": {"$ne": "x"}.__repr__()}).status_code == 422
    assert client.get(f"{BASE}/events", params={"limit": 1000}).status_code == 422
    assert client.get(f"{BASE}/events", params={"hours": 10_000}).status_code == 422


def test_limit_reports_truncation(store, client, admin):  # noqa: F811
    _fill(store)
    body = client.get(f"{BASE}/events", params={"origin": "SYNTHETIC_TEST", "limit": 3}).json()
    assert len(body["items"]) == 3 and body["truncated"] is True


def test_incident_detail_lists_its_source_events(store, client, admin):  # noqa: F811
    _fill(store)
    incident = store.incident_rows("SYNTHETIC_TEST", 10)[0]
    answer = client.get(f"{BASE}/incidents/{incident['_id']}")
    assert answer.status_code == 200, answer.text
    body = answer.json()
    assert body["rule_id"] == "AUTH-01" and body["events_expired"] == 0
    assert {item["event_id"] for item in body["events"]} == set(incident["event_refs"])
    assert "dedupe_key" not in body


def test_unknown_incident_is_404(store, client, admin):  # noqa: F811
    assert client.get(f"{BASE}/incidents/inc_missing").status_code == 404


def test_reads_need_an_admin(store, client):  # noqa: F811
    app.dependency_overrides.pop(security.require_admin, None)
    assert client.get(f"{BASE}/events").status_code in (401, 403)
    assert client.get(f"{BASE}/incidents/inc_x").status_code in (401, 403)


def test_store_outage_is_503_not_empty(client, admin):  # noqa: F811
    from app.intelligence.store import runtime
    runtime.use(None)
    assert client.get(f"{BASE}/events").status_code == 503
