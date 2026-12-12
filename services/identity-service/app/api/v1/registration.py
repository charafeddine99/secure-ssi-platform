"""Account creation.

Public sign-up creates a personal (holder) account only. Platform staff join only by a one-time invitation
from an administrator. Nobody becomes an issuer or a verifier by signing up: those operations need an
approved organization (POST /organizations/applications), an active membership in it and the matching
approved capability. The old "sign up as issuer or verifier, one administrator approves" path is gone.
The public answer is the same whether or not the address already exists, so it cannot probe accounts.
When e-mail verification is required (P-01; on by default in production-like environments) a new
account cannot sign in until it confirms its address with a one-time link; confirming proves control of
the mailbox only.
"""

import logging
import os
import secrets
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from types import SimpleNamespace
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Header, HTTPException, Path, Response, status
from pydantic import Field

from app.api.v1.dependencies import (
    get_audit_event_repository,
    get_auth_settings,
    get_email_verification_service,
    get_mongo_connection_manager,
    get_notification_dispatcher,
    get_password_hasher,
    get_security_notifier,
    get_sign_up_challenge_service,
    get_sign_up_protection_settings,
    get_step_up_service,
    get_user_repository,
    require_permission,
)
from app.application.ports.repositories import AuditEventRepository, UserRepository
from app.application.services.email_verification_service import EmailVerificationService
from app.application.services.password_reset_service import PasswordResetService
from app.application.services.security_notifications import NoticeKind, SecurityNotifier
from app.application.services.sign_up_challenge_service import (
    REGISTRATION_REQUESTS_COLLECTION,
    SignUpChallengeService,
)
from app.application.services.step_up_service import StepUpService
from app.config.environment_policy import is_production_like
from app.domain.auth import AuthenticatedPrincipal
from app.domain.display_name_policy import display_name_problem, normalized_display_name
from app.domain.exceptions import (
    EmailVerificationUnavailableError,
    PasswordResetRateLimitedError,
    RegistrationRateLimitedError,
)
from app.domain.legal_documents import (
    ACCOUNT_AGREEMENTS_COLLECTION,
    PRIVACY_NOTICE,
    SIGN_UP_DOCUMENTS,
    TERMS_OF_USE,
    agreement_problem,
)
from app.domain.password_policy import MAXIMUM_LENGTH, password_problem
from app.domain.permissions import Permission, Role
from app.domain.persistence import AuditEvent, AuditEventType, DuplicateEntityError, PersistedUser
from app.infrastructure.persistence.mappers import new_object_id
from app.schemas.credential_api import ApiModel

_LOGGER = logging.getLogger(__name__)
router = APIRouter(tags=["registration"])

INVITATIONS_COLLECTION = "admin_invitations"
INVITATION_LIFETIME = timedelta(hours=24)
_EMAIL = r"^[^@\s]{1,64}@[^@\s]{1,189}\.[^@\s]{2,}$"
_MESSAGES = {
    "holder": "If this address can be registered, you can now sign in.",
    "admin": "If the invitation is valid, you can now sign in.",
}
# The same answer for new and existing addresses when the address has to be confirmed first.
_CONFIRM_MESSAGES = {
    "holder": "If this address can be registered, we sent it a link. Open the link to confirm the address, "
              "then sign in.",
    "admin": "If the invitation is valid, we sent a link to confirm the address. Open it, then sign in.",
}


class RegisterRequest(ApiModel):
    email: str = Field(pattern=_EMAIL, max_length=254)
    # Checked by display_name_problem after trimming; the schema only bounds the raw size.
    display_name: str = Field(min_length=1, max_length=400)
    password: str = Field(min_length=1, max_length=MAXIMUM_LENGTH)
    # Only these two. Any other value (issuer, verifier, a platform role, ...) is refused by the schema, so no
    # request can reach account creation with it.
    role: Literal["holder", "admin"] = "holder"
    invitation_code: str | None = Field(default=None, min_length=16, max_length=200)
    # Holder sign-up: the versions of the privacy notice (read) and the terms (accepted) the person was shown.
    privacy_notice_version: str | None = Field(default=None, max_length=64)
    terms_version: str | None = Field(default=None, max_length=64)
    accepted_terms: bool = False
    # Holder sign-up: the solved proof-of-work (base64 JSON, ALTCHA format) from GET /auth/sign-up-challenge.
    proof_of_work: str | None = Field(default=None, max_length=2048)
    # A field people never see or fill in. Anything in it means an automated form filler: no account is made,
    # and the answer is the same as for any other request.
    website: str | None = Field(default=None, max_length=500)


