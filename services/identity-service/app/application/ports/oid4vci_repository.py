from datetime import datetime
from typing import Protocol
from app.domain.oid4vci import CredentialOffer, OfferStatus

class CredentialOfferRepository(Protocol):
    def add(self, offer: CredentialOffer) -> CredentialOffer:
        ...

    def get_by_offer_id(self, offer_id: str) -> CredentialOffer | None:
        ...

    def get_by_pre_authorized_code(self, pre_authorized_code: str) -> CredentialOffer | None:
        ...

    def record_pin_failure(self, offer_id: str, *, max_attempts: int) -> int: ...

    def redeem_pre_authorized_code(self, offer_id: str, *, now: "datetime") -> bool:
        """Atomically mark the offer's pre-authorized code as used; True only for the one caller that did."""
        ...

    def mark_claimed(
        self,
        offer_id: str,
        *,
        holder_did: str,
        issued_credential_id: str,
        expected_version: int,
    ) -> CredentialOffer:
        ...

    def list_by_issuer(
        self,
        issuer_did: str,
        *,
        status: OfferStatus | None = None,
        limit: int = 50,
    ) -> tuple[CredentialOffer, ...]:
        ...

    def list_pending(
        self,
        *,
        holder_dids: tuple[str, ...] | list[str] | None = None,
        owner_user_id: str | None = None,
        limit: int = 50,
    ) -> tuple[CredentialOffer, ...]:
        ...
