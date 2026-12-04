"""
Offline demo fixture seeder for identity-service.

Called during application lifespan when IDENTITY_MONGO_ENABLED=false so that
local development sees a working holder wallet with a real managed Ed25519 key
and a cryptographically signed UniversityAffiliationCredential — without
requiring MongoDB or Docker.

Constraints preserved:
  - No MongoDB required.
  - Uses the real HolderWalletService and CredentialIssuanceService so stored
    documents match repository mappers and cryptographic verification passes.
  - All synthetic demo issuers remain clearly labelled [DEMO ENVIRONMENT].
  - Idempotent: calling seed_offline_demo_fixtures() twice is safe.
"""
from __future__ import annotations

import logging
from datetime import UTC, datetime, timedelta
from typing import Any

from bson import ObjectId

from app.application.services.credential_api_service import CredentialApiService
from app.application.services.credential_issuance_service import (
    CredentialIssuanceService,
)
from app.application.services.credential_proof_service import (
    CredentialProofService,
)
from app.application.services.holder_wallet_service import HolderWalletService
from app.infrastructure.crypto.local_issuer_signing_service import (
    LocalIssuerSigningService,
)
from app.infrastructure.persistence.holder_wallet_repositories import (
    MongoHolderWalletRepository,
)
from app.infrastructure.persistence.indexes import (
    CREDENTIALS_COLLECTION,
    HOLDER_WALLETS_COLLECTION,
    STATUS_LIST_ENTRIES_COLLECTION,
    TRUST_REGISTRY_COLLECTION,
)
from app.infrastructure.persistence.issuance_repository import (
    MongoCredentialIssuanceRepository,
)
from app.infrastructure.persistence.mappers import new_object_id
from app.infrastructure.persistence.repositories import MongoCredentialRepository
from app.infrastructure.persistence.status_list_repositories import (
    MongoCredentialStatusEntryRepository,
)

_logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Deterministic constants for offline local-dev seeding
# ---------------------------------------------------------------------------
DEMO_HOLDER_USER_ID = "usr_local_holder"
DEMO_HOLDER_WALLET_ID = "wallet_local_holder_001"
DEMO_HOLDER_KEY_REF = "local-dev:wallet:demo-holder-ed25519-001"

DEMO_ISSUER_DID = "did:web:issuer.example"
DEMO_ISSUER_USER_ID = "usr_local_issuer"
DEMO_ISSUER_NAME = "Demo University Authority [DEMO ENVIRONMENT]"

DEMO_VC_ID = "urn:uuid:00000000-0000-4000-8000-000000000001"


class _DatabaseManagerAdapter:
    """Lightweight manager shim so service builders target the passed database."""

    def __init__(self, database: Any) -> None:
        self.database = database


def seed_offline_demo_fixtures(database: Any) -> None:
    """
    Idempotently seed offline local-dev fixtures into *database* (MemoryDatabase).
    Creates a real managed-key holder wallet (`wallet_local_holder_001`),
    a cryptographically signed UniversityAffiliationCredential bound to that
    wallet, and the demo Trust Registry issuers.
    """
    if database[HOLDER_WALLETS_COLLECTION].find_one(
        {"walletId": DEMO_HOLDER_WALLET_ID}
    ):
        _logger.debug("Offline demo fixtures already present — skipping seed.")
        return

    _logger.info(
        "Seeding offline demo fixtures (wallet=%s, vc=%s)",
        DEMO_HOLDER_WALLET_ID,
        DEMO_VC_ID,
    )

    now = datetime.now(UTC)
    future = now + timedelta(days=365)

    # 1. Trust registry entries (demo issuers, including did:web:issuer.example)
    _seed_trust_registry(database, now, future)

    # 2. Holder wallet with a real managed Ed25519 key + real signed VC
    _seed_holder_wallet_and_credential(database, now, future)

    _logger.info("Offline demo fixtures seeded successfully.")


