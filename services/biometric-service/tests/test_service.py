from datetime import UTC, datetime, timedelta

import jwt
import pytest

from app import tickets
from app.liveness import Failure
from app.service import CONSENT_SHA256, CONSENT_VERSION, BiometricError, BiometricService, Outcome, Purpose
from app.store import MemoryStore
from tests.fakes import FakeEngine, frame, frames_for, settings


class Clock:
    def __init__(self):
        self.now = datetime(2026, 12, 9, 12, tzinfo=UTC)

    def __call__(self):
        return self.now


@pytest.fixture
def env():
    store, clock = MemoryStore(), Clock()
    return BiometricService(settings(), store, FakeEngine(), now=clock), store, clock


def enroll(svc, user="u1", who=1):
    challenge = svc.create_challenge(user, Purpose.ENROLL, None)
    return svc.enroll(user, challenge["challengeId"], frames_for(challenge["steps"], who), CONSENT_VERSION, CONSENT_SHA256)


def verify(svc, user="u1", who=1, request_id="recovery-req-1"):
    challenge = svc.create_challenge(user, Purpose.RECOVERY, request_id)
    return svc.verify_for_recovery(user, challenge["challengeId"], frames_for(challenge["steps"], who))


def test_enrollment_stores_only_an_encrypted_template_and_a_consent_record(env):
    svc, store, _ = env
    assert enroll(svc).outcome is Outcome.ENROLLED
    saved = store.enrollments["u1"]
    assert set(saved) == {"_id", "template", "templateVersion", "modelId", "consentVersion", "consentSha256", "enrolledAt", "lastUsedAt"}
    assert store.consents[-1]["action"] == "GRANTED" and store.consents[-1]["sha256"] == CONSENT_SHA256
    assert svc.status("u1")["enrolled"] is True


def test_enrollment_needs_the_current_consent_text(env):
    svc, _, _ = env
    challenge = svc.create_challenge("u1", Purpose.ENROLL, None)
    with pytest.raises(BiometricError) as error:
        svc.enroll("u1", challenge["challengeId"], frames_for(challenge["steps"]), CONSENT_VERSION, "0" * 64)
    assert error.value.code == "CONSENT_REQUIRED"


def test_failed_liveness_enrolls_nothing(env):
    svc, store, _ = env
    challenge = svc.create_challenge("u1", Purpose.ENROLL, None)
    still = [frame("CENTRE") for _ in challenge["steps"]]
    result = svc.enroll("u1", challenge["challengeId"], still, CONSENT_VERSION, CONSENT_SHA256)
    assert result.outcome is Outcome.LIVENESS_FAILED and result.failure is Failure.POSE_MISMATCH
    assert "u1" not in store.enrollments and store.consents == []


def test_a_different_person_in_the_movement_frames_is_refused(env):
    svc, _, _ = env
    challenge = svc.create_challenge("u1", Purpose.ENROLL, None)
    frames = frames_for(challenge["steps"], who=1)
    frames[2] = frame(challenge["steps"][2], who=2)
    result = svc.enroll("u1", challenge["challengeId"], frames, CONSENT_VERSION, CONSENT_SHA256)
    assert result.failure is Failure.FACE_CHANGED


def test_same_person_matches_and_gets_a_bound_single_purpose_ticket(env):
    svc, _, clock = env
    enroll(svc)
    result = verify(svc)
    assert result.outcome is Outcome.MATCH and result.score_bucket == "HIGH"
    claims = jwt.decode(result.ticket, "t" * 40, algorithms=["HS256"], audience=tickets.AUDIENCE, issuer=tickets.ISSUER,
                        options={"verify_exp": False, "verify_nbf": False, "verify_iat": False})
    assert claims["sub"] == "u1" and claims["rid"] == "recovery-req-1" and claims["purpose"] == tickets.PURPOSE
    assert claims["exp"] - claims["iat"] == 600


def test_another_person_does_not_match_and_gets_no_ticket(env):
    svc, _, _ = env
    enroll(svc, who=1)
    result = verify(svc, who=2)
    assert result.outcome is Outcome.NO_MATCH and result.ticket is None and result.score_bucket == "BELOW"


