"""Shared, expiring store for OID4VCI c_nonces and access tokens (SEC-02, COND-A).

Before, both lived in class-level dictionaries of one process: nothing was ever removed, and a
second identity-service instance neither knew a token issued by the first nor saw that a nonce
had been used there. Now they are MongoDB documents that every instance shares:

- only a SHA-256 digest of the nonce or token is stored, never the value itself;
- each document has ``expiresAt`` and a TTL index removes it after that time; reads check the
  time themselves, because the TTL monitor runs about once a minute;
- a nonce is used up with one conditional ``find_one_and_update`` (``consumed: False`` and not
  expired), so when two instances race for it exactly one wins;
- the consumed document stays until it expires, so a replay is told apart from an unknown value;
- every ``_SWEEP_EVERY``-th write also deletes expired documents, which keeps the in-memory
  offline database (no TTL monitor there) bounded too, without a background worker;
- a store failure raises ``PersistenceUnavailableError`` (503); nothing falls back to memory, so a
  nonce or token that cannot be checked is never accepted.
"""

from __future__ import annotations

import hashlib
import itertools
import threading
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

from pymongo import ASCENDING, IndexModel, ReturnDocument
from pymongo.errors import PyMongoError

from app.domain.persistence import PersistenceUnavailableError

OID4VCI_NONCES_COLLECTION = "oid4vci_nonces"
OID4VCI_ACCESS_TOKENS_COLLECTION = "oid4vci_access_tokens"
_TTL = IndexModel([("expiresAt", ASCENDING)], expireAfterSeconds=0, name="ttl_expires_at")
_SWEEP_EVERY = 256


def digest(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _aware(value: datetime) -> datetime:
    return value if value.tzinfo is not None else value.replace(tzinfo=UTC)


class NonceState:
    UNKNOWN = "unknown"
    CONSUMED = "consumed"
    EXPIRED = "expired"


class Oid4vciTransientStore:
    def __init__(
        self,
        *,
        nonces: Any,
        tokens: Any,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self._nonces = nonces
        self._tokens = tokens
        self._clock = clock or (lambda: datetime.now(UTC))
        self._writes = itertools.count(1)
        self._lock = threading.Lock()

    @classmethod
    def for_database(cls, database: Any, **kwargs: Any) -> Oid4vciTransientStore:
        return cls(
            nonces=database[OID4VCI_NONCES_COLLECTION],
            tokens=database[OID4VCI_ACCESS_TOKENS_COLLECTION],
            **kwargs,
        )

    def ensure_indexes(self) -> None:
        try:
            self._nonces.create_indexes([_TTL])
            self._tokens.create_indexes([_TTL])
        except PyMongoError as error:
            raise PersistenceUnavailableError("The OID4VCI store indexes could not be ensured.") from error

    # ------------------------------------------------------------------ nonces
    def put_nonce(self, nonce: str, *, expires_at: datetime) -> None:
        now = self._clock()
        self._write(self._nonces, {
            "_id": digest(nonce), "consumed": False, "expiresAt": expires_at, "createdAt": now,
        })

    def consume_nonce(self, nonce: str) -> str | None:
        """Use the nonce up. Returns None when this call used it, else why it could not be used."""
        now = self._clock()
        key = digest(nonce)
        try:
            taken = self._nonces.find_one_and_update(
                {"_id": key, "consumed": False, "expiresAt": {"$gt": now}},
                {"$set": {"consumed": True, "consumedAt": now}},
                return_document=ReturnDocument.AFTER,
            )
            if taken is not None:
                return None
            existing = self._nonces.find_one({"_id": key})
        except PyMongoError as error:
            raise PersistenceUnavailableError("The OID4VCI nonce store is unavailable.") from error
        if existing is None:
            return NonceState.UNKNOWN
        if existing.get("consumed"):
            return NonceState.CONSUMED
        return NonceState.EXPIRED

    def nonce_state(self, nonce: str) -> dict[str, Any] | None:
        """The stored record (consumed flag and expiry) or None; for tests and diagnostics."""
        try:
            return self._nonces.find_one({"_id": digest(nonce)})
        except PyMongoError as error:
            raise PersistenceUnavailableError("The OID4VCI nonce store is unavailable.") from error

    # ------------------------------------------------------------------ access tokens
    def put_token(self, token: str, record: dict[str, Any], *, expires_at: datetime) -> None:
        self._write(self._tokens, {
            **record, "_id": digest(token), "expiresAt": expires_at, "createdAt": self._clock(),
        })

    def get_token(self, token: str) -> dict[str, Any] | None:
        """The live record for this token, or None when it is unknown or expired."""
        try:
            record = self._tokens.find_one({"_id": digest(token)})
        except PyMongoError as error:
            raise PersistenceUnavailableError("The OID4VCI token store is unavailable.") from error
        if record is None or _aware(record["expiresAt"]) <= self._clock():
            return None
        return record

    def delete_token(self, token: str) -> None:
        try:
            self._tokens.delete_one({"_id": digest(token)})
        except PyMongoError as error:
            raise PersistenceUnavailableError("The OID4VCI token store is unavailable.") from error

    # ------------------------------------------------------------------ housekeeping
    def sweep_expired(self) -> int:
        """Delete expired records now (the TTL index does this on MongoDB within about a minute)."""
        now = self._clock()
        removed = 0
        try:
            for collection in (self._nonces, self._tokens):
                result = collection.delete_many({"expiresAt": {"$lte": now}})
                removed += int(getattr(result, "deleted_count", 0) or 0)
        except PyMongoError as error:
            raise PersistenceUnavailableError("The OID4VCI store is unavailable.") from error
        return removed

    def _write(self, collection: Any, document: dict[str, Any]) -> None:
        try:
            collection.insert_one(document)
        except PyMongoError as error:
            raise PersistenceUnavailableError("The OID4VCI store is unavailable.") from error
        with self._lock:
            sweep = next(self._writes) % _SWEEP_EVERY == 0
        if sweep:
            self.sweep_expired()
