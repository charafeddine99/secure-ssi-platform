import logging
from datetime import UTC, datetime
from typing import Any
from fastapi import APIRouter, Depends, Response, Security
from fastapi.security import HTTPAuthorizationCredentials

from app.api.v1.dependencies import (
    get_audit_event_repository,
    bearer_scheme,
    get_authentication_service,
    get_email_verification_service,
    get_login_throttle,
    get_notification_dispatcher,
    get_security_notifier,
    require_permission,
)
from app.application.services.email_verification_service import EmailVerificationService
from app.application.services.security_notifications import NoticeKind, SecurityNotifier
from app.infrastructure.auth.login_throttle import LoginThrottle, login_key
from app.application.services.authentication_service import AuthenticationService
from app.domain.auth import AuthenticatedPrincipal
from app.domain.exceptions import AuthenticationRequiredError
from app.application.ports.repositories import AuditEventRepository
from app.domain.exceptions import EmailNotVerifiedError, InvalidCredentialsError, LoginThrottledError
from app.domain.persistence import AuditEvent, AuditEventType
from app.infrastructure.persistence.mappers import new_object_id
from app.domain.permissions import Permission
from app.schemas.auth_api import (
    CurrentUserResponse,
    PublicUserResponse,
    TokenRequest,
    TokenResponse,
    TokenRevokeRequest,
    TokenRevokeResponse,
)
from app.schemas.credential_api import ApiErrorResponse


_LOGGER = logging.getLogger(__name__)

router = APIRouter(prefix="/auth", tags=["authentication"])
AUTH_ERROR_RESPONSES: dict[int | str, dict[str, Any]] = {
    401: {
        "model": ApiErrorResponse,
        "description": "Authentication failed or the access token is invalid.",
    },
    422: {
        "model": ApiErrorResponse,
        "description": "The strict login request envelope is invalid.",
    },
    500: {
        "model": ApiErrorResponse,
        "description": "Sanitized configuration or server failure.",
    },
    503: {
        "model": ApiErrorResponse,
        "description": "The configured persistence provider is unavailable.",
    },
}


def _audit_login(
    audit_events: AuditEventRepository,
    event_type: AuditEventType,
    subject: str,
    actor_id: str | None,
) -> None:
    """Telemetry must not decide a sign-in, so a failed write is only logged."""
    now = datetime.now(UTC)
    try:
        audit_events.append(AuditEvent(
            id=new_object_id(), event_type=event_type, subject_id=subject,
            actor_id=actor_id, correlation_id=None, metadata={},
            created_at=now, updated_at=now, version=1,
        ))
    except Exception as error:
        _LOGGER.warning("Sign-in audit event was not written (%s)", type(error).__name__)


def _warn_owner_of_failed_sign_ins(
    service: AuthenticationService, notifier: SecurityNotifier, username: str
) -> None:
    """Runs off the request path, so the answer does not reveal whether the account exists."""
    try:
        record = service.user_provider.find_by_username(username)
    except Exception as error:  # noqa: BLE001 - a notice must never affect sign-in
        _LOGGER.warning("Failed sign-in notice skipped (%s)", type(error).__name__)
        return
    if record is not None:
        notifier.notify(record.user.id, NoticeKind.SUSPICIOUS_SIGN_IN)


