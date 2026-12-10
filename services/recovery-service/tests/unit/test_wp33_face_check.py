"""Face check for recovery: a matching-face ticket only removes the extra wait; it never approves or blocks anything."""

from dataclasses import replace
from datetime import timedelta
from secrets import token_urlsafe

import jwt
import pytest

from app.application.services.recovery_service import (
    FACE_TICKET_AUDIENCE,
    FACE_TICKET_ISSUER,
    FACE_TICKET_PURPOSE,
)
from app.core.config import RecoveryConfigurationError, load_settings
from app.domain.recovery import (
    FaceCheckStatus,
    RecoveryAuditEventType,
    RecoveryAuthorizationError,
    RecoveryReason,
    RecoveryState,
    RecoveryStateError,
    RecoveryValidationError,
    policy_hash,
)
from app.infrastructure.persistence.mappers import request_from_document, request_to_document
from tests.support import OWNER, WALLET_ID, build_runtime, enroll_guardian

SECRET = "f" * 48
EXTRA = 3 * 24 * 3600
TIME_LOCK = 600


def runtime_with_face(face_required: bool = True, secret: str = SECRET):
    runtime = build_runtime()
    runtime.service._settings = replace(runtime.service._settings, biometric_result_secret=secret)
    runtime.service.put_policy(
        runtime.owner,
        wallet_id=WALLET_ID,
        minimum_approvals=2,
        maximum_guardians=3,
        approval_window_seconds=300,
        time_lock_seconds=TIME_LOCK,
        recovery_expiration_seconds=1200,
        maximum_attempts=3,
        cooldown_seconds=0,
        allow_cancellation=True,
        face_check_required=face_required,
    )
    ids = tuple(enroll_guardian(runtime, p, i).guardian_id for i, p in enumerate(runtime.guardians[:3], start=1))
    return runtime, ids


def ticket(runtime, request_id, **overrides):
    now = int(runtime.clock().timestamp())
    claims = {
        "iss": FACE_TICKET_ISSUER, "aud": FACE_TICKET_AUDIENCE, "sub": OWNER, "rid": request_id,
        "purpose": FACE_TICKET_PURPOSE, "result": "MATCH", "score": "HIGH", "jti": token_urlsafe(24),
        "iat": now, "nbf": now, "exp": now + 600,
    }
    claims.update(overrides)
    secret = claims.pop("_secret", SECRET)
    return jwt.encode({k: v for k, v in claims.items() if v is not None}, secret, algorithm="HS256")


def start(runtime):
    return runtime.service.create_request(runtime.owner, wallet_id=WALLET_ID, reason=RecoveryReason.DEVICE_LOSS)


def approve_all(runtime, ids, request):
    for index in range(2):
        runtime.service.approve(runtime.guardians[index], request.request_id, guardian_id=ids[index], challenge=request.challenge.value)
    return runtime.service.reconcile_request(runtime.admin, request.request_id)


def test_required_face_check_extends_the_wait_and_the_expiry():
    runtime, ids = runtime_with_face()
    request = start(runtime)
    assert request.face_check.status is FaceCheckStatus.PENDING
    assert request.session.expires_at == runtime.clock() + timedelta(seconds=1200 + EXTRA)
    waiting = approve_all(runtime, ids, request)
    assert waiting.session.state is RecoveryState.WAITING_TIMELOCK
    assert waiting.session.executable_after == runtime.clock() + timedelta(seconds=TIME_LOCK + EXTRA)


def test_without_a_face_check_guardians_still_recover_after_the_longer_wait():
    runtime, ids = runtime_with_face()
    request = start(runtime)
    approve_all(runtime, ids, request)
    runtime.clock.advance(seconds=TIME_LOCK)
    runtime.service.reconcile_due()
    assert runtime.repository.get_request(request.request_id).session.state is RecoveryState.WAITING_TIMELOCK
    runtime.clock.advance(seconds=EXTRA)
    runtime.service.reconcile_due()
    assert runtime.repository.get_request(request.request_id).session.state is RecoveryState.COMPLETED


def test_matching_face_before_quorum_keeps_the_policy_time_lock():
    runtime, ids = runtime_with_face()
    request = start(runtime)
    passed = runtime.service.accept_face_check(runtime.owner, request.request_id, ticket(runtime, request.request_id))
    assert passed.face_check.status is FaceCheckStatus.PASSED and passed.session.state is RecoveryState.PENDING_APPROVALS
    waiting = approve_all(runtime, ids, request)
    assert waiting.session.executable_after == runtime.clock() + timedelta(seconds=TIME_LOCK)


def test_matching_face_during_the_wait_shortens_it_back_to_the_policy_time_lock():
    runtime, ids = runtime_with_face()
    request = start(runtime)
    waiting = approve_all(runtime, ids, request)
    started = waiting.session.time_lock_started_at
    runtime.clock.advance(seconds=60)
    passed = runtime.service.accept_face_check(runtime.owner, request.request_id, ticket(runtime, request.request_id))
    assert passed.session.executable_after == started + timedelta(seconds=TIME_LOCK)
    runtime.clock.advance(seconds=TIME_LOCK)
    runtime.service.reconcile_due()
    assert runtime.repository.get_request(request.request_id).session.state is RecoveryState.COMPLETED
    events = [e.event_type for e in runtime.repository.list_audit_events(request.request_id)]
    assert RecoveryAuditEventType.RECOVERY_FACE_CHECK_PASSED in events


