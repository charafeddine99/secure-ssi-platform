"""Indexes for the password-reset, security-notice and authenticator-management collections.

Only new collections are touched. Every record that is not needed for long expires by itself (TTL), so
reset tokens, request counters and notice records do not pile up.
"""

from typing import Any

from pymongo import ASCENDING, DESCENDING, IndexModel
from pymongo.errors import PyMongoError

from app.application.services.email_verification_service import (
    EMAIL_VERIFICATION_REQUESTS_COLLECTION,
    EMAIL_VERIFICATION_TOKENS_COLLECTION,
)
from app.application.services.password_reset_service import (
    ACCOUNT_SECURITY_STATE_COLLECTION,
    PASSWORD_RESET_REQUESTS_COLLECTION,
    PASSWORD_RESET_TOKENS_COLLECTION,
)
from app.application.services.security_notifications import SECURITY_NOTIFICATIONS_COLLECTION
from app.application.services.sign_up_challenge_service import (
    REGISTRATION_REQUESTS_COLLECTION,
    SIGN_UP_CHALLENGES_USED_COLLECTION,
)
from app.domain.persistence import PersistenceUnavailableError

ACCOUNT_SECURITY_INDEXES: dict[str, tuple[IndexModel, ...]] = {
    PASSWORD_RESET_TOKENS_COLLECTION: (
        IndexModel([("tokenHash", ASCENDING)], unique=True, name="uq_password_reset_token_hash"),
        IndexModel([("expiresAt", ASCENDING)], expireAfterSeconds=0, name="ttl_password_reset_tokens"),
    ),
    PASSWORD_RESET_REQUESTS_COLLECTION: (
        IndexModel([("expiresAt", ASCENDING)], expireAfterSeconds=0, name="ttl_password_reset_requests"),
    ),
    SECURITY_NOTIFICATIONS_COLLECTION: (
        IndexModel([("userId", ASCENDING), ("kind", ASCENDING), ("createdAt", DESCENDING)],
                   name="ix_security_notifications_user_kind_created"),
        IndexModel([("expiresAt", ASCENDING)], expireAfterSeconds=0, name="ttl_security_notifications"),
    ),
    EMAIL_VERIFICATION_TOKENS_COLLECTION: (
        IndexModel([("tokenHash", ASCENDING)], unique=True, name="uq_email_verification_token_hash"),
        IndexModel([("expiresAt", ASCENDING)], expireAfterSeconds=0, name="ttl_email_verification_tokens"),
    ),
    EMAIL_VERIFICATION_REQUESTS_COLLECTION: (
        IndexModel([("expiresAt", ASCENDING)], expireAfterSeconds=0, name="ttl_email_verification_requests"),
    ),
    ACCOUNT_SECURITY_STATE_COLLECTION: (
        IndexModel([("expiresAt", ASCENDING)], expireAfterSeconds=0, name="ttl_account_security_state"),
    ),
    # Holder sign-up protection: used proof-of-work solutions and per-address sign-up counters.
    SIGN_UP_CHALLENGES_USED_COLLECTION: (
        IndexModel([("expiresAt", ASCENDING)], expireAfterSeconds=0, name="ttl_sign_up_challenges_used"),
    ),
    REGISTRATION_REQUESTS_COLLECTION: (
        IndexModel([("expiresAt", ASCENDING)], expireAfterSeconds=0, name="ttl_registration_requests"),
    ),
}


def ensure_account_security_indexes(database: Any) -> None:
    try:
        for collection, indexes in ACCOUNT_SECURITY_INDEXES.items():
            database[collection].create_indexes(list(indexes))
    except PyMongoError as error:
        raise PersistenceUnavailableError("Account security indexes could not be ensured.") from error