@router.post(
    "/token",
    response_model=TokenResponse,
    summary="Create a local access token",
    description=(
        "Authenticates one enabled account from the configured local provider "
        "with Argon2id and returns a short-lived HS256 JWT. The gateway limits "
        "sign-in requests per client IP; per-account throttling of consecutive "
        "failures is optional (IDENTITY_LOGIN_THROTTLE_ENABLED, 429 with "
        "Retry-After). There is no refresh token. A Mongo user provider is an "
        "explicit opt-in."
    ),
    responses=AUTH_ERROR_RESPONSES,
)
def create_access_token(
    request: TokenRequest,
    response: Response,
    service: AuthenticationService = Depends(get_authentication_service),
    audit_events: AuditEventRepository = Depends(get_audit_event_repository),
    throttle: LoginThrottle = Depends(get_login_throttle),
    notifier: SecurityNotifier = Depends(get_security_notifier),
    dispatcher: Any = Depends(get_notification_dispatcher),
    verification: EmailVerificationService = Depends(get_email_verification_service),
) -> TokenResponse:
    # The username is hashed: a mistyped password in that field must not be stored.
    subject = login_key(request.username)
    # Per-account throttling (IDENTITY_LOGIN_THROTTLE_ENABLED, off by default). Keyed by the
    # same digest, so unknown and existing usernames behave the same way.
    blocked_for = throttle.retry_after(subject)
    if blocked_for is not None:
        raise LoginThrottledError(blocked_for)
    try:
        session = service.authenticate(
            username=request.username,
            password=request.password.get_secret_value(),
        )
    except InvalidCredentialsError:
        _audit_login(audit_events, AuditEventType.LOGIN_FAILURE, subject, None)
        block = throttle.record_failure(subject)
        if block is not None:
            # One event when a block starts or grows, not one per refused attempt.
            _audit_login(audit_events, AuditEventType.LOGIN_THROTTLED, subject, None)
            # One e-mail per cooldown at most (SecurityNotifier), never one per attempt.
            dispatcher.submit(_warn_owner_of_failed_sign_ins, service, notifier, request.username)
        raise
    throttle.record_success(subject)
    # P-01: an account registered under required e-mail verification signs in only after confirming its
    # address. The password was right, so this answer reveals nothing new; the session just made ends.
    if verification.required and verification.blocks_sign_in(session.principal.id):
        service.revoke_subject(session.principal.id, reason="email_not_verified")
        _audit_login(audit_events, AuditEventType.LOGIN_REFUSED_EMAIL_NOT_VERIFIED, subject, session.principal.id)
        raise EmailNotVerifiedError()
    _audit_login(audit_events, AuditEventType.LOGIN_SUCCESS, subject, session.principal.id)
    response.headers["Cache-Control"] = "no-store"
    response.headers["Pragma"] = "no-cache"
    return TokenResponse(
        access_token=session.access_token,
        expires_in=session.expires_in,
        user=PublicUserResponse.from_principal(session.principal),
    )


@router.get(
    "/me",
    response_model=CurrentUserResponse,
    summary="Read the current local user",
    description=(
        "Resolves a Bearer token subject against the current synthetic user "
        "registry and derives current roles and permissions. Raw tokens and "
        "authentication records are never returned."
    ),
    responses={
        401: AUTH_ERROR_RESPONSES[401],
        500: AUTH_ERROR_RESPONSES[500],
        503: AUTH_ERROR_RESPONSES[503],
    },
)
def current_user(
    principal: AuthenticatedPrincipal = Depends(
        require_permission(Permission.AUTH_SELF_READ)
    ),
) -> CurrentUserResponse:
    return CurrentUserResponse.from_principal(principal)


@router.post(
    "/revoke",
    response_model=TokenRevokeResponse,
    summary="Revoke an active access token",
    description=(
        "Immediately revokes a JWT access token, blacklisting its JTI against future API requests."
    ),
    responses={
        401: AUTH_ERROR_RESPONSES[401],
        500: AUTH_ERROR_RESPONSES[500],
    },
)
def revoke_access_token(
    request: TokenRevokeRequest = TokenRevokeRequest(),
    credentials: HTTPAuthorizationCredentials | None = Security(bearer_scheme),
    service: AuthenticationService = Depends(get_authentication_service),
) -> TokenRevokeResponse:
    target_token = request.token
    if not target_token and credentials and credentials.scheme.casefold() == "bearer":
        target_token = credentials.credentials

    if not target_token:
        raise AuthenticationRequiredError(
            "Bearer token or explicit token body required for revocation."
        )

    service.revoke_token(target_token, reason=request.reason)
    return TokenRevokeResponse(status="SUCCESS", message="Token successfully revoked.")

