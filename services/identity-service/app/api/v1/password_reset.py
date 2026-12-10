"""Self-service password reset by e-mail (IDENTITY_PASSWORD_RESET_ENABLED, off by default)."""

from typing import Any

from fastapi import APIRouter, Depends, Response
from pydantic import Field

from app.api.v1.dependencies import (
    get_audit_event_repository,
    get_authentication_service,
    get_login_throttle,
    get_notification_dispatcher,
    get_password_reset_service,
    get_security_notifier,
)
from app.api.v1.step_up import record_account_security_event
from app.application.ports.repositories import AuditEventRepository
from app.application.services.authentication_service import AuthenticationService
from app.application.services.password_reset_service import PasswordResetService, address_key
from app.application.services.security_notifications import NoticeKind, SecurityNotifier
from app.domain.persistence import AuditEventType
from app.infrastructure.auth.login_throttle import LoginThrottle, login_key
from app.schemas.credential_api import ApiModel

router = APIRouter(prefix="/auth/password-reset", tags=["password-reset"])
_EMAIL = r"^[^@\s]{1,64}@[^@\s]{1,189}\.[^@\s]{2,}$"
_TOKEN = r"^[A-Za-z0-9_-]{32,128}$"
MINIMUM_PASSWORD_LENGTH = 15


class ResetAvailability(ApiModel):
    available: bool


class ResetRequest(ApiModel):
    email: str = Field(pattern=_EMAIL, max_length=254)


class ResetAccepted(ApiModel):
    status: str
    message: str


class ResetConfirm(ApiModel):
    token: str = Field(pattern=_TOKEN)
    new_password: str = Field(min_length=MINIMUM_PASSWORD_LENGTH, max_length=1024)


@router.get("", response_model=ResetAvailability)
def password_reset_availability(
    service: PasswordResetService = Depends(get_password_reset_service),
) -> ResetAvailability:
    """Lets the sign-in page show the "Forgot password?" path only when it can work."""
    return ResetAvailability(available=service.available)


@router.post("/request", response_model=ResetAccepted, status_code=202)
def request_password_reset(
    payload: ResetRequest,
    response: Response,
    service: PasswordResetService = Depends(get_password_reset_service),
    notifier: SecurityNotifier = Depends(get_security_notifier),
    dispatcher: Any = Depends(get_notification_dispatcher),
    audit_events: AuditEventRepository = Depends(get_audit_event_repository),
) -> ResetAccepted:
    pending = service.request(payload.email)
    record_account_security_event(
        audit_events,
        AuditEventType.PASSWORD_RESET_REQUESTED,
        pending.user_id if pending else address_key(payload.email),
    )
    if pending is not None:
        # Off the request path: the answer and its timing are the same for unknown addresses.
        dispatcher.submit(notifier.notify, pending.user_id, NoticeKind.PASSWORD_RESET_REQUESTED, link=pending.link)
    response.headers["Cache-Control"] = "no-store"
    return ResetAccepted(
        status="ACCEPTED",
        message=(
            "If an account uses this address, a reset link will be sent to it. The link works once and "
            f"expires in {service.link_minutes} minutes. If nothing arrives, check the address or try again later."
        ),
    )


@router.post("/confirm", status_code=204)
def confirm_password_reset(
    payload: ResetConfirm,
    service: PasswordResetService = Depends(get_password_reset_service),
    authentication: AuthenticationService = Depends(get_authentication_service),
    throttle: LoginThrottle = Depends(get_login_throttle),
    notifier: SecurityNotifier = Depends(get_security_notifier),
    dispatcher: Any = Depends(get_notification_dispatcher),
    audit_events: AuditEventRepository = Depends(get_audit_event_repository),
) -> Response:
    user = service.confirm(payload.token, payload.new_password)
    # Whoever held a session (perhaps the reason for the reset) loses it; sign in again with the new password.
    authentication.revoke_subject(user.id, reason="password_reset")
    throttle.record_success(login_key(user.username))
    record_account_security_event(audit_events, AuditEventType.PASSWORD_RESET_COMPLETED, user.id)
    dispatcher.submit(notifier.notify, user.id, NoticeKind.PASSWORD_RESET_COMPLETED)
    return Response(status_code=204, headers={"Cache-Control": "no-store"})
