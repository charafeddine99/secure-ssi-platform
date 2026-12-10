from typing import Any

from pymongo import ASCENDING, DESCENDING, IndexModel
from pymongo.database import Database
from pymongo.errors import OperationFailure, PyMongoError

from app.domain.persistence import PersistenceUnavailableError
from app.infrastructure.persistence.oid4vci_transient_store import (
    OID4VCI_ACCESS_TOKENS_COLLECTION,
    OID4VCI_NONCES_COLLECTION,
)


USERS_COLLECTION = "users"
CREDENTIALS_COLLECTION = "credentials"
AUDIT_EVENTS_COLLECTION = "audit_events"
STATUS_LIST_ENTRIES_COLLECTION = "credential_status_entries"
STATUS_LISTS_COLLECTION = "status_lists"
AUDIT_OUTBOX_COLLECTION = "audit_outbox"
PRESENTATIONS_COLLECTION = "presentations"
HOLDER_WALLETS_COLLECTION = "holder_wallets"
PRESENTATION_CHALLENGES_COLLECTION = "presentation_challenges"
MANAGED_KEYS_COLLECTION = "managed_keys"
CREDENTIAL_OFFERS_COLLECTION = "credential_offers"
VERIFICATION_SESSIONS_COLLECTION = "verification_sessions"
BLOCKCHAIN_ANCHORS_COLLECTION = "blockchain_anchors"
TRUST_REGISTRY_COLLECTION = "trust_registry"
WALLET_BACKUPS_COLLECTION = "wallet_backups"
WALLET_RESTORE_JOBS_COLLECTION = "wallet_restore_jobs"
PLATFORM_BACKUPS_COLLECTION = "platform_backups"
# Collections owned by step_up_service / webauthn_service (names must match theirs).
STEP_UP_TOKENS_TTL_COLLECTION = "step_up_tokens"
WEBAUTHN_CHALLENGES_TTL_COLLECTION = "webauthn_challenges"
TRANSIENT_TTL_INDEX = IndexModel([("expiresAt", ASCENDING)], expireAfterSeconds=0, name="ttl_expires_at")

USER_INDEXES = (
    IndexModel(
        [("username", ASCENDING)],
        unique=True,
        name="uq_users_username",
    ),
    IndexModel(
        [("createdAt", DESCENDING)],
        name="ix_users_created_at",
    ),
)

CREDENTIAL_INDEXES = (
    IndexModel(
        [("credentialId", ASCENDING)],
        unique=True,
        name="uq_credentials_credential_id",
    ),
    IndexModel(
        [("issuerDid", ASCENDING)],
        name="ix_credentials_issuer_did",
    ),
    IndexModel(
        [("holderDid", ASCENDING)],
        name="ix_credentials_holder_did",
    ),
    IndexModel(
        [("status", ASCENDING)],
        name="ix_credentials_status",
    ),
    IndexModel(
        [("createdAt", DESCENDING)],
        name="ix_credentials_created_at",
    ),
    IndexModel(
        [("statusListId", ASCENDING), ("status", ASCENDING)],
        name="ix_credentials_status_list_status",
    ),
    IndexModel(
        [("statusListId", ASCENDING), ("statusListIndex", ASCENDING)],
        unique=True,
        partialFilterExpression={
            "statusListId": {"$type": "string"},
            "statusListIndex": {"$type": "number"},
        },
        name="uq_credentials_status_list_index",
    ),
    IndexModel(
        [
            ("walletId", ASCENDING),
            ("ownerUserId", ASCENDING),
            ("createdAt", DESCENDING),
        ],
        name="ix_credentials_wallet_owner_created_at",
    ),
)