def test_challenges_are_single_use_owned_and_expire(env):
    svc, _, clock = env
    enroll(svc)
    challenge = svc.create_challenge("u1", Purpose.RECOVERY, "recovery-req-1")
    frames = frames_for(challenge["steps"])
    with pytest.raises(BiometricError, match="expired"):
        svc.verify_for_recovery("u2", challenge["challengeId"], frames)  # someone else's challenge
    svc.verify_for_recovery("u1", challenge["challengeId"], frames)
    with pytest.raises(BiometricError):
        svc.verify_for_recovery("u1", challenge["challengeId"], frames)  # replay
    late = svc.create_challenge("u1", Purpose.RECOVERY, "recovery-req-1")
    clock.now += timedelta(seconds=91)
    with pytest.raises(BiometricError):
        svc.verify_for_recovery("u1", late["challengeId"], frames_for(late["steps"]))


def test_an_enrollment_challenge_cannot_be_used_for_recovery(env):
    svc, _, _ = env
    enroll(svc)
    challenge = svc.create_challenge("u1", Purpose.ENROLL, None)
    with pytest.raises(BiometricError):
        svc.verify_for_recovery("u1", challenge["challengeId"], frames_for(challenge["steps"]))


def test_recovery_needs_an_enrolled_face_and_a_request(env):
    svc, _, _ = env
    with pytest.raises(BiometricError) as error:
        svc.create_challenge("u1", Purpose.RECOVERY, "recovery-req-1")
    assert error.value.code == "NOT_ENROLLED"
    enroll(svc)
    with pytest.raises(BiometricError):
        svc.create_challenge("u1", Purpose.RECOVERY, None)


def test_attempt_limits_per_request_and_per_day(env):
    svc, _, clock = env
    enroll(svc)
    for _ in range(5):
        verify(svc, who=2)
    with pytest.raises(BiometricError) as error:
        svc.create_challenge("u1", Purpose.RECOVERY, "recovery-req-1")
    assert error.value.code == "RATE_LIMITED" and error.value.status == 429
    for _ in range(5):
        verify(svc, who=2, request_id="recovery-req-2")
    with pytest.raises(BiometricError):
        svc.create_challenge("u1", Purpose.RECOVERY, "recovery-req-3")  # 10 per day
    clock.now += timedelta(days=1, seconds=1)
    assert verify(svc, request_id="recovery-req-3").outcome is Outcome.MATCH


def test_enrollment_attempts_are_limited(env):
    svc, _, _ = env
    for _ in range(5):
        challenge = svc.create_challenge("u1", Purpose.ENROLL, None)
        svc.enroll("u1", challenge["challengeId"], [frame("CENTRE")] * 4, CONSENT_VERSION, CONSENT_SHA256)
    with pytest.raises(BiometricError):
        svc.create_challenge("u1", Purpose.ENROLL, None)


def test_withdrawal_deletes_the_template_at_once(env):
    svc, store, _ = env
    enroll(svc)
    assert svc.withdraw("u1") is True
    assert "u1" not in store.enrollments and store.consents[-1]["action"] == "WITHDRAWN"
    with pytest.raises(BiometricError):
        svc.create_challenge("u1", Purpose.RECOVERY, "recovery-req-1")


def test_unused_templates_are_purged_after_the_retention_period(env):
    svc, store, clock = env
    enroll(svc, user="old")
    clock.now += timedelta(days=700)
    enroll(svc, user="recent")
    clock.now += timedelta(days=31)
    assert svc.purge_unused() == 1
    assert set(store.enrollments) == {"recent"} and store.consents[-1]["action"] == "EXPIRED"


def test_a_tampered_template_fails_closed(env):
    svc, store, _ = env
    enroll(svc)
    store.enrollments["u1"]["template"] = store.enrollments["u1"]["template"][:-6] + "AAAAAA"
    with pytest.raises(BiometricError) as error:
        verify(svc)
    assert error.value.code == "TEMPLATE_UNREADABLE"


def test_unreadable_frames_fail_without_crashing(env):
    svc, _, _ = env
    challenge = svc.create_challenge("u1", Purpose.ENROLL, None)
    result = svc.enroll("u1", challenge["challengeId"], ["not base64!"] * 4, CONSENT_VERSION, CONSENT_SHA256)
    assert result.failure is Failure.UNREADABLE_IMAGE