def _seed_holder_wallet_and_credential(
    database: Any,
    now: datetime,
    future: datetime,
) -> None:
    # Imported lazily to avoid circular imports during module initialization.
    from app.api.v1 import dependencies as deps

    adapter = _DatabaseManagerAdapter(database)
    clock = deps.get_clock()
    wallet_repository = MongoHolderWalletRepository(
        database[HOLDER_WALLETS_COLLECTION]
    )
    credential_repository = MongoCredentialRepository(
        database[CREDENTIALS_COLLECTION]
    )
    audit_delivery = deps.build_audit_outbox_delivery_service(
        adapter,  # type: ignore[arg-type]
        settings=deps.get_audit_outbox_settings(),
        clock=clock,
    )
    managed_keys = deps.build_managed_key_service(
        adapter,  # type: ignore[arg-type]
        settings=deps.get_key_management_settings(),
        audit_settings=deps.get_audit_outbox_settings(),
        clock=clock,
    )
    wallet_service = HolderWalletService(
        wallet_repository=wallet_repository,
        credential_repository=credential_repository,
        key_provider=deps._HOLDER_KEY_PROVIDER,
        audit_delivery_service=audit_delivery,
        clock=clock,
        storage_id_generator=new_object_id,
        wallet_id_generator=lambda: DEMO_HOLDER_WALLET_ID,
        key_reference_generator=lambda: DEMO_HOLDER_KEY_REF,
        metrics=deps.INTERNAL_METRICS,
        initial_key_provisioner=managed_keys,
    )
    wallet = wallet_service.create(
        owner_user_id=DEMO_HOLDER_USER_ID,
        correlation_id="offline-demo-seed-wallet",
    )

    issuance_repository = MongoCredentialIssuanceRepository(
        database[CREDENTIALS_COLLECTION]
    )
    entry_repository = MongoCredentialStatusEntryRepository(
        database[STATUS_LIST_ENTRIES_COLLECTION],
        database[CREDENTIALS_COLLECTION],
    )
    proof_service = CredentialProofService(
        validator=deps._VALIDATOR,
        canonicalizer=deps._CANONICALIZER,
        signer=deps._SIGNER,
        key_provider=deps._KEY_PROVIDER,
        did_resolver=deps._DID_RESOLVER,
        clock=clock,
    )
    signing_service = LocalIssuerSigningService(
        proof_service=proof_service,
        key_provider=deps._KEY_PROVIDER,
    )
    issuance_service = CredentialIssuanceService(
        validator=deps._VALIDATOR,
        signer=signing_service,
        issuance_repository=issuance_repository,
        entry_repository=entry_repository,
        canonicalizer=deps._CANONICALIZER,
        settings=deps.get_status_list_settings(),
        clock=clock,
        id_generator=new_object_id,
        metrics=deps.INTERNAL_METRICS,
        wallet_repository=wallet_repository,
    )
    credential_api_service = CredentialApiService(
        validator=deps._VALIDATOR,
        proof_service=proof_service,
        issuance_service=issuance_service,
    )

    valid_from = now.replace(microsecond=0).isoformat().replace("+00:00", "Z")
    valid_until = future.replace(microsecond=0).isoformat().replace("+00:00", "Z")
    unsigned_vc: dict[str, Any] = {
        "@context": [
            "https://www.w3.org/ns/credentials/v2",
            "https://secure-ssi.example/contexts/university-affiliation/v1",
        ],
        "id": DEMO_VC_ID,
        "type": ["VerifiableCredential", "UniversityAffiliationCredential"],
        "issuer": DEMO_ISSUER_DID,
        "validFrom": valid_from,
        "validUntil": valid_until,
        "credentialSubject": {
            "id": wallet.holder_did,
            "affiliation": "student",
            "programCode": "SYN-CS-301",
            "degree": "Bachelor of Science",
            "graduationYear": now.year + 1,
        },
    }
    credential_api_service.sign_credential(unsigned_vc)


def _seed_trust_registry(
    database: Any,
    now: datetime,
    expires_at: datetime,
) -> None:
    issuers = [
        {
            "issuerDid": DEMO_ISSUER_DID,
            "name": DEMO_ISSUER_NAME,
            "organization": "Demo Technical University",
            "credentialTypes": [
                "UniversityAffiliationCredential",
                "QualifiedElectronicAttestationCredential",
            ],
            "trustStatus": "TRUSTED",
            "assuranceLevel": "HIGH",
            "validUntil": expires_at.isoformat(),
        },
        {
            "issuerDid": "did:web:health-authority.demo",
            "name": "Demo National Health Authority [DEMO ENVIRONMENT]",
            "organization": "Demo Ministry of Health",
            "credentialTypes": ["HealthCredential", "VaccinationRecord"],
            "trustStatus": "TRUSTED",
            "assuranceLevel": "HIGH",
            "validUntil": expires_at.isoformat(),
        },
        {
            "issuerDid": "did:web:government.demo",
            "name": "Demo Government Identity Service [DEMO ENVIRONMENT]",
            "organization": "Demo National Identity Authority",
            "credentialTypes": ["NationalIdCredential", "ResidencePermit"],
            "trustStatus": "TRUSTED",
            "assuranceLevel": "VERY_HIGH",
            "validUntil": expires_at.isoformat(),
        },
    ]
    for issuer in issuers:
        collection = database[TRUST_REGISTRY_COLLECTION]
        existing = collection.find_one({"issuerDid": issuer["issuerDid"]})
        if existing:
            continue
        record_id = str(ObjectId())
        collection.insert_one({
            "_id": ObjectId(record_id),
            "recordId": record_id,
            "issuerDid": issuer["issuerDid"],
            "organizationName": issuer["organization"],
            "trustStatus": "active",
            "roles": ["issuer"],
            "permittedCredentialTypes": issuer["credentialTypes"],
            "validFrom": now,
            "validUntil": expires_at,
            "trustSource": "OFFLINE_DEMO_FIXTURE",
            "trustAnchor": None,
            "createdAt": now,
            "updatedAt": now,
            "createdBy": "offline-demo-seeder",
            "auditMetadata": {
                "seeded": True,
                "source": "offline-demo-seeder",
                "environment": "DEMO_LAB",
            },
            "version": 1,
        })