AUDIT_EVENT_INDEXES = (
    IndexModel(
        [("chainSeq", ASCENDING)],
        unique=True,
        partialFilterExpression={"chainSeq": {"$exists": True}},
        name="uq_audit_events_chain_seq",
    ),
    IndexModel(
        [("createdAt", DESCENDING)],
        name="ix_audit_events_created_at",
    ),
    IndexModel(
        [("actorId", ASCENDING), ("createdAt", DESCENDING)],
        name="ix_audit_events_actor_created_at",
    ),
    IndexModel(
        [("subjectId", ASCENDING), ("createdAt", DESCENDING)],
        name="ix_audit_events_subject_created_at",
    ),
    IndexModel(
        [("eventType", ASCENDING), ("createdAt", DESCENDING)],
        name="ix_audit_events_type_created_at",
    ),
    # P-03: an organization's own audit view reads only events tagged with its id.
    IndexModel(
        [("metadata.organizationId", ASCENDING), ("createdAt", DESCENDING)],
        partialFilterExpression={"metadata.organizationId": {"$exists": True}},
        name="ix_audit_events_organization_created_at",
    ),
    # TASK 13: verification events reached through an organization's own sessions.
    IndexModel(
        [("metadata.session_id", ASCENDING), ("createdAt", DESCENDING)],
        partialFilterExpression={"metadata.session_id": {"$exists": True}},
        name="ix_audit_events_session_created",
    ),
)

STATUS_LIST_ENTRY_INDEXES = (
    IndexModel(
        [("credentialId", ASCENDING)],
        unique=True,
        name="uq_status_entries_credential_id",
    ),
    IndexModel(
        [("statusListId", ASCENDING), ("statusListIndex", ASCENDING)],
        unique=True,
        name="uq_status_entries_list_index",
    ),
    IndexModel(
        [("issuerDid", ASCENDING), ("statusPurpose", ASCENDING)],
        name="ix_status_entries_issuer_purpose",
    ),
)

STATUS_LIST_INDEXES = (
    IndexModel(
        [("statusListId", ASCENDING)],
        unique=True,
        name="uq_status_lists_status_list_id",
    ),
    IndexModel(
        [("issuerDid", ASCENDING), ("statusPurpose", ASCENDING)],
        name="ix_status_lists_issuer_purpose",
    ),
    IndexModel(
        [("updatedAt", DESCENDING)],
        name="ix_status_lists_updated_at",
    ),
)

AUDIT_OUTBOX_INDEXES = (
    IndexModel(
        [("status", ASCENDING), ("availableAt", ASCENDING)],
        name="ix_audit_outbox_delivery",
    ),
    IndexModel(
        [("aggregateType", ASCENDING), ("aggregateId", ASCENDING)],
        name="ix_audit_outbox_aggregate",
    ),
)

PRESENTATION_INDEXES = (
    IndexModel(
        [("presentationId", ASCENDING)],
        unique=True,
        name="uq_presentations_presentation_id",
    ),
    IndexModel(
        [("challenge", ASCENDING), ("domain", ASCENDING)],
        unique=True,
        name="uq_presentations_challenge_domain",
    ),
    IndexModel(
        [("holderDid", ASCENDING), ("createdAt", DESCENDING)],
        name="ix_presentations_holder_created_at",
    ),
    IndexModel(
        [("verificationResult", ASCENDING)],
        name="ix_presentations_verification_result",
    ),
    IndexModel(
        [("expiresAt", ASCENDING)],
        name="ix_presentations_expires_at",
    ),
    IndexModel(
        [("walletId", ASCENDING), ("ownerUserId", ASCENDING)],
        name="ix_presentations_wallet_owner",
    ),
    IndexModel(
        [
            ("verificationResult", ASCENDING),
            ("processingStartedAt", ASCENDING),
        ],
        name="ix_presentations_stale_processing",
    ),
)