class SignUpDocument(ApiModel):
    kind: str
    version: str
    status: str


class SignUpDocuments(ApiModel):
    documents: list[SignUpDocument]


class RegisterResponse(ApiModel):
    status: str = "RECEIVED"
    message: str


#: Platform roles an invitation can grant (P-02). Organization roles come from organization invitations.
InvitedRole = Literal["admin", "trust_reviewer", "platform_auditor"]


class InviteRequest(ApiModel):
    email: str = Field(pattern=_EMAIL, max_length=254)
    role: InvitedRole = "admin"


class InviteResponse(ApiModel):
    invitation_code: str
    expires_at: datetime
    invitation_id: str
    #: STEP 5: the code works only after a second administrator approved the invitation.
    approval_required: bool = True


class PendingInvitation(ApiModel):
    invitation_id: str
    email: str
    role: str
    invited_by: str
    approved_by: str | None
    expires_at: datetime


def _self_registration_enabled(settings: Any) -> bool:
    """Production-like modes need an explicit opt-in, as addresses are unverified."""
    value = os.getenv("IDENTITY_SELF_REGISTRATION_ENABLED", "").strip().casefold()
    if value:
        return value in {"1", "true", "yes"}
    return not is_production_like(settings.environment)


def _digest(code: str) -> str:
    return sha256(code.encode()).hexdigest()


def _audit(
    events: AuditEventRepository, event_type: AuditEventType, subject: str, actor: str | None,
    metadata: dict[str, Any] | None = None,
) -> None:
    now = datetime.now(UTC)
    try:
        events.append(AuditEvent(
            id=new_object_id(), event_type=event_type, subject_id=subject, actor_id=actor,
            correlation_id=None, metadata=metadata or {}, created_at=now, updated_at=now, version=1,
        ))
    except Exception as error:
        _LOGGER.warning("Account audit event was not written (%s)", type(error).__name__)


def _record_agreements(database: Any, user_id: str) -> None:
    """The notice read and the terms accepted, each with its own version and time; consents stay separate."""
    now = datetime.now(UTC)
    database[ACCOUNT_AGREEMENTS_COLLECTION].insert_one({
        "_id": user_id,
        "privacyNotice": {"version": PRIVACY_NOTICE.version, "status": PRIVACY_NOTICE.status, "acknowledgedAt": now},
        "termsOfUse": {"version": TERMS_OF_USE.version, "status": TERMS_OF_USE.status, "acceptedAt": now},
        # Explicit consents (açık rıza) are per purpose and optional; sign-up asks for none.
        "explicitConsents": [],
    })


class _AddressCounter:
    """The per-address window counter of password reset, applied to sign-up requests."""

    def __init__(self, requests: Any, limit: int) -> None:
        self._requests = requests
        self._settings = SimpleNamespace(max_requests_per_hour=limit)

    def _now(self) -> datetime:
        return datetime.now(UTC)

    def count(self, email: str) -> None:
        key = "register:" + sha256(email.encode()).hexdigest()
        try:
            PasswordResetService._count_request(self, key)  # type: ignore[arg-type]
        except PasswordResetRateLimitedError as limited:
            raise RegistrationRateLimitedError(retry_after=limited.retry_after) from None


@router.get("/auth/sign-up-challenge")
def sign_up_challenge(
    response: Response,
    challenges: SignUpChallengeService = Depends(get_sign_up_challenge_service),
) -> dict[str, Any]:
    """A proof-of-work challenge for holder sign-up (ALTCHA format); stateless until a solution is used."""
    response.headers["Cache-Control"] = "no-store"
    return {"required": challenges.required, **challenges.issue()}


@router.get("/auth/sign-up-documents", response_model=SignUpDocuments)
def sign_up_documents() -> SignUpDocuments:
    """The current notice and terms versions; PLACEHOLDER until legal review."""
    return SignUpDocuments(documents=[
        SignUpDocument(kind=document.kind, version=document.version, status=document.status)
        for document in SIGN_UP_DOCUMENTS
    ])


