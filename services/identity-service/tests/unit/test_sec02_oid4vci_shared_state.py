"""SEC-02 / COND-A: OID4VCI nonces, access tokens and pre-authorized codes are shared, expiring
and single use across service instances.

Two ``Oid4vciService`` objects over one store stand for two identity-service instances over one
MongoDB (the live multi-instance check runs against real MongoDB). Before the fix the state was
three class-level dictionaries that were never emptied and existed once per process.
"""

from __future__ import annotations

import secrets
import threading
from datetime import UTC, datetime, timedelta

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from pymongo.errors import ServerSelectionTimeoutError

from app.application.services.oid4vci_service import Oid4vciService, build_holder_jwt_proof
from app.infrastructure.crypto.multibase import encode_base58_btc
from app.domain.oid4vci import (
    CredentialOffer,
    InvalidGrantError,
    InvalidNonceError,
    InvalidTokenError,
    OfferStatus,
)
from app.domain.persistence import PersistenceUnavailableError
from app.infrastructure.persistence.memory_db import MemoryCollection
from app.infrastructure.persistence.mappers import new_object_id
from app.infrastructure.persistence.oid4vci_repository import MongoCredentialOfferRepository
from app.infrastructure.persistence.oid4vci_transient_store import (
    Oid4vciTransientStore,
    digest,
)

GRANT = "urn:ietf:params:oauth:grant-type:pre-authorized_code"


def shared_store() -> Oid4vciTransientStore:
    return Oid4vciTransientStore(nonces=MemoryCollection(), tokens=MemoryCollection())


def instance(store: Oid4vciTransientStore, offers: MongoCredentialOfferRepository | None = None) -> Oid4vciService:
    return Oid4vciService(
        offer_repository=offers,  # type: ignore[arg-type]
        credential_repository=None,  # type: ignore[arg-type]
        audit_repository=None,  # type: ignore[arg-type]
        status_list_service=None,  # type: ignore[arg-type]
        credential_issuance_service=None,  # type: ignore[arg-type]
        base_issuer_url="https://issuer.example",
        transient_store=store,
    )


def pending_offer(offers: MongoCredentialOfferRepository, *, ttl: int = 600) -> CredentialOffer:
    now = datetime.now(UTC)
    offer = CredentialOffer(
        id=new_object_id(),
        offer_id=f"offer_{secrets.token_urlsafe(18)}",
        credential_issuer="https://issuer.example",
        issuer_did="did:web:issuer.example",
        credential_configuration_ids=("UniversityAffiliationCredential",),
        subject_data={"affiliation": "student"},
        pre_authorized_code=secrets.token_urlsafe(24),
        status=OfferStatus.PENDING,
        created_at=now - timedelta(seconds=1),
        expires_at=now + timedelta(seconds=ttl),
    )
    return offers.add(offer)


