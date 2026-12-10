from __future__ import annotations

from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Header, Request, Response
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field

from app.auth import Caller, current_user, spend_step_up
from app.service import BiometricError, BiometricService, CheckResult, Purpose
from app.store import StoreUnavailableError

router = APIRouter(prefix="/api/v1/biometric", tags=["biometric"])

_FRAME = Annotated[str, Field(min_length=100, max_length=164_000)]
_ID = r"^[A-Za-z0-9_-]{8,128}$"


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ChallengeRequest(Strict):
    purpose: Literal["ENROLL", "RECOVERY"]
    recovery_request_id: str | None = Field(default=None, alias="recoveryRequestId", pattern=_ID)


class EnrollRequest(Strict):
    challenge_id: str = Field(alias="challengeId", pattern=_ID)
    frames: list[_FRAME] = Field(min_length=1, max_length=4)
    consent_version: str = Field(alias="consentVersion", max_length=64)
    consent_sha256: str = Field(alias="consentSha256", pattern=r"^[0-9a-f]{64}$")


class VerifyRequest(Strict):
    challenge_id: str = Field(alias="challengeId", pattern=_ID)
    frames: list[_FRAME] = Field(min_length=1, max_length=4)


def service(request: Request) -> BiometricService:
    state = request.app.state
    if state.unavailable is not None:
        code, detail = state.unavailable
        raise BiometricError(detail, code, 503)
    return state.service


def _result(result: CheckResult) -> dict:
    return {
        "outcome": result.outcome.value,
        "failure": result.failure.value if result.failure else None,
        "step": result.step,
        "ticket": result.ticket,
    }


@router.get("/status")
async def get_status(caller: Caller = Depends(current_user), svc: BiometricService = Depends(service)) -> dict:
    return await run_in_threadpool(svc.status, caller.user_id)


@router.get("/consent")
async def get_consent(svc: BiometricService = Depends(service)) -> dict:
    return svc.consent()


@router.post("/challenges", status_code=201)
async def create_challenge(
    body: ChallengeRequest, caller: Caller = Depends(current_user), svc: BiometricService = Depends(service)
) -> dict:
    return await run_in_threadpool(svc.create_challenge, caller.user_id, Purpose(body.purpose), body.recovery_request_id)


@router.post("/enrollment")
async def enroll(
    body: EnrollRequest,
    request: Request,
    caller: Caller = Depends(current_user),
    svc: BiometricService = Depends(service),
    step_up_token: Annotated[str | None, Header(alias="X-Step-Up-Token")] = None,
) -> dict:
    await spend_step_up(request, caller, step_up_token, action="biometric.enroll")
    result = await run_in_threadpool(
        svc.enroll, caller.user_id, body.challenge_id, body.frames, body.consent_version, body.consent_sha256
    )
    return _result(result)


@router.delete("/enrollment", status_code=204)
async def withdraw(caller: Caller = Depends(current_user), svc: BiometricService = Depends(service)) -> Response:
    # Withdrawal is as easy as consent (KVKK): no step-up. It cannot weaken recovery: the policy keeps the longer wait.
    await run_in_threadpool(svc.withdraw, caller.user_id)
    return Response(status_code=204)


@router.post("/verifications")
async def verify(body: VerifyRequest, caller: Caller = Depends(current_user), svc: BiometricService = Depends(service)) -> dict:
    result = await run_in_threadpool(svc.verify_for_recovery, caller.user_id, body.challenge_id, body.frames)
    return _result(result)


async def biometric_error(_request: Request, error: BiometricError) -> JSONResponse:
    return JSONResponse({"detail": str(error), "code": error.code}, status_code=error.status, headers={"Cache-Control": "no-store"})


async def store_error(_request: Request, _error: StoreUnavailableError) -> JSONResponse:
    return JSONResponse({"detail": "The face check is temporarily unavailable.", "code": "STORE_UNAVAILABLE"}, status_code=503)