def test_a_face_check_never_approves_on_its_own():
    runtime, _ = runtime_with_face()
    request = start(runtime)
    passed = runtime.service.accept_face_check(runtime.owner, request.request_id, ticket(runtime, request.request_id))
    assert passed.session.state is RecoveryState.PENDING_APPROVALS and passed.session.quorum.approvals == 0


@pytest.mark.parametrize(
    "overrides",
    [
        {"sub": "usr_someone_else"},
        {"rid": "recovery_0000000000000099"},
        {"purpose": "login"},
        {"result": "NO_MATCH"},
        {"aud": "secure-ssi-identity"},
        {"iss": "attacker"},
        {"_secret": "x" * 48},
        {"exp": 1},
        {"jti": None},
    ],
)
def test_invalid_tickets_change_nothing(overrides):
    runtime, _ = runtime_with_face()
    request = start(runtime)
    with pytest.raises(RecoveryAuthorizationError):
        runtime.service.accept_face_check(runtime.owner, request.request_id, ticket(runtime, request.request_id, **overrides))
    events = [e.event_type for e in runtime.repository.list_audit_events(request.request_id)]
    assert RecoveryAuditEventType.RECOVERY_FACE_CHECK_REJECTED in events
    stored = runtime.repository.get_request(request.request_id)
    assert stored.face_check.status is FaceCheckStatus.PENDING and stored.version == request.version


def test_a_ticket_cannot_be_used_twice():
    runtime, _ = runtime_with_face()
    first = start(runtime)
    token = ticket(runtime, first.request_id)
    runtime.service.accept_face_check(runtime.owner, first.request_id, token)
    with pytest.raises(RecoveryStateError):
        runtime.service.accept_face_check(runtime.owner, first.request_id, token)


def test_another_user_cannot_submit_for_the_owner():
    runtime, _ = runtime_with_face()
    request = start(runtime)
    from app.domain.recovery import RecoveryNotFoundError

    with pytest.raises(RecoveryNotFoundError):
        runtime.service.accept_face_check(runtime.guardians[0], request.request_id, ticket(runtime, request.request_id))


def test_no_face_check_is_accepted_when_the_policy_does_not_ask_for_one():
    runtime, ids = runtime_with_face(face_required=False)
    request = start(runtime)
    assert request.face_check.status is FaceCheckStatus.NOT_REQUIRED
    assert approve_all(runtime, ids, request).session.executable_after == runtime.clock() + timedelta(seconds=TIME_LOCK)
    with pytest.raises(RecoveryStateError):
        runtime.service.accept_face_check(runtime.owner, request.request_id, ticket(runtime, request.request_id))


def test_turning_face_check_off_is_a_delayed_weakening_change():
    runtime, _ = runtime_with_face()
    runtime.service._settings = replace(runtime.service._settings, guardian_change_delay_seconds=86400)
    changed = runtime.service.put_policy(
        runtime.owner, wallet_id=WALLET_ID, minimum_approvals=2, maximum_guardians=3, approval_window_seconds=300,
        time_lock_seconds=TIME_LOCK, recovery_expiration_seconds=1200, maximum_attempts=3, cooldown_seconds=0,
        allow_cancellation=True, face_check_required=False,
    )
    assert changed.face_check_required is True and changed.pending_change["faceCheckRequired"] is False


def test_older_clients_leave_the_setting_unchanged():
    runtime, _ = runtime_with_face()
    kept = runtime.service.put_policy(
        runtime.owner, wallet_id=WALLET_ID, minimum_approvals=2, maximum_guardians=3, approval_window_seconds=300,
        time_lock_seconds=TIME_LOCK, recovery_expiration_seconds=1200, maximum_attempts=3, cooldown_seconds=0,
        allow_cancellation=True,
    )
    assert kept.face_check_required is True and kept.pending_change is None


def test_face_check_cannot_be_required_where_the_server_cannot_check_faces():
    with pytest.raises(RecoveryValidationError, match="not available"):
        runtime_with_face(secret="")


def test_guardians_approve_knowing_the_face_rule_and_old_hashes_are_unchanged():
    with_face, _ = runtime_with_face()
    request = start(with_face)
    plain = replace(request, policy=replace(request.policy, face_check_required=False))
    assert policy_hash(request) != policy_hash(plain)


def test_face_check_state_survives_storage_and_old_documents_need_none():
    runtime, _ = runtime_with_face()
    created = start(runtime)
    passed = runtime.service.accept_face_check(runtime.owner, created.request_id, ticket(runtime, created.request_id))
    restored = request_from_document(request_to_document(passed))
    assert restored.face_check == passed.face_check and restored.policy.face_check_required is True
    legacy = request_to_document(passed)
    del legacy["faceCheck"]
    del legacy["policy"]["faceCheckRequired"]
    old = request_from_document(legacy)
    assert old.face_check.status is FaceCheckStatus.NOT_REQUIRED and old.policy.face_check_required is False


def test_extra_wait_and_secret_settings_are_bounded():
    base = load_settings({})
    with pytest.raises(RecoveryConfigurationError):
        replace(base, face_unverified_extra_seconds=60)
    with pytest.raises(RecoveryConfigurationError):
        replace(base, biometric_result_secret="short")
    assert load_settings({"BIOMETRIC_RESULT_SECRET": SECRET}).face_check_available
    assert not base.face_check_available