HOLDER_WALLET_INDEXES = (
    IndexModel(
        [("walletId", ASCENDING)],
        unique=True,
        name="uq_holder_wallets_wallet_id",
    ),
    IndexModel(
        [("keyReference", ASCENDING)],
        unique=True,
        name="uq_holder_wallets_key_reference",
    ),
    IndexModel(
        [("holderDid", ASCENDING)],
        unique=True,
        partialFilterExpression={
            "status": "ACTIVE",
            "deletedAt": None,
        },
        name="uq_holder_wallets_active_holder_did",
    ),
    IndexModel(
        [
            ("ownerUserId", ASCENDING),
            ("status", ASCENDING),
            ("createdAt", DESCENDING),
        ],
        name="ix_holder_wallets_owner_status",
    ),
)

PRESENTATION_CHALLENGE_INDEXES = (
    IndexModel(
        [("challengeId", ASCENDING)],
        unique=True,
        name="uq_presentation_challenges_challenge_id",
    ),
    IndexModel(
        [("challenge", ASCENDING)],
        unique=True,
        name="uq_presentation_challenges_challenge",
    ),
    IndexModel(
        [("expiresAt", ASCENDING)],
        name="ix_presentation_challenges_expires_at",
    ),
    IndexModel(
        [("status", ASCENDING), ("expiresAt", ASCENDING)],
        name="ix_presentation_challenges_status_expires",
    ),
    IndexModel(
        [("issuedBy", ASCENDING), ("issuedAt", DESCENDING)],
        name="ix_presentation_challenges_issuer_created_at",
    ),
    # Unused challenges only: purgeAfter is expiry + one day, and null once consumed (TTL skips it).
    # Records written before this index have no purgeAfter and are left as they are.
    IndexModel(
        [("purgeAfter", ASCENDING)],
        expireAfterSeconds=0,
        name="ttl_presentation_challenges_unused",
    ),
)

MANAGED_KEY_INDEXES = (
    IndexModel(
        [("keyId", ASCENDING)],
        unique=True,
        name="uq_managed_keys_key_id",
    ),
    IndexModel(
        [("provider", ASCENDING), ("providerKeyReference", ASCENDING)],
        unique=True,
        partialFilterExpression={
            "providerKeyReference": {"$type": "string"},
        },
        name="uq_managed_keys_provider_reference",
    ),
    IndexModel(
        [
            ("walletId", ASCENDING),
            ("purpose", ASCENDING),
            ("keyVersion", ASCENDING),
        ],
        unique=True,
        name="uq_managed_keys_wallet_purpose_version",
    ),
    IndexModel(
        [("walletId", ASCENDING), ("purpose", ASCENDING), ("state", ASCENDING)],
        name="ix_managed_keys_wallet_purpose_state",
    ),
    IndexModel(
        [("walletId", ASCENDING), ("purpose", ASCENDING), ("state", ASCENDING)],
        unique=True,
        partialFilterExpression={"state": "ACTIVE"},
        name="uq_managed_keys_active_wallet_purpose",
    ),
    IndexModel(
        [("holderDid", ASCENDING), ("purpose", ASCENDING), ("state", ASCENDING)],
        name="ix_managed_keys_holder_purpose_state",
    ),
    IndexModel(
        [("ownerUserId", ASCENDING), ("createdAt", DESCENDING)],
        name="ix_managed_keys_owner_created",
    ),
    IndexModel(
        [("predecessorKeyId", ASCENDING)],
        name="ix_managed_keys_predecessor",
    ),
    IndexModel(
        [("successorKeyId", ASCENDING)],
        name="ix_managed_keys_successor",
    ),
    IndexModel(
        [("state", ASCENDING), ("updatedAt", ASCENDING)],
        name="ix_managed_keys_state_updated",
    ),
    IndexModel(
        [("state", ASCENDING), ("rotatedAt", ASCENDING)],
        name="ix_managed_keys_stale_rotation",
    ),
    IndexModel(
        [("state", ASCENDING), ("destructionScheduledAt", ASCENDING)],
        name="ix_managed_keys_destruction_due",
    ),
    IndexModel(
        [
            ("walletId", ASCENDING),
            ("purpose", ASCENDING),
            ("idempotencyKeyHash", ASCENDING),
        ],
        unique=True,
        partialFilterExpression={
            "idempotencyKeyHash": {"$type": "string"},
        },
        name="uq_managed_keys_idempotency",
    ),
    IndexModel(
        [("verificationMethod", ASCENDING)],
        unique=True,
        partialFilterExpression={
            "verificationMethod": {"$type": "string"},
        },
        name="uq_managed_keys_verification_method",
    ),
)

