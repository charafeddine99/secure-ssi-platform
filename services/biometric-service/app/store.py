"""Persistence for templates, consent records, single-use challenges and attempt counters. No images, ever."""

from __future__ import annotations

import copy
import threading
from datetime import datetime, timedelta
from typing import Any, Protocol

from pymongo import ASCENDING, MongoClient
from pymongo.collection import Collection
from pymongo.errors import PyMongoError

DATABASE = "secure_biometric"


class StoreUnavailableError(RuntimeError):
    pass


class BiometricStore(Protocol):
    def get_enrollment(self, user_id: str) -> dict[str, Any] | None: ...
    def save_enrollment(self, document: dict[str, Any]) -> None: ...
    def delete_enrollment(self, user_id: str) -> bool: ...
    def touch_enrollment(self, user_id: str, at: datetime) -> None: ...
    def purge_unused(self, before: datetime) -> list[str]: ...
    def record_consent(self, event: dict[str, Any]) -> None: ...
    def create_challenge(self, document: dict[str, Any]) -> None: ...
    def consume_challenge(self, challenge_id: str, user_id: str, at: datetime) -> dict[str, Any] | None: ...
    def add_attempt(self, attempt: dict[str, Any]) -> None: ...
    def count_attempts(self, *, user_id: str, kind: str, since: datetime, request_id: str | None = None) -> int: ...
    def ping(self) -> bool: ...


class MemoryStore:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.enrollments: dict[str, dict[str, Any]] = {}
        self.consents: list[dict[str, Any]] = []
        self.challenges: dict[str, dict[str, Any]] = {}
        self.attempts: list[dict[str, Any]] = []

    def get_enrollment(self, user_id: str) -> dict[str, Any] | None:
        with self._lock:
            found = self.enrollments.get(user_id)
            return copy.deepcopy(found) if found else None

    def save_enrollment(self, document: dict[str, Any]) -> None:
        with self._lock:
            self.enrollments[document["_id"]] = copy.deepcopy(document)

    def delete_enrollment(self, user_id: str) -> bool:
        with self._lock:
            return self.enrollments.pop(user_id, None) is not None

    def touch_enrollment(self, user_id: str, at: datetime) -> None:
        with self._lock:
            if user_id in self.enrollments:
                self.enrollments[user_id]["lastUsedAt"] = at

    def purge_unused(self, before: datetime) -> list[str]:
        with self._lock:
            stale = [k for k, v in self.enrollments.items() if (v.get("lastUsedAt") or v["enrolledAt"]) < before]
            for key in stale:
                del self.enrollments[key]
            return stale

    def record_consent(self, event: dict[str, Any]) -> None:
        with self._lock:
            self.consents.append(copy.deepcopy(event))

    def create_challenge(self, document: dict[str, Any]) -> None:
        with self._lock:
            self.challenges[document["_id"]] = copy.deepcopy(document)

    def consume_challenge(self, challenge_id: str, user_id: str, at: datetime) -> dict[str, Any] | None:
        with self._lock:
            found = self.challenges.get(challenge_id)
            if not found or found["userId"] != user_id:
                return None
            del self.challenges[challenge_id]
            return found if found["expiresAt"] > at else None

    def add_attempt(self, attempt: dict[str, Any]) -> None:
        with self._lock:
            self.attempts.append(copy.deepcopy(attempt))

    def count_attempts(self, *, user_id: str, kind: str, since: datetime, request_id: str | None = None) -> int:
        with self._lock:
            return sum(
                1
                for a in self.attempts
                if a["kind"] == kind
                and a["at"] >= since
                and (a["userId"] == user_id if request_id is None else a.get("requestId") == request_id)
            )

    def ping(self) -> bool:
        return True


class MongoStore:
    def __init__(self, uri: str) -> None:
        self._client: MongoClient = MongoClient(uri, serverSelectionTimeoutMS=3000, tz_aware=True)
        database = self._client.get_default_database(default=DATABASE)
        self._enrollments: Collection = database["face_enrollments"]
        self._consents: Collection = database["face_consent_events"]
        self._challenges: Collection = database["face_challenges"]
        self._attempts: Collection = database["face_attempts"]

    def ensure_indexes(self) -> None:
        try:
            self._challenges.create_index([("expiresAt", ASCENDING)], name="ttl_challenges", expireAfterSeconds=0)
            self._attempts.create_index([("at", ASCENDING)], name="ttl_attempts", expireAfterSeconds=3 * 24 * 3600)
            self._attempts.create_index([("userId", ASCENDING), ("kind", ASCENDING), ("at", ASCENDING)], name="ix_attempts_user")
            self._attempts.create_index([("requestId", ASCENDING), ("kind", ASCENDING), ("at", ASCENDING)], name="ix_attempts_request")
            self._consents.create_index([("userId", ASCENDING), ("at", ASCENDING)], name="ix_consents_user")
            self._enrollments.create_index([("lastUsedAt", ASCENDING)], name="ix_enrollments_last_used")
        except PyMongoError as error:
            raise StoreUnavailableError("Biometric store indexes could not be created.") from error

    def _run(self, action):
        try:
            return action()
        except PyMongoError as error:
            raise StoreUnavailableError("Biometric store is unavailable.") from error

    def get_enrollment(self, user_id: str) -> dict[str, Any] | None:
        return self._run(lambda: self._enrollments.find_one({"_id": user_id}))

    def save_enrollment(self, document: dict[str, Any]) -> None:
        self._run(lambda: self._enrollments.replace_one({"_id": document["_id"]}, document, upsert=True))

    def delete_enrollment(self, user_id: str) -> bool:
        return self._run(lambda: self._enrollments.delete_one({"_id": user_id}).deleted_count == 1)

    def touch_enrollment(self, user_id: str, at: datetime) -> None:
        self._run(lambda: self._enrollments.update_one({"_id": user_id}, {"$set": {"lastUsedAt": at}}))

    def purge_unused(self, before: datetime) -> list[str]:
        def purge() -> list[str]:
            query = {"$or": [{"lastUsedAt": {"$lt": before}}, {"lastUsedAt": None, "enrolledAt": {"$lt": before}}]}
            ids = [d["_id"] for d in self._enrollments.find(query, {"_id": 1})]
            if ids:
                self._enrollments.delete_many({"_id": {"$in": ids}})
            return ids

        return self._run(purge)

    def record_consent(self, event: dict[str, Any]) -> None:
        self._run(lambda: self._consents.insert_one(dict(event)))

    def create_challenge(self, document: dict[str, Any]) -> None:
        self._run(lambda: self._challenges.insert_one(dict(document)))

    def consume_challenge(self, challenge_id: str, user_id: str, at: datetime) -> dict[str, Any] | None:
        return self._run(
            lambda: self._challenges.find_one_and_delete(
                {"_id": challenge_id, "userId": user_id, "expiresAt": {"$gt": at}}
            )
        )

    def add_attempt(self, attempt: dict[str, Any]) -> None:
        self._run(lambda: self._attempts.insert_one(dict(attempt)))

    def count_attempts(self, *, user_id: str, kind: str, since: datetime, request_id: str | None = None) -> int:
        query: dict[str, Any] = {"kind": kind, "at": {"$gte": since}}
        query["requestId" if request_id is not None else "userId"] = request_id if request_id is not None else user_id
        return self._run(lambda: self._attempts.count_documents(query))

    def ping(self) -> bool:
        try:
            self._client.admin.command("ping")
            return True
        except PyMongoError:
            return False


def window(now: datetime, hours: int) -> datetime:
    return now - timedelta(hours=hours)
