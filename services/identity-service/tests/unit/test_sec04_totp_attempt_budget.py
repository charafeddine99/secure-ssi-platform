"""SEC-04: wrong second-factor codes are counted atomically, also when they arrive together.

Before: the failure counter was written with compare-and-set and a lost race was ignored, and
the lock was checked on the document read before the code. Parallel wrong codes were then
all evaluated and most were never counted. Now each attempt takes one unit of a budget
atomically before its code is checked.
"""

from __future__ import annotations

import threading
from datetime import UTC, datetime, timedelta

import pyotp
import pytest

from app.application.services.step_up_service import (
    StepUpLockedError,
    StepUpRequiredError,
    StepUpService,
)
from app.config.step_up_settings import StepUpSettings
from app.domain.auth import AuthenticatedPrincipal
from app.domain.permissions import Role
from app.infrastructure.persistence.memory_db import MemoryCollection

MAX = StepUpSettings.__dataclass_fields__["max_failed_attempts"].default
LOCK = StepUpSettings.__dataclass_fields__["lockout_seconds"].default


class Clock:
    def __init__(self) -> None:
        self.value = datetime(2026, 12, 2, 12, 0, tzinfo=UTC)

    def __call__(self) -> datetime:
        return self.value

    def advance(self, seconds: int) -> None:
        self.value += timedelta(seconds=seconds)


def principal() -> AuthenticatedPrincipal:
    return AuthenticatedPrincipal(id="user-1", username="user-1", display_name="user-1", roles=(Role.HOLDER,),
                                  permissions=(), authentication_source="test", session_id="session-1")


def enrolled():
    clock = Clock()
    factors = MemoryCollection()
    step_up = StepUpService(
        factors=factors,
        tokens=MemoryCollection(),
        settings=StepUpSettings(environment="test", required=True, dual_control_required=False,
                                token_secret="t" * 40, factor_key=b"f" * 32),
        issuer="secure-ssi-identity-service",
        clock=clock,
    )
    enrollment = step_up.begin_enrollment(principal(), current_code=None)
    totp = pyotp.TOTP(enrollment.secret)
    step_up.confirm_enrollment(principal(), code=totp.at(clock()))
    clock.advance(30)
    return step_up, clock, totp, factors


def wrong(totp: pyotp.TOTP, clock: Clock) -> str:
    good = {totp.at(clock(), offset) for offset in (-1, 0, 1)}
    return next(code for code in (f"{n:06d}" for n in range(1_000_000)) if code not in good)


def attempt(step_up: StepUpService, code: str):
    return step_up.issue_token(principal(), action="a.b", resource="r", code=code)


def test_parallel_wrong_codes_are_all_counted_and_bounded_by_the_budget() -> None:
    step_up, clock, totp, _ = enrolled()
    bad = wrong(totp, clock)
    threads = 20
    evaluated: list[int] = []
    barrier = threading.Barrier(threads, timeout=2)
    real = step_up._matching_counter

    def slow_match(secret: str, code: str):
        evaluated.append(1)
        try:  # hold every evaluating request here, so all of them overlap
            barrier.wait()
        except threading.BrokenBarrierError:
            pass
        return real(secret, code)

    step_up._matching_counter = slow_match  # type: ignore[method-assign]
    outcomes: list[str] = []

    def run() -> None:
        try:
            attempt(step_up, bad)
            outcomes.append("accepted")
        except StepUpLockedError:
            outcomes.append("locked")
        except StepUpRequiredError:
            outcomes.append("wrong")

    workers = [threading.Thread(target=run) for _ in range(threads)]
    for worker in workers:
        worker.start()
    for worker in workers:
        worker.join(10)

    assert "accepted" not in outcomes
    assert len(evaluated) <= MAX, f"{len(evaluated)} codes were evaluated for a budget of {MAX}"
    step_up._matching_counter = real  # type: ignore[method-assign]
    with pytest.raises(StepUpLockedError):  # the factor is locked even for the right code
        attempt(step_up, totp.at(clock()))


def test_sequential_wrong_codes_lock_and_the_lock_ends() -> None:
    step_up, clock, totp, _ = enrolled()
    bad = wrong(totp, clock)
    for _ in range(MAX):
        with pytest.raises(StepUpRequiredError):
            attempt(step_up, bad)
    with pytest.raises(StepUpLockedError):
        attempt(step_up, totp.at(clock()))
    clock.advance(LOCK + 1)
    token, _ = attempt(step_up, totp.at(clock()))
    assert token


def test_a_right_code_before_the_budget_ends_resets_the_count(tmp_path=None) -> None:
    step_up, clock, totp, factors = enrolled()
    bad = wrong(totp, clock)
    for _ in range(MAX - 1):
        with pytest.raises(StepUpRequiredError):
            attempt(step_up, bad)
    assert attempt(step_up, totp.at(clock()))[0]
    assert factors.find_one({"userId": "user-1"})["failedAttempts"] == 0
    clock.advance(30)
    for _ in range(MAX - 1):  # a fresh budget: these do not lock
        with pytest.raises(StepUpRequiredError):
            attempt(step_up, wrong(totp, clock))
    assert attempt(step_up, totp.at(clock()))[0]


def test_a_factor_without_a_failure_count_still_counts_from_zero() -> None:
    step_up, clock, totp, factors = enrolled()
    factors.update_one({"userId": "user-1"}, {"$set": {"failedAttempts": None}})
    del factors.documents[0]["failedAttempts"]
    with pytest.raises(StepUpRequiredError):
        attempt(step_up, wrong(totp, clock))
    assert factors.find_one({"userId": "user-1"})["failedAttempts"] == 1


def test_replacing_the_factor_spends_the_same_budget() -> None:
    step_up, clock, totp, _ = enrolled()
    bad = wrong(totp, clock)
    for _ in range(MAX):
        with pytest.raises(StepUpRequiredError):
            step_up.begin_enrollment(principal(), current_code=bad)
    with pytest.raises(StepUpLockedError):
        step_up.begin_enrollment(principal(), current_code=totp.at(clock()))


def test_memory_find_one_and_update_is_atomic_and_mongo_like() -> None:
    collection = MemoryCollection()
    collection.insert_one({"_id": "a", "userId": "u", "version": 1})
    before = collection.find_one_and_update({"userId": "u"}, {"$inc": {"n": 1, "version": 1}})
    assert "n" not in before and before["version"] == 1
    after = collection.find_one_and_update({"userId": "u"}, {"$inc": {"n": 1}}, return_document=True)
    assert after["n"] == 2
    assert collection.find_one_and_update({"userId": "nobody"}, {"$inc": {"n": 1}}) is None

    workers = [threading.Thread(target=lambda: [collection.find_one_and_update({"userId": "u"}, {"$inc": {"n": 1}})
                                                for _ in range(200)]) for _ in range(8)]
    for worker in workers:
        worker.start()
    for worker in workers:
        worker.join()
    assert collection.find_one({"userId": "u"})["n"] == 2 + 8 * 200