CREDENTIAL_OFFER_INDEXES = (
    IndexModel(
        [("offerId", ASCENDING)],
        unique=True,
        name="uq_credential_offers_offer_id",
    ),
    IndexModel(
        [("issuerDid", ASCENDING)],
        name="ix_credential_offers_issuer_did",
    ),
    IndexModel(
        [("preAuthorizedCode", ASCENDING)],
        name="ix_credential_offers_pre_auth_code",
    ),
    IndexModel(
        [("status", ASCENDING)],
        name="ix_credential_offers_status",
    ),
    IndexModel(
        [("createdAt", DESCENDING)],
        name="ix_credential_offers_created_at",
    ),
)

VERIFICATION_SESSION_INDEXES = (
    IndexModel(
        [("sessionId", ASCENDING)],
        unique=True,
        name="uq_verification_sessions_session_id",
    ),
    IndexModel(
        [("nonce", ASCENDING)],
        name="ix_verification_sessions_nonce",
    ),
    IndexModel(
        [("verifierDid", ASCENDING)],
        name="ix_verification_sessions_verifier_did",
    ),
    # TASK 13: an organization's audit view finds the sessions it owns.
    IndexModel(
        [("ownerUserId", ASCENDING), ("createdAt", DESCENDING)],
        name="ix_verification_sessions_owner_created",
    ),
    IndexModel(
        [("status", ASCENDING)],
        name="ix_verification_sessions_status",
    ),
    IndexModel(
        [("createdAt", DESCENDING)],
        name="ix_verification_sessions_created_at",
    ),
)

BLOCKCHAIN_ANCHOR_INDEXES = (
    IndexModel(
        [("anchorId", ASCENDING)],
        unique=True,
        name="uq_blockchain_anchors_anchor_id",
    ),
    IndexModel(
        [("eventHash", ASCENDING)],
        name="ix_blockchain_anchors_event_hash",
    ),
    IndexModel(
        [("subjectId", ASCENDING)],
        name="ix_blockchain_anchors_subject_id",
    ),
    IndexModel(
        [("status", ASCENDING)],
        name="ix_blockchain_anchors_status",
    ),
    IndexModel(
        [("createdAt", DESCENDING)],
        name="ix_blockchain_anchors_created_at",
    ),
)

TRUST_REGISTRY_INDEXES = (
    IndexModel(
        [("issuerDid", ASCENDING)],
        unique=True,
        name="uq_trust_registry_issuer_did",
    ),
    IndexModel(
        [("trustStatus", ASCENDING)],
        name="ix_trust_registry_status",
    ),
    IndexModel(
        [("validUntil", ASCENDING)],
        name="ix_trust_registry_valid_until",
    ),
    IndexModel(
        [("createdAt", DESCENDING)],
        name="ix_trust_registry_created_at",
    ),
)


WALLET_BACKUP_INDEXES = (
    IndexModel([("backupId", ASCENDING)], unique=True, name="uq_wallet_backups_backup_id"),
    IndexModel(
        [("walletId", ASCENDING), ("ownerUserId", ASCENDING), ("createdAt", DESCENDING)],
        name="ix_wallet_backups_wallet_owner_created",
    ),
)
WALLET_RESTORE_JOB_INDEXES = (
    IndexModel([("restoreId", ASCENDING)], unique=True, name="uq_wallet_restore_jobs_restore_id"),
    IndexModel(
        [("walletId", ASCENDING), ("idempotencyKeyHash", ASCENDING)],
        unique=True,
        name="uq_wallet_restore_jobs_wallet_idempotency",
    ),
)
PLATFORM_BACKUP_INDEXES = (
    IndexModel([("backupId", ASCENDING)], unique=True, name="uq_platform_backups_backup_id"),
    IndexModel([("createdAt", DESCENDING)], name="ix_platform_backups_created"),
    IndexModel([("status", ASCENDING), ("expiresAt", ASCENDING)], name="ix_platform_backups_retention"),
)


