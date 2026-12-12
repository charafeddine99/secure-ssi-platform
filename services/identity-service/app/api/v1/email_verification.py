"""E-mail address verification for self-registered accounts (P-01).

GET tells the web app whether new accounts must confirm their address. POST /resend sends a new link and
answers the same way for every address. POST /confirm claims a link once. POST /confirm-code checks the
6-digit code from the same e-mail (holder plan step 3); it confirms the address only and never signs in.
"""

from typing import Any

from fastapi import APIRouter, Depends, Response
from pydantic import Field

from app.api.v1.dependencies import (
    get_audit_event_repository,
    get_email_verification_service,
    get_notification_dispatcher,
    get_security_notifier,
)
from app.api.v1.step_up import record_account_security_event
from app.application.ports.repositories import AuditEventRepository
from app.application.services.email_verification_service import (
    EmailVerificationService,
    verification_address_key,
)
from app.application.services.security_notifications import NoticeKind, SecurityNotifier
from app.domain.persistence import AuditEventType
from app.schemas.credential_api import ApiModel

router = APIRouter(prefix="/auth/email-verification", tags=["email-verification"])
_EMAIL = r"^[^@\s]{1,64}@[^@\s]{1,189}\.[^@\s]{2,}$"
_TOKEN = r"^[A-Za-z0-9_-]{32,128}$"
_CODE = r"^[0-9]{6}$"


class VerificationPolicy(ApiModel):
    required: bool
    available: bool


class ResendRequest(ApiModel):
    email: str = Field(pattern=_EMAIL, max_length=254)


class VerificationAccepted(ApiModel):
    status: str
    message: str


class VerificationConfirm(ApiModel):
    token: str = Field(pattern=_TOKEN)


class VerificationCodeConfirm(ApiModel):
    email: str = Field(pattern=_EMAIL, max_length=254)
    code: str = Field(pattern=_CODE)


@router.get("", response_model=VerificationPolicy)
def email_verification_policy(
    service: EmailVerificationService = Depends(get_email_verification_service),
) -> VerificationPolicy:
    return VerificationPolicy(required=service.required, available=service.available)


@router.post("/resend", response_model=VerificationAccepted, status_code=202)
def resend_verification(
    payload: ResendRequest,
    response: Response,
    service: EmailVerificationService = Depends(get_email_verification_service),
    notifier: SecurityNotifier = Depends(get_security_notifier),
    dispatcher: Any = Depends(get_notification_dispatcher),
    audit_events: AuditEventRepository = Depends(get_audit_event_repository),
) -> VerificationAccepted:
    pending = service.resend(payload.email)
    if pending is not None:
        record_account_security_event(audit_events, AuditEventType.EMAIL_VERIFICATION_SENT, pending.user_id)
        # Off the request path: the answer and its timing are the same for unknown addresses.
        dispatcher.submit(
            notifier.notify, pending.user_id, NoticeKind.EMAIL_VERIFICATION, link=pending.link, code=pending.code,
        )
    else:
        record_account_security_event(
            audit_events, AuditEventType.EMAIL_VERIFICATION_SENT, verification_address_key(payload.email)
        )
    response.headers["Cache-Control"] = "no-store"
    return VerificationAccepted(
        status="ACCEPTED",
        message=(
            "If an account with this address still needs confirming, a new code and link will be sent to it, "
            f"at most once a minute. The code expires in {service.code_minutes} minutes and the link in "
            f"{service.link_hours} hours; both work once, and earlier ones stop working."
        ),
    )


@router.post("/confirm", status_code=204)
def confirm_verification(
    payload: VerificationConfirm,
    service: EmailVerificationService = Depends(get_email_verification_service),
    audit_events: AuditEventRepository = Depends(get_audit_event_repository),
) -> Response:
    user_id = service.confirm(payload.token)
    record_account_security_event(audit_events, AuditEventType.EMAIL_VERIFIED, user_id)
    return Response(status_code=204, headers={"Cache-Control": "no-store"})


@router.post("/confirm-code", status_code=204)
def confirm_verification_code(
    payload: VerificationCodeConfirm,
    service: EmailVerificationService = Depends(get_email_verification_service),
    audit_events: AuditEventRepository = Depends(get_audit_event_repository),
) -> Response:
    # The code is never logged or recorded; a failure answers the same for every address.
    user_id = service.confirm_code(payload.email, payload.code)
    record_account_security_event(audit_events, AuditEventType.EMAIL_VERIFIED, user_id)
    return Response(status_code=204, headers={"Cache-Control": "no-store"})