def race(workers: int, call) -> list[str]:
    outcomes: list[str] = []
    barrier = threading.Barrier(workers, timeout=5)

    def run(index: int) -> None:
        barrier.wait()
        try:
            call(index)
            outcomes.append("ok")
        except (InvalidNonceError, InvalidGrantError) as error:
            outcomes.append(type(error).__name__)

    threads = [threading.Thread(target=run, args=(i,)) for i in range(workers)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(10)
    return outcomes


# ------------------------------------------------------------------------- nonces
def test_a_nonce_from_instance_a_is_accepted_once_by_instance_b() -> None:
    store = shared_store()
    a, b = instance(store), instance(store)
    nonce = a.generate_c_nonce()["c_nonce"]
    b.validate_and_consume_c_nonce(nonce)
    with pytest.raises(InvalidNonceError, match="replay"):
        a.validate_and_consume_c_nonce(nonce)


def test_parallel_consumption_on_two_instances_lets_exactly_one_through() -> None:
    store = shared_store()
    a, b = instance(store), instance(store)
    nonce = a.generate_c_nonce()["c_nonce"]
    outcomes = race(20, lambda i: (a if i % 2 else b).validate_and_consume_c_nonce(nonce))
    assert outcomes.count("ok") == 1
    assert outcomes.count("InvalidNonceError") == 19


def test_an_expired_nonce_is_refused_by_every_instance() -> None:
    store = shared_store()
    a, b = instance(store), instance(store)
    store.put_nonce("expired-nonce-value", expires_at=datetime.now(UTC) - timedelta(seconds=1))
    for service in (a, b):
        with pytest.raises(InvalidNonceError, match="expired"):
            service.validate_and_consume_c_nonce("expired-nonce-value")


def test_only_a_digest_is_stored_never_the_nonce_or_token() -> None:
    store = shared_store()
    nonce = instance(store).generate_c_nonce()["c_nonce"]
    store.put_token("oid4vci_tok_secret-value", {"offerId": "o"}, expires_at=datetime.now(UTC) + timedelta(seconds=60))
    dumped = repr(store._nonces.documents) + repr(store._tokens.documents)
    assert nonce not in dumped and "secret-value" not in dumped
    assert store.nonce_state(nonce)["_id"] == digest(nonce)


def test_errors_do_not_echo_nonce_values() -> None:
    store = shared_store()
    service = instance(store)
    bound = service.generate_c_nonce()["c_nonce"]
    other = service.generate_c_nonce()["c_nonce"]
    key = Ed25519PrivateKey.generate()
    raw = key.public_key().public_bytes(encoding=serialization.Encoding.Raw, format=serialization.PublicFormat.Raw)
    did = "did:key:" + encode_base58_btc(bytes([0xED, 0x01]) + raw)
    jwt = build_holder_jwt_proof(holder_did=did, private_key=key, audience="https://issuer.example", nonce=other)
    for kwargs in ({"expected_nonce_sha256": digest(bound)}, {"expected_nonce": bound}):
        with pytest.raises(InvalidNonceError) as error:
            service.validate_holder_proof({"proof_type": "jwt", "jwt": jwt}, **kwargs)
        assert bound not in str(error.value) and other not in str(error.value)
    assert store.nonce_state(other)["consumed"] is False  # a mismatched proof uses nothing up


# ------------------------------------------------------------------------- pre-authorized codes and tokens
def test_a_code_is_redeemed_once_even_when_two_instances_race() -> None:
    store, offers = shared_store(), MongoCredentialOfferRepository(MemoryCollection())
    a, b = instance(store, offers), instance(store, offers)
    offer = pending_offer(offers)
    outcomes = race(20, lambda i: (a if i % 2 else b).exchange_pre_authorized_code_for_token(
        grant_type=GRANT, pre_authorized_code=offer.pre_authorized_code))
    assert outcomes.count("ok") == 1
    assert outcomes.count("InvalidGrantError") == 19
    assert len(store._tokens.documents) == 1


def test_a_token_from_instance_a_is_known_to_instance_b() -> None:
    store, offers = shared_store(), MongoCredentialOfferRepository(MemoryCollection())
    a, b = instance(store, offers), instance(store, offers)
    token = a.exchange_pre_authorized_code_for_token(
        grant_type=GRANT, pre_authorized_code=pending_offer(offers).pre_authorized_code)
    record = b.transient_store.get_token(token["access_token"])
    assert record is not None
    assert record["boundNonceSha256"] == digest(token["c_nonce"])
    # The bound nonce is equally usable on the other instance.
    b.validate_and_consume_c_nonce(token["c_nonce"])


def test_an_expired_token_is_refused_and_a_redeemed_offer_cannot_be_redeemed_again() -> None:
    store, offers = shared_store(), MongoCredentialOfferRepository(MemoryCollection())
    service = instance(store, offers)
    store.put_token("oid4vci_tok_old", {"offerId": "x", "boundNonceSha256": "y"},
                    expires_at=datetime.now(UTC) - timedelta(seconds=1))
    with pytest.raises(InvalidTokenError):
        service.issue_credential_with_token(access_token="oid4vci_tok_old", credential_configuration_id=None, proof=None)
    offer = pending_offer(offers)
    service.exchange_pre_authorized_code_for_token(grant_type=GRANT, pre_authorized_code=offer.pre_authorized_code)
    with pytest.raises(InvalidGrantError, match="redeemed"):
        instance(store, offers).exchange_pre_authorized_code_for_token(
            grant_type=GRANT, pre_authorized_code=offer.pre_authorized_code)


def test_an_expired_offer_cannot_be_redeemed() -> None:
    offers = MongoCredentialOfferRepository(MemoryCollection())
    offer = pending_offer(offers)
    assert not offers.redeem_pre_authorized_code(offer.offer_id, now=offer.expires_at + timedelta(seconds=1))
    assert offers.redeem_pre_authorized_code(offer.offer_id, now=datetime.now(UTC))


# ------------------------------------------------------------------------- lifecycle and failure
def test_no_issuance_state_is_kept_in_the_process() -> None:
    for name in ("_SHARED_NONCES", "_SHARED_REDEEMED_CODES", "_SHARED_ISSUED_TOKENS", "reset_shared_state"):
        assert not hasattr(Oid4vciService, name)


def test_sweep_removes_expired_records_and_keeps_live_ones() -> None:
    store = shared_store()
    past = datetime.now(UTC) - timedelta(seconds=1)
    future = datetime.now(UTC) + timedelta(seconds=600)
    for n in range(1000):
        store.put_nonce(f"old-{n}", expires_at=past)
    live = [instance(store).generate_c_nonce()["c_nonce"] for _ in range(5)]
    store.put_token("oid4vci_tok_live", {"offerId": "o"}, expires_at=future)
    store.sweep_expired()
    assert len(store._nonces.documents) == 5
    assert all(store.nonce_state(n) is not None for n in live)
    assert store.get_token("oid4vci_tok_live") is not None


def test_growth_is_bounded_without_a_ttl_monitor() -> None:
    """Every 256th write sweeps, so expired nonces never pile up beyond one sweep interval."""
    store = shared_store()
    clock = {"now": datetime.now(UTC)}
    store._clock = lambda: clock["now"]
    for n in range(5000):
        store.put_nonce(f"n-{n}", expires_at=clock["now"] + timedelta(seconds=1))
        clock["now"] += timedelta(seconds=1)  # each record is already expired one write later
    assert len(store._nonces.documents) <= 256


class _Unreachable:
    def __getattr__(self, name):
        def fail(*args, **kwargs):
            raise ServerSelectionTimeoutError("mongodb unreachable")
        return fail


def test_a_store_outage_is_never_answered_from_memory() -> None:
    store = Oid4vciTransientStore(nonces=_Unreachable(), tokens=_Unreachable())
    service = instance(store)
    with pytest.raises(PersistenceUnavailableError):
        service.generate_c_nonce()
    with pytest.raises(PersistenceUnavailableError):
        service.validate_and_consume_c_nonce("any-nonce")
    with pytest.raises(PersistenceUnavailableError):
        service.issue_credential_with_token(access_token="oid4vci_tok_x", credential_configuration_id=None, proof=None)
    offers = MongoCredentialOfferRepository(_Unreachable())  # type: ignore[arg-type]
    with pytest.raises(PersistenceUnavailableError):
        offers.redeem_pre_authorized_code("offer_" + "a" * 20, now=datetime.now(UTC))