def ensure_mongo_indexes(database: Database[dict[str, Any]]) -> None:
    try:
        _drop_deprecated_index(
            database[STATUS_LISTS_COLLECTION],
            "uq_status_lists_issuer_purpose",
        )
        database[USERS_COLLECTION].create_indexes(list(USER_INDEXES))
        database[CREDENTIALS_COLLECTION].create_indexes(
            list(CREDENTIAL_INDEXES)
        )
        database[AUDIT_EVENTS_COLLECTION].create_indexes(
            list(AUDIT_EVENT_INDEXES)
        )
        database[STATUS_LIST_ENTRIES_COLLECTION].create_indexes(
            list(STATUS_LIST_ENTRY_INDEXES)
        )
        database[STATUS_LISTS_COLLECTION].create_indexes(
            list(STATUS_LIST_INDEXES)
        )
        database[AUDIT_OUTBOX_COLLECTION].create_indexes(
            list(AUDIT_OUTBOX_INDEXES)
        )
        database[PRESENTATIONS_COLLECTION].create_indexes(
            list(PRESENTATION_INDEXES)
        )
        database[HOLDER_WALLETS_COLLECTION].create_indexes(
            list(HOLDER_WALLET_INDEXES)
        )
        database[PRESENTATION_CHALLENGES_COLLECTION].create_indexes(
            list(PRESENTATION_CHALLENGE_INDEXES)
        )
        database[MANAGED_KEYS_COLLECTION].create_indexes(
            list(MANAGED_KEY_INDEXES)
        )
        database[CREDENTIAL_OFFERS_COLLECTION].create_indexes(
            list(CREDENTIAL_OFFER_INDEXES)
        )
        database[VERIFICATION_SESSIONS_COLLECTION].create_indexes(
            list(VERIFICATION_SESSION_INDEXES)
        )
        database[BLOCKCHAIN_ANCHORS_COLLECTION].create_indexes(
            list(BLOCKCHAIN_ANCHOR_INDEXES)
        )
        database[TRUST_REGISTRY_COLLECTION].create_indexes(
            list(TRUST_REGISTRY_INDEXES)
        )
        database[WALLET_BACKUPS_COLLECTION].create_indexes(list(WALLET_BACKUP_INDEXES))
        database[WALLET_RESTORE_JOBS_COLLECTION].create_indexes(
            list(WALLET_RESTORE_JOB_INDEXES)
        )
        database[PLATFORM_BACKUPS_COLLECTION].create_indexes(list(PLATFORM_BACKUP_INDEXES))
        # SEC-02: single-use security records expire by themselves. OID4VCI nonces and access
        # tokens; used step-up token ids (kept only until the token itself expires); WebAuthn
        # challenges (one per session and purpose, useless after their expiry).
        for name in (
            OID4VCI_NONCES_COLLECTION,
            OID4VCI_ACCESS_TOKENS_COLLECTION,
            STEP_UP_TOKENS_TTL_COLLECTION,
            WEBAUTHN_CHALLENGES_TTL_COLLECTION,
        ):
            database[name].create_indexes([TRANSIENT_TTL_INDEX])
    except PyMongoError as error:
        raise PersistenceUnavailableError(
            "MongoDB indexes could not be ensured."
        ) from error


def _drop_deprecated_index(
    collection: Any,
    index_name: str,
) -> None:
    drop_index = getattr(collection, "drop_index", None)
    if drop_index is None:
        return
    try:
        drop_index(index_name)
    except OperationFailure as error:
        if error.code != 27:
            raise