@router.post("/auth/register", response_model=RegisterResponse, status_code=status.HTTP_202_ACCEPTED)
def register_account(
    payload: RegisterRequest,
    settings: Any = Depends(get_auth_settings),
    users: UserRepository = Depends(get_user_repository),
    hasher: Any = Depends(get_password_hasher),
    manager: Any = Depends(get_mongo_connection_manager),
    audit_events: AuditEventRepository = Depends(get_audit_event_repository),
    verification: EmailVerificationService = Depends(get_email_verification_service),
    notifier: SecurityNotifier = Depends(get_security_notifier),
    dispatcher: Any = Depends(get_notification_dispatcher),
    challenges: SignUpChallengeService = Depends(get_sign_up_challenge_service),
    protection: Any = Depends(get_sign_up_protection_settings),
) -> RegisterResponse:
    if settings.user_provider != "mongodb":
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, detail="Registration needs the persistent account store.")
    if payload.role != "admin" and not _self_registration_enabled(settings):
        raise HTTPException(status.HTTP_403_FORBIDDEN, detail="Registration is closed.")
    email = payload.email.strip().casefold()
    problem = display_name_problem(payload.display_name) or password_problem(payload.password, username=email)
    if not problem and payload.role == "holder":
        problem = agreement_problem(
            privacy_notice_version=payload.privacy_notice_version,
            terms_version=payload.terms_version,
            accepted_terms=payload.accepted_terms,
        )
    if problem:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, detail=problem)
    if payload.role == "holder":
        if payload.website:
            # Honeypot filled in: the usual answer, after the usual work, and nothing is created.
            hasher.hash_password(payload.password)
            return RegisterResponse(message=(_CONFIRM_MESSAGES if verification.required else _MESSAGES)["holder"])
        # Extra layers on top of the gateway's per-IP limit: a solved proof-of-work, then a per-address limit.
        challenges.verify(payload.proof_of_work)
        _AddressCounter(
            manager.database[REGISTRATION_REQUESTS_COLLECTION], protection.max_registrations_per_address_per_hour,
        ).count(email)
    # Fail closed: when addresses must be confirmed but no link can be sent, create no account at all.
    if verification.required and not verification.available:
        raise EmailVerificationUnavailableError()
    # Always hash, so a known address does not answer faster.
    password_hash = hasher.hash_password(payload.password)
    database = manager.database
    granted = Role(payload.role)
    if payload.role == "admin":
        now = datetime.now(UTC)
        claimed = database[INVITATIONS_COLLECTION].find_one_and_update(
            # STEP 5: only an invitation a second administrator approved can be used.
            {"_id": _digest(payload.invitation_code or ""), "email": email, "usedAt": None, "expiresAt": {"$gte": now},
             "approvedBy": {"$ne": None}},
            {"$set": {"usedAt": now}},
        )
        if claimed is None:
            raise HTTPException(status.HTTP_403_FORBIDDEN, detail="This invitation is not valid.")
        # The invitation decides the platform role; invitations made before P-02 carry none and mean admin.
        granted = Role(claimed.get("role") or Role.ADMIN.value)
    response = RegisterResponse(
        message=(_CONFIRM_MESSAGES if verification.required else _MESSAGES)[payload.role]
    )
    if users.get_by_username(email) is not None:
        return response
    user = PersistedUser(
        id=new_object_id(), username=email, display_name=normalized_display_name(payload.display_name),
        roles=(granted,), enabled=True, password_hash=password_hash,
    )
    try:
        users.add(user)
    except DuplicateEntityError:
        return response
    if payload.role == "holder":
        _record_agreements(database, user.id)
    _audit(audit_events, AuditEventType.ACCOUNT_REGISTERED, user.id, user.id)
    if verification.required:
        pending = verification.start(user)
        if pending is not None:
            _audit(audit_events, AuditEventType.EMAIL_VERIFICATION_SENT, user.id, user.id)
            # Off the request path, so the answer takes as long for an address that already exists.
            dispatcher.submit(
                notifier.notify, user.id, NoticeKind.EMAIL_VERIFICATION, link=pending.link, code=pending.code,
            )
    return response


