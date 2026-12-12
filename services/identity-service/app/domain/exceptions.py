class CredentialProofError(Exception):
    """Base class for controlled credential proof failures."""


class CanonicalizationError(CredentialProofError):
    """The document cannot be represented by the RFC 8785 profile."""


class UnknownIssuerError(CredentialProofError):
    """The local key provider does not support the requested issuer."""


class UnknownVerificationMethodError(CredentialProofError):
    """The local key provider does not expose the requested public key."""


class ExistingProofError(CredentialProofError):
    """An unsigned credential was required but a proof was already present."""


class InvalidSigningTimeError(CredentialProofError):
    """The signing time is missing timezone information or is malformed."""


class SigningError(CredentialProofError):
    """The signing adapter could not produce a valid Ed25519 signature."""


class KeyMaterialError(CredentialProofError):
    """Synthetic key material does not match the configured public profile."""


class VerificationInfrastructureError(CredentialProofError):
    """A verifier dependency failed unexpectedly."""


class AuthenticationError(Exception):
    """Base class for controlled authentication and authorization failures."""


class AuthenticationRequiredError(AuthenticationError):
    """A protected operation was requested without Bearer authentication."""


class InvalidCredentialsError(AuthenticationError):
    """The supplied login credentials cannot authenticate a local user."""


class LoginThrottledError(AuthenticationError):
    """Too many consecutive failed sign-ins for one username; retry later.

    Raised the same way for existing and unknown usernames, so it reveals nothing
    about which accounts exist.
    """

    def __init__(self, retry_after: int) -> None:
        super().__init__("Too many sign-in attempts. Try again later.")
        self.retry_after = max(1, int(retry_after))


class InvalidAccessTokenError(AuthenticationError):
    """An access token is malformed, untrusted, or inconsistent."""


class AccessTokenExpiredError(InvalidAccessTokenError):
    """The access token is past its expiration time."""


class AccessTokenNotActiveError(InvalidAccessTokenError):
    """The access token cannot be used at the current time."""


class AccessTokenInvalidIssuerError(InvalidAccessTokenError):
    """The access token issuer is not the configured local issuer."""


class AccessTokenInvalidAudienceError(InvalidAccessTokenError):
    """The access token audience does not target this service."""


class AccessTokenInvalidUseError(InvalidAccessTokenError):
    """The token is not an access token."""


class AccessTokenRevokedError(InvalidAccessTokenError):
    """The access token has been explicitly revoked or blacklisted."""


class UserNotFoundError(AuthenticationError):
    """A signed token subject is not present in the current local registry."""


class UserDisabledError(AuthenticationError):
    """The current local user is disabled."""


class PermissionDeniedError(AuthenticationError):
    """An authenticated principal lacks a required permission."""


class AuthConfigurationError(AuthenticationError):
    """Authentication configuration is unsafe or incomplete."""


class InvalidRoleError(ValueError):
    """A role value is outside the closed local RBAC allowlist."""


class AccountSecurityError(Exception):
    """A controlled refusal in password reset, authenticator management or sign-in throttling.

    Subclasses fix the HTTP status, a stable code and a message that is safe to show; nothing in them names an
    account, an address or a credential.
    """

    status_code = 400
    code = "ACCOUNT_SECURITY_ERROR"
    message = "The request was refused."

    def __init__(self, message: str | None = None, *, retry_after: int | None = None) -> None:
        super().__init__(message or self.message)
        if message:
            self.message = message
        self.retry_after = None if retry_after is None else max(1, int(retry_after))


class PasswordResetUnavailableError(AccountSecurityError):
    status_code = 503
    code = "PASSWORD_RESET_UNAVAILABLE"
    message = "Password reset by e-mail is not available on this deployment."


class PasswordResetTokenInvalidError(AccountSecurityError):
    status_code = 400
    code = "PASSWORD_RESET_LINK_INVALID"
    message = "This reset link is invalid, already used or expired. Ask for a new one."


class PasswordResetRateLimitedError(AccountSecurityError):
    status_code = 429
    code = "PASSWORD_RESET_RATE_LIMITED"
    message = "Too many reset requests for this address. Try again later."


class EmailVerificationUnavailableError(AccountSecurityError):
    status_code = 503
    code = "EMAIL_VERIFICATION_UNAVAILABLE"
    message = "E-mail verification is required but e-mail cannot be sent on this deployment."


class EmailVerificationTokenInvalidError(AccountSecurityError):
    status_code = 400
    code = "EMAIL_VERIFICATION_LINK_INVALID"
    message = "This confirmation code or link is invalid, already used or expired. Ask for a new one."


class EmailVerificationRateLimitedError(AccountSecurityError):
    status_code = 429
    code = "EMAIL_VERIFICATION_RATE_LIMITED"
    message = "Too many confirmation e-mails for this address. Try again later."


class SignUpChallengeInvalidError(AccountSecurityError):
    status_code = 400
    code = "SIGN_UP_CHALLENGE_INVALID"
    message = "The anti-automation check was missing, expired or already used. Reload the page and try again."


class RegistrationRateLimitedError(AccountSecurityError):
    status_code = 429
    code = "REGISTRATION_RATE_LIMITED"
    message = "Too many sign-up attempts for this address. Try again later."


class EmailNotVerifiedError(AccountSecurityError):
    status_code = 403
    code = "EMAIL_NOT_VERIFIED"
    message = "Confirm your e-mail address with the link we sent you, then sign in."


class PasswordPolicyError(AccountSecurityError):
    status_code = 422
    code = "PASSWORD_POLICY_FAILED"
    message = "The new password does not meet the password policy."


class LoginThrottleUnavailableError(AccountSecurityError):
    """The sign-in throttle store cannot be read and the deployment chose to refuse sign-in meanwhile."""

    status_code = 503
    code = "SIGN_IN_TEMPORARILY_UNAVAILABLE"
    message = "Sign-in is temporarily unavailable. Try again shortly."


class AuthenticatorNotFoundError(AccountSecurityError):
    status_code = 404
    code = "AUTHENTICATOR_NOT_FOUND"
    message = "This security key is not registered to your account."


class LastFactorError(AccountSecurityError):
    status_code = 409
    code = "LAST_AUTHENTICATOR"
    message = (
        "This is your last security key or authenticator. Add another one before you remove it, "
        "so your account keeps a second factor."
    )


class FactorStateConflictError(AccountSecurityError):
    status_code = 409
    code = "AUTHENTICATORS_CHANGED"
    message = "Your security keys changed while this request ran. Reload and try again."
