"""Security Assistant API (WP-33). Admin only, read-only over Security Intelligence, advisory answers."""

from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, ConfigDict, Field
from fastapi.responses import JSONResponse
from starlette.concurrency import run_in_threadpool

from app.api.routes.intelligence import _now, _origin, _read
from app.assistant.provider import AssistantUnavailableError, provider_from_environment
from app.assistant.service import (
    MAX_QUESTION,
    RETENTION_DAYS,
    AssistantInputError,
    AssistantRateLimitedError,
    ConversationStore,
    SecurityAssistant,
    public,
)
from app.core.security import FraudPrincipal, require_admin
from app.intelligence.store import IntelStore

router = APIRouter(prefix="/api/v1/fraud/intel/assistant", tags=["Security Assistant"])
assistant = SecurityAssistant(provider_from_environment())


class AskRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    question: str = Field(min_length=3, max_length=MAX_QUESTION)
    hours: int = Field(default=24, ge=1, le=168)
    origin: Literal["OPERATIONAL", "SYNTHETIC_TEST"] | None = None


@router.get("/status")
async def assistant_status(_principal: FraudPrincipal = Depends(require_admin)) -> dict[str, Any]:
    provider = assistant.provider
    configured = provider.name != "none"
    ready = configured and provider.ready()
    return {
        "provider": provider.name, "model": provider.model or None, "configured": configured,
        "state": "READY" if ready else ("UNAVAILABLE" if configured else "NOT_CONFIGURED"),
        "capabilities": ["read_security_intelligence"], "actions": [],
        "retention_days": RETENTION_DAYS, "advisory": True,
    }


@router.post("/ask")
async def ask(payload: AskRequest, principal: FraudPrincipal = Depends(require_admin)) -> Any:
    def run(store: IntelStore) -> dict[str, Any]:
        try:
            return assistant.ask(owner=principal.subject, question=payload.question, store=store,
                                 conversations=ConversationStore(store.assistant_messages),
                                 origin=_origin(payload.origin), hours=payload.hours, now=_now())
        except AssistantInputError as error:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(error)) from error
        except AssistantRateLimitedError as error:
            raise HTTPException(status.HTTP_429_TOO_MANY_REQUESTS, detail=str(error)) from error

    # Inference blocks for seconds; run it off the event loop so other requests keep moving.
    try:
        return await run_in_threadpool(_read, run)
    except AssistantUnavailableError as error:
        # No answer is invented: the reason code is all the caller gets.
        return JSONResponse(status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                            content={"detail": "The Security Assistant cannot answer now.", "code": error.reason})


@router.get("/conversation")
async def conversation(principal: FraudPrincipal = Depends(require_admin)) -> dict[str, Any]:
    return _read(lambda store: {"items": [public(row) for row in ConversationStore(store.assistant_messages).history(principal.subject)],
                                "retention_days": RETENTION_DAYS})


@router.delete("/conversation")
async def clear_conversation(principal: FraudPrincipal = Depends(require_admin)) -> dict[str, Any]:
    return _read(lambda store: {"deleted": ConversationStore(store.assistant_messages).clear(principal.subject)})


__all__ = ["router", "assistant"]
