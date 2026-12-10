"""The identity service stays authoritative for who is calling and for step-up tokens."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import httpx
from fastapi import Header, HTTPException, Request, status

TIMEOUT_SECONDS = 3.0


@dataclass(frozen=True)
class Caller:
    user_id: str
    authorization: str


def _unauthorized() -> HTTPException:
    return HTTPException(status.HTTP_401_UNAUTHORIZED, "Authentication required.", headers={"WWW-Authenticate": "Bearer"})


async def current_user(request: Request, authorization: str | None = Header(default=None)) -> Caller:
    scheme, _, token = (authorization or "").partition(" ")
    if scheme.casefold() != "bearer" or not token.strip() or len(token) > 8192:
        raise _unauthorized()
    identity_url = request.app.state.settings.identity_url
    try:
        async with httpx.AsyncClient(timeout=TIMEOUT_SECONDS, follow_redirects=False) as client:
            response = await client.get(f"{identity_url}/api/v1/auth/me", headers={"Authorization": f"Bearer {token.strip()}"})
    except httpx.RequestError as error:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "Identity service is unavailable.") from error
    if response.status_code in (401, 403):
        raise _unauthorized()
    if response.status_code != 200:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "Identity service could not verify the caller.")
    try:
        payload: Any = response.json()
        user_id = payload["id"]
        if not isinstance(user_id, str) or not user_id or len(user_id) > 128:
            raise ValueError
    except (KeyError, TypeError, ValueError):
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "Identity service returned an invalid response.") from None
    return Caller(user_id=user_id, authorization=f"Bearer {token.strip()}")


async def spend_step_up(request: Request, caller: Caller, token: str | None, *, action: str) -> None:
    """The token must be fresh, for this session, this action and this user, and is consumed by identity."""
    if not request.app.state.settings.step_up_required:
        return
    if not token:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Fresh authentication is required.")
    try:
        async with httpx.AsyncClient(timeout=TIMEOUT_SECONDS, follow_redirects=False) as client:
            response = await client.post(
                f"{request.app.state.settings.identity_url}/api/v1/auth/step-up/verify",
                headers={"Authorization": caller.authorization, "X-Step-Up-Token": token},
                json={"action": action, "resource": caller.user_id},
            )
    except httpx.RequestError as error:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "Identity service is unavailable.") from error
    if response.status_code != 204:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Fresh authentication is required.")