@router.post("/admin/invitations", response_model=InviteResponse, status_code=status.HTTP_201_CREATED)
def invite_administrator(
    payload: InviteRequest,
    principal: AuthenticatedPrincipal = Depends(require_permission(Permission.ADMIN_USERS_WRITE)),
    manager: Any = Depends(get_mongo_connection_manager),
    audit_events: AuditEventRepository = Depends(get_audit_event_repository),
    step_up: StepUpService = Depends(get_step_up_service),
    step_up_token: Annotated[str | None, Header(alias="X-Step-Up-Token")] = None,
) -> InviteResponse:
    """The code is shown once. Only its digest is stored.

    STEP 5: the invitation stays unusable until a second, different administrator approves it
    (``POST /admin/invitations/{id}/approve``), so one account alone cannot create another privileged one.
    """
    email = payload.email.strip().casefold()
    step_up.require(principal, step_up_token, action="admin.invite", resource=email)
    code = secrets.token_urlsafe(32)
    invitation_id = "ainv_" + secrets.token_urlsafe(12)
    expires = datetime.now(UTC) + INVITATION_LIFETIME
    manager.database[INVITATIONS_COLLECTION].insert_one({
        "_id": _digest(code), "invitationId": invitation_id, "email": email, "invitedBy": principal.id,
        "approvedBy": None, "approvedAt": None,
        "expiresAt": expires, "usedAt": None, "createdAt": datetime.now(UTC), "role": payload.role,
    })
    _audit(audit_events, AuditEventType.ADMIN_INVITED, _digest(email), principal.id,
           {"role": payload.role, "invitationId": invitation_id})
    return InviteResponse(invitation_code=code, expires_at=expires, invitation_id=invitation_id)


@router.get("/admin/invitations", response_model=list[PendingInvitation])
def list_admin_invitations(
    principal: AuthenticatedPrincipal = Depends(require_permission(Permission.ADMIN_USERS_WRITE)),
    manager: Any = Depends(get_mongo_connection_manager),
) -> list[PendingInvitation]:
    """Open platform invitations (not used, not expired), so a second administrator can review them."""
    now = datetime.now(UTC)
    rows = manager.database[INVITATIONS_COLLECTION].find(
        {"usedAt": None, "expiresAt": {"$gte": now}, "invitationId": {"$ne": None}})
    return [PendingInvitation(invitation_id=row["invitationId"], email=row["email"], role=row.get("role") or "admin",
                              invited_by=row["invitedBy"], approved_by=row.get("approvedBy"),
                              expires_at=row["expiresAt"]) for row in rows]


@router.post("/admin/invitations/{invitation_id}/approve", response_model=PendingInvitation)
def approve_admin_invitation(
    invitation_id: Annotated[str, Path(pattern=r"^ainv_[A-Za-z0-9_-]{8,40}$")],
    principal: AuthenticatedPrincipal = Depends(require_permission(Permission.ADMIN_USERS_WRITE)),
    manager: Any = Depends(get_mongo_connection_manager),
    audit_events: AuditEventRepository = Depends(get_audit_event_repository),
    step_up: StepUpService = Depends(get_step_up_service),
    step_up_token: Annotated[str | None, Header(alias="X-Step-Up-Token")] = None,
) -> PendingInvitation:
    """The second approval. The inviter cannot approve their own invitation."""
    step_up.require(principal, step_up_token, action="admin.invite.approve", resource=invitation_id)
    collection = manager.database[INVITATIONS_COLLECTION]
    now = datetime.now(UTC)
    row = collection.find_one({"invitationId": invitation_id})
    if row is None or row.get("usedAt") is not None or _aware(row["expiresAt"]) < now:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Invitation not found.")
    if row["invitedBy"] == principal.id:
        raise HTTPException(status.HTTP_403_FORBIDDEN, detail="A second, different administrator must approve.")
    approved = collection.find_one_and_update(
        {"invitationId": invitation_id, "approvedBy": None, "usedAt": None},
        {"$set": {"approvedBy": principal.id, "approvedAt": now}})
    if approved is None:
        raise HTTPException(status.HTTP_409_CONFLICT, detail="This invitation is already approved.")
    _audit(audit_events, AuditEventType.ADMIN_INVITATION_APPROVED, _digest(row["email"]), principal.id,
           {"role": row.get("role") or "admin", "invitationId": invitation_id, "invitedBy": row["invitedBy"]})
    return PendingInvitation(invitation_id=invitation_id, email=row["email"], role=row.get("role") or "admin",
                             invited_by=row["invitedBy"], approved_by=principal.id, expires_at=row["expiresAt"])


def _aware(value: datetime) -> datetime:
    return value if value.tzinfo else value.replace(tzinfo=UTC)
