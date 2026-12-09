import pytest
from fastapi.testclient import TestClient

from app import api
from app.auth import Caller, current_user
from app.main import build_app
from app.service import CONSENT_SHA256, CONSENT_VERSION
from app.store import MemoryStore
from tests.fakes import FakeEngine, frames_for, settings


def client_for(**overrides):
    app = build_app(settings(**overrides), engine=FakeEngine(), store=MemoryStore())
    app.dependency_overrides[current_user] = lambda: Caller("u1", "Bearer x")
    return TestClient(app)


def test_disabled_server_says_so_and_stores_nothing():
    app = build_app(settings(enabled=False), engine=FakeEngine(), store=MemoryStore())
    app.dependency_overrides[current_user] = lambda: Caller("u1", "Bearer x")
    client = TestClient(app)
    response = client.get("/api/v1/biometric/status")
    assert response.status_code == 503 and response.json()["code"] == "BIOMETRIC_DISABLED"
    assert client.get("/health").json()["biometric"] == "DISABLED"


def test_missing_model_makes_the_feature_unavailable_not_degraded(tmp_path):
    app = build_app(settings(model_dir=str(tmp_path)), store=MemoryStore())
    client = TestClient(app)
    assert client.get("/health").json()["reason"] == "MODEL_INTEGRITY_FAILED"
    assert client.get("/api/v1/biometric/consent").json()["code"] == "MODEL_INTEGRITY_FAILED"


def test_unauthenticated_calls_are_refused():
    app = build_app(settings(), engine=FakeEngine(), store=MemoryStore())
    assert TestClient(app).get("/api/v1/biometric/status").status_code == 401


def test_full_enrollment_and_recovery_check_over_http():
    client = client_for()
    consent = client.get("/api/v1/biometric/consent").json()
    assert consent["version"] == CONSENT_VERSION and set(consent["text"]) == {"tr", "en"}
    challenge = client.post("/api/v1/biometric/challenges", json={"purpose": "ENROLL"}).json()
    response = client.post("/api/v1/biometric/enrollment", json={
        "challengeId": challenge["challengeId"], "frames": frames_for(challenge["steps"]),
        "consentVersion": CONSENT_VERSION, "consentSha256": CONSENT_SHA256})
    assert response.json()["outcome"] == "ENROLLED" and response.headers["cache-control"] == "no-store"
    challenge = client.post("/api/v1/biometric/challenges", json={"purpose": "RECOVERY", "recoveryRequestId": "recovery-req-1"}).json()
    response = client.post("/api/v1/biometric/verifications", json={"challengeId": challenge["challengeId"], "frames": frames_for(challenge["steps"])})
    assert response.json()["outcome"] == "MATCH" and response.json()["ticket"]
    assert client.delete("/api/v1/biometric/enrollment").status_code == 204
    assert client.get("/api/v1/biometric/status").json()["enrolled"] is False


def test_enrollment_spends_a_step_up_token(monkeypatch):
    client = client_for(step_up_required=True)
    seen = {}

    async def fake_spend(request, caller, token, *, action):
        seen.update(token=token, action=action)
        from fastapi import HTTPException
        if token != "good":
            raise HTTPException(403, "Fresh authentication is required.")

    monkeypatch.setattr(api, "spend_step_up", fake_spend)
    challenge = client.post("/api/v1/biometric/challenges", json={"purpose": "ENROLL"}).json()
    body = {"challengeId": challenge["challengeId"], "frames": frames_for(challenge["steps"]),
            "consentVersion": CONSENT_VERSION, "consentSha256": CONSENT_SHA256}
    assert client.post("/api/v1/biometric/enrollment", json=body).status_code == 403
    assert client.post("/api/v1/biometric/enrollment", json=body, headers={"X-Step-Up-Token": "good"}).status_code == 200
    assert seen == {"token": "good", "action": "biometric.enroll"}


@pytest.mark.parametrize("body", [
    {"purpose": "ENROLL", "extra": 1},
    {"purpose": "OTHER"},
    {"purpose": "RECOVERY", "recoveryRequestId": "../../etc"},
])
def test_strict_request_shapes(body):
    assert client_for().post("/api/v1/biometric/challenges", json=body).status_code == 422


def test_too_many_or_too_large_frames_are_refused():
    client = client_for()
    assert client.post("/api/v1/biometric/verifications", json={"challengeId": "abcdefgh12", "frames": ["A" * 200] * 5}).status_code == 422
    assert client.post("/api/v1/biometric/verifications", json={"challengeId": "abcdefgh12", "frames": ["A" * 170_000]}).status_code == 422


def test_retention_purge_runs_at_start():
    from datetime import UTC, datetime, timedelta

    store = MemoryStore()
    store.save_enrollment({"_id": "stale", "enrolledAt": datetime.now(UTC) - timedelta(days=800), "lastUsedAt": None})
    app = build_app(settings(), engine=FakeEngine(), store=store)
    with TestClient(app):
        pass
    assert "stale" not in store.enrollments
