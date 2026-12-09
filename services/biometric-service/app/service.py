"""Enrollment, recovery verification and consent withdrawal."""

from __future__ import annotations

import base64
import binascii
import hashlib
import secrets
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from typing import Any, Callable, Protocol

import numpy as np

from app import tickets
from app.config import CONSENT_VERSION, Settings
from app.crypto import TemplateIntegrityError, open_sealed, seal
from app.liveness import Failure, Observation, Pose, Thresholds, new_steps, same_person, verify_sequence
from app.models import MODEL_ID
from app.store import BiometricStore

CHALLENGE_TTL = timedelta(seconds=90)
MAX_ENROLLMENTS_PER_DAY = 5
MAX_VERIFICATIONS_PER_DAY = 10
MAX_VERIFICATIONS_PER_REQUEST = 5
TEMPLATE_VERSION = 1

CONSENT_TEXT = {
    "tr": (
        "Hesap kurtarma için yüz doğrulaması (açık rıza). Bu özelliği açarsanız kameranızdan alınan birkaç kare "
        "sunucuya gönderilir; yüzünüzden bir yüz şablonu (128 sayıdan oluşan, görüntüye geri çevrilemeyen bir ölçüm) "
        "çıkarılır ve şifrelenerek saklanır. Kareler kaydedilmez, işlendikten hemen sonra silinir. Şablon yalnızca "
        "bu cüzdan için başlatılan bir hesap kurtarma talebinde, talebi yapanın siz olduğunuzu doğrulamak için "
        "kullanılır; başka bir amaçla kullanılmaz ve kimseyle paylaşılmaz. Yüz doğrulaması tek başına hiçbir işlemi "
        "onaylamaz: koruyucu onayları her zaman gerekir. Rıza vermek isteğe bağlıdır; vermezseniz veya geri "
        "alırsanız kurtarma yine koruyucularınızla yapılır, yalnızca bekleme süresi uzar. Rızanızı istediğiniz an "
        "Güvenlik ayarlarından geri alabilirsiniz; şablon o anda silinir. İki yıl kullanılmayan şablonlar "
        "kendiliğinden silinir. Bu veri, 6698 sayılı KVKK'nın 6. maddesi kapsamında özel nitelikli kişisel veridir."
    ),
    "en": (
        "Face check for account recovery (explicit consent). If you turn this on, a few frames from your camera are "
        "sent to the server; a face template (128 numbers that cannot be turned back into a picture) is computed and "
        "stored encrypted. The frames are not kept: they are deleted as soon as they are processed. The template is "
        "used only to check that you are the person behind a recovery request for this wallet; it is not used for "
        "anything else and is not shared. A face check never approves anything by itself: guardian approvals are "
        "always required. Consent is optional; without it, or after you withdraw it, recovery still works through "
        "your guardians, with a longer waiting period. You can withdraw consent at any time in Security settings; "
        "the template is deleted at once. Templates unused for two years are deleted automatically. This is special "
        "category personal data under Article 6 of the Turkish Personal Data Protection Law No. 6698 (KVKK)."
    ),
}
CONSENT_SHA256 = hashlib.sha256((CONSENT_VERSION + CONSENT_TEXT["tr"] + CONSENT_TEXT["en"]).encode()).hexdigest()


class Purpose(StrEnum):
    ENROLL = "ENROLL"
    RECOVERY = "RECOVERY"


class Outcome(StrEnum):
    ENROLLED = "ENROLLED"
    MATCH = "MATCH"
    NO_MATCH = "NO_MATCH"
    LIVENESS_FAILED = "LIVENESS_FAILED"


class BiometricError(Exception):
    status = 400
    code = "BIOMETRIC_ERROR"

    def __init__(self, message: str, code: str | None = None, status: int | None = None) -> None:
        super().__init__(message)
        self.code = code or self.code
        self.status = status or self.status


class FrameAnalyser(Protocol):
    def analyse(self, data: bytes) -> Any: ...


@dataclass(frozen=True)
class CheckResult:
    outcome: Outcome
    failure: Failure | None = None
    step: int | None = None
    ticket: str | None = None
    score_bucket: str | None = None


def score_bucket(score: float, threshold: float) -> str:
    """Audit-safe: never the raw similarity."""
    if score >= threshold + 0.15:
        return "HIGH"
    if score >= threshold:
        return "PASS"
    return "BELOW"


