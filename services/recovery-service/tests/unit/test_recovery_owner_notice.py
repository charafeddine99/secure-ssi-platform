"""The wallet owner gets an e-mail (through identity's notice channel) when a recovery is requested.

Best effort: the in-app notices stay the record, and a failing or unreachable identity service never
blocks or undoes the recovery request.
"""

from datetime import UTC, datetime

import httpx
import jwt

from app.core.config import load_settings
from app.domain.recovery import RecoveryReason
from app.infrastructure.managed_keys.identity_gateway import IdentityManagedKeyRecoveryGateway
from tests.support import OWNER, WALLET_ID, build_runtime, configure_guardians


def test_request_asks_identity_to_e_mail_the_owner_once() -> None:
    runtime = build_runtime()
    configure_guardians(runtime)
    calls: list[dict[str, str]] = []
    runtime.gateway.notify_owner = lambda **kwargs: calls.append(kwargs)
    request = runtime.service.create_request(runtime.owner, wallet_id=WALLET_ID, reason=RecoveryReason.DEVICE_LOSS)
    assert calls == [{
        "event": "RECOVERY_REQUESTED", "wallet_id": WALLET_ID,
        "owner_user_id": OWNER, "request_id": request.request_id,
    }]


def test_a_failing_notice_never_blocks_the_request() -> None:
    runtime = build_runtime()
    configure_guardians(runtime)

    def broken(**_kwargs: str) -> None:
        raise RuntimeError("identity is down")

    runtime.gateway.notify_owner = broken
    request = runtime.service.create_request(runtime.owner, wallet_id=WALLET_ID, reason=RecoveryReason.DEVICE_LOSS)
    assert runtime.repository.get_request(request.request_id) is not None


def test_gateway_sends_a_narrow_grant_and_swallows_errors() -> None:
    settings = load_settings({})
    seen: list[dict[str, object]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        token = request.headers["Authorization"].removeprefix("Bearer ")
        claims = jwt.decode(token, settings.identity_grant_secret, algorithms=["HS256"],
                            audience=settings.identity_grant_audience, issuer=settings.identity_grant_issuer)
        seen.append({"path": request.url.path, "scope": claims["scope"], "sub": claims["sub"],
                     "wallet": claims["wallet_id"], "request": claims["request_id"]})
        return httpx.Response(202)

    client = httpx.Client(base_url=settings.identity_base_url, transport=httpx.MockTransport(handler))
    gateway = IdentityManagedKeyRecoveryGateway(settings, client=client, clock=lambda: datetime.now(UTC))
    gateway.notify_owner(event="RECOVERY_REQUESTED", wallet_id=WALLET_ID, owner_user_id=OWNER,
                         request_id="recovery_0000000000000001")
    assert seen == [{"path": "/internal/v1/recovery/notifications", "scope": "account:notify", "sub": OWNER,
                     "wallet": WALLET_ID, "request": "recovery_0000000000000001"}]

    def down(_request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused")

    offline = IdentityManagedKeyRecoveryGateway(
        settings, client=httpx.Client(base_url=settings.identity_base_url, transport=httpx.MockTransport(down)))
    offline.notify_owner(event="RECOVERY_REQUESTED", wallet_id=WALLET_ID, owner_user_id=OWNER,
                         request_id="recovery_0000000000000001")  # no exception
