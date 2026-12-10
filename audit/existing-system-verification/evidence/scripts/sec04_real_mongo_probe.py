"""SEC-04 probe against the isolated stack's real MongoDB (run inside audit-20261121-identity-service-1).

Uses two throwaway collections in the service database (the service account may not create other
databases), dropped at the end, and a synthetic factor, so no platform record is read or written.
Counts how many codes reach the TOTP check when 20 wrong codes arrive together.
Optional: OLD_SOURCE_FILE (the pre-fix step_up_service.py) runs the same probe on the old code.
Prints counts only, never secrets.
"""

from __future__ import annotations

import importlib.util
import json
import os
import sys
import threading
import types
from datetime import UTC, datetime, timedelta

import pyotp
from pymongo import MongoClient

from app.config.step_up_settings import StepUpSettings
from app.domain.auth import AuthenticatedPrincipal
from app.domain.permissions import Role

THREADS = 20
FACTORS = "sec04_probe_factors"
TOKENS = "sec04_probe_tokens"


def load(source: str | None):
    if source is None:
        import app.application.services.step_up_service as module
        return module
    module = types.ModuleType("old_step_up_service")
    sys.modules[module.__name__] = module  # dataclasses look the module up while the class is built
    exec(compile(source, "old_step_up_service.py", "exec"), module.__dict__)
    return module


def principal(uid: str) -> AuthenticatedPrincipal:
    return AuthenticatedPrincipal(id=uid, username=uid, display_name=uid, roles=(Role.HOLDER,),
                                  permissions=(), authentication_source="test", session_id="s-" + uid)


class Clock:
    def __init__(self) -> None:
        self.value = datetime.now(UTC).replace(microsecond=0)

    def __call__(self) -> datetime:
        return self.value


def probe(module, database, label: str) -> dict:
    clock = Clock()
    uid = f"sec04-probe-{label}"
    database[FACTORS].delete_many({"userId": uid})
    service = module.StepUpService(
        factors=database[FACTORS], tokens=database[TOKENS],
        settings=StepUpSettings(environment="test", required=True, dual_control_required=False,
                                token_secret="p" * 40, factor_key=b"k" * 32),
        issuer="sec04-probe", clock=clock,
    )
    enrollment = service.begin_enrollment(principal(uid), current_code=None)
    totp = pyotp.TOTP(enrollment.secret)
    service.confirm_enrollment(principal(uid), code=totp.at(clock()))
    clock.value += timedelta(seconds=30)
    good = {totp.at(clock(), d) for d in (-1, 0, 1)}
    bad = next(c for c in (f"{n:06d}" for n in range(1_000_000)) if c not in good)

    evaluated: list[int] = []
    barrier = threading.Barrier(THREADS, timeout=3)
    real = service._matching_counter

    def counting(secret, code):
        evaluated.append(1)
        try:
            barrier.wait()
        except threading.BrokenBarrierError:
            pass
        return real(secret, code)

    service._matching_counter = counting
    outcomes: list[str] = []

    def run() -> None:
        try:
            service.issue_token(principal(uid), action="a.b", resource="r", code=bad)
            outcomes.append("accepted")
        except module.StepUpLockedError:
            outcomes.append("locked")
        except module.StepUpRequiredError:
            outcomes.append("wrong")

    workers = [threading.Thread(target=run) for _ in range(THREADS)]
    for w in workers:
        w.start()
    for w in workers:
        w.join(15)
    service._matching_counter = real
    factor = database[FACTORS].find_one({"userId": uid})
    try:
        service.issue_token(principal(uid), action="a.b", resource="r", code=totp.at(clock()))
        right_after = "accepted"
    except module.StepUpLockedError:
        right_after = "locked"
    except module.StepUpRequiredError:
        right_after = "refused"
    return {
        "code": label, "parallel_wrong_codes": THREADS,
        "max_failed_attempts": StepUpSettings.__dataclass_fields__["max_failed_attempts"].default,
        "codes_evaluated": len(evaluated),
        "outcomes": {k: outcomes.count(k) for k in sorted(set(outcomes))},
        "locked_after_burst": bool(factor.get("lockedUntil")),
        "right_code_after_burst": right_after,
    }


def main() -> None:
    client = MongoClient(os.environ["IDENTITY_MONGO_URI"], serverSelectionTimeoutMS=5000)
    database = client[os.environ["IDENTITY_MONGO_DATABASE"]]
    assert FACTORS not in database.list_collection_names(), "probe collection already exists"
    try:
        out = [probe(load(None), database, "fixed")]
        old = os.environ.get("OLD_SOURCE_FILE")
        if old:
            out.append(probe(load(open(old, encoding="utf8").read()), database, "pre-fix"))
        print(json.dumps(out, indent=1))
    finally:
        database.drop_collection(FACTORS)
        database.drop_collection(TOKENS)
        client.close()


if __name__ == "__main__":
    sys.exit(main())