class BiometricService:
    def __init__(
        self,
        settings: Settings,
        store: BiometricStore,
        engine: FrameAnalyser,
        now: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self._settings = settings
        self._store = store
        self._engine = engine
        self._now = now
        self._thresholds = Thresholds(
            turn=settings.turn_threshold, centre=settings.centre_threshold, pitch=settings.pitch_threshold
        )

    # -- reads ---------------------------------------------------------------------------------------------------
    def status(self, user_id: str) -> dict[str, Any]:
        found = self._store.get_enrollment(user_id)
        return {
            "enrolled": found is not None,
            "enrolledAt": found["enrolledAt"].isoformat() if found else None,
            "consentVersion": found["consentVersion"] if found else None,
            "currentConsentVersion": CONSENT_VERSION,
            "modelId": MODEL_ID,
        }

    @staticmethod
    def consent() -> dict[str, Any]:
        return {"version": CONSENT_VERSION, "sha256": CONSENT_SHA256, "text": CONSENT_TEXT}

    # -- challenges ----------------------------------------------------------------------------------------------
    def create_challenge(self, user_id: str, purpose: Purpose, recovery_request_id: str | None) -> dict[str, Any]:
        now = self._now()
        if purpose is Purpose.RECOVERY:
            if not recovery_request_id:
                raise BiometricError("A recovery request is required.", "RECOVERY_REQUEST_REQUIRED")
            if self._store.get_enrollment(user_id) is None:
                raise BiometricError("No face is enrolled for this account.", "NOT_ENROLLED", 409)
            self._limit(user_id, "VERIFY", MAX_VERIFICATIONS_PER_DAY, None)
            self._limit(user_id, "VERIFY", MAX_VERIFICATIONS_PER_REQUEST, recovery_request_id)
        else:
            recovery_request_id = None
            self._limit(user_id, "ENROLL", MAX_ENROLLMENTS_PER_DAY, None)
        steps = new_steps()
        challenge = {
            "_id": secrets.token_urlsafe(24),
            "userId": user_id,
            "purpose": purpose.value,
            "recoveryRequestId": recovery_request_id,
            "steps": [s.value for s in steps],
            "createdAt": now,
            "expiresAt": now + CHALLENGE_TTL,
        }
        self._store.create_challenge(challenge)
        return {
            "challengeId": challenge["_id"],
            "steps": challenge["steps"],
            "expiresAt": challenge["expiresAt"].isoformat(),
            "purpose": purpose.value,
        }

    def _limit(self, user_id: str, kind: str, limit: int, request_id: str | None) -> None:
        since = self._now() - timedelta(days=1)
        if self._store.count_attempts(user_id=user_id, kind=kind, since=since, request_id=request_id) >= limit:
            raise BiometricError("Too many attempts. Try again tomorrow, or continue with your guardians.", "RATE_LIMITED", 429)

    # -- capture -------------------------------------------------------------------------------------------------
    def _check(self, challenge: dict[str, Any], frames: list[str]) -> tuple[CheckResult | None, np.ndarray | None]:
        steps = tuple(Pose(s) for s in challenge["steps"])
        if len(frames) != len(steps):
            return CheckResult(Outcome.LIVENESS_FAILED, Failure.WRONG_FRAME_COUNT), None
        observations: list[Observation] = []
        embeddings: list[np.ndarray | None] = []
        for index, frame in enumerate(frames):
            try:
                result = self._engine.analyse(base64.b64decode(frame, validate=True))
            except (ValueError, binascii.Error):
                return CheckResult(Outcome.LIVENESS_FAILED, Failure.UNREADABLE_IMAGE, index), None
            observations.append(result.observation)
            embeddings.append(result.embedding)
        verdict = verify_sequence(steps, observations, self._thresholds)
        if not verdict.passed:
            return CheckResult(Outcome.LIVENESS_FAILED, verdict.failure, verdict.step), None
        reference = embeddings[0]
        if reference is None or any(e is None for e in embeddings):
            return CheckResult(Outcome.LIVENESS_FAILED, Failure.NO_FACE), None
        similarities = [float(np.dot(reference, e)) for e in embeddings[1:]]  # unit vectors
        if not same_person(similarities, self._settings.consistency_threshold):
            return CheckResult(Outcome.LIVENESS_FAILED, Failure.FACE_CHANGED), None
        return None, reference

    def _take_challenge(self, user_id: str, challenge_id: str, purpose: Purpose) -> dict[str, Any]:
        challenge = self._store.consume_challenge(challenge_id, user_id, self._now())
        if challenge is None or challenge["purpose"] != purpose.value:
            raise BiometricError("This check has expired. Start again.", "CHALLENGE_INVALID", 409)
        return challenge

    def enroll(self, user_id: str, challenge_id: str, frames: list[str], consent_version: str, consent_sha256: str) -> CheckResult:
        if consent_version != CONSENT_VERSION or consent_sha256 != CONSENT_SHA256:
            raise BiometricError("Please read and accept the current consent text.", "CONSENT_REQUIRED", 409)
        challenge = self._take_challenge(user_id, challenge_id, Purpose.ENROLL)
        now = self._now()
        failed, reference = self._check(challenge, frames)
        self._store.add_attempt({"userId": user_id, "kind": "ENROLL", "at": now, "outcome": (failed or CheckResult(Outcome.ENROLLED)).outcome.value})
        if failed is not None:
            return failed
        assert reference is not None
        self._store.record_consent(
            {"userId": user_id, "action": "GRANTED", "version": CONSENT_VERSION, "sha256": CONSENT_SHA256, "at": now}
        )
        self._store.save_enrollment(
            {
                "_id": user_id,
                "template": seal(self._settings.template_key, reference, user_id=user_id, version=TEMPLATE_VERSION, model_id=MODEL_ID),
                "templateVersion": TEMPLATE_VERSION,
                "modelId": MODEL_ID,
                "consentVersion": CONSENT_VERSION,
                "consentSha256": CONSENT_SHA256,
                "enrolledAt": now,
                "lastUsedAt": now,
            }
        )
        return CheckResult(Outcome.ENROLLED)

    def verify_for_recovery(self, user_id: str, challenge_id: str, frames: list[str]) -> CheckResult:
        challenge = self._take_challenge(user_id, challenge_id, Purpose.RECOVERY)
        request_id = challenge["recoveryRequestId"]
        now = self._now()
        enrollment = self._store.get_enrollment(user_id)
        if enrollment is None:
            raise BiometricError("No face is enrolled for this account.", "NOT_ENROLLED", 409)
        failed, probe = self._check(challenge, frames)
        if failed is not None:
            self._store.add_attempt({"userId": user_id, "requestId": request_id, "kind": "VERIFY", "at": now, "outcome": failed.outcome.value})
            return failed
        assert probe is not None
        try:
            template = open_sealed(
                self._settings.template_key,
                enrollment["template"],
                user_id=user_id,
                version=enrollment["templateVersion"],
                model_id=enrollment["modelId"],
            )
        except TemplateIntegrityError as error:
            raise BiometricError("The stored face could not be read. Enroll again.", "TEMPLATE_UNREADABLE", 409) from error
        score = float(np.dot(probe, template))
        bucket = score_bucket(score, self._settings.match_threshold)
        matched = score >= self._settings.match_threshold
        self._store.add_attempt(
            {"userId": user_id, "requestId": request_id, "kind": "VERIFY", "at": now, "outcome": (Outcome.MATCH if matched else Outcome.NO_MATCH).value, "score": bucket}
        )
        if not matched:
            return CheckResult(Outcome.NO_MATCH, score_bucket=bucket)
        self._store.touch_enrollment(user_id, now)
        ticket = tickets.issue(self._settings.ticket_secret, user_id=user_id, recovery_request_id=request_id, score_bucket=bucket, now=now)
        return CheckResult(Outcome.MATCH, ticket=ticket, score_bucket=bucket)

    def withdraw(self, user_id: str) -> bool:
        removed = self._store.delete_enrollment(user_id)
        self._store.record_consent({"userId": user_id, "action": "WITHDRAWN", "version": CONSENT_VERSION, "at": self._now()})
        return removed

    def purge_unused(self) -> int:
        before = self._now() - timedelta(days=self._settings.retention_days)
        removed = self._store.purge_unused(before)
        for user_id in removed:
            self._store.record_consent({"userId": user_id, "action": "EXPIRED", "version": CONSENT_VERSION, "at": self._now()})
        return len(removed)
