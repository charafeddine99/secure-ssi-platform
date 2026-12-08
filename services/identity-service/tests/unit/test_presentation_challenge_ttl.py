"""Presentation challenges: unused ones are cleaned up by a TTL index; consumed ones are kept.

Before, nothing ever removed presentation_challenges records, so every issued challenge stayed in
MongoDB for good. A consumed challenge must stay: verifying a stored presentation later reads it
as evidence. So only never-used challenges carry purgeAfter (expiry + one day); consuming one sets
it to null, which a MongoDB TTL index skips.
"""

from __future__ import annotations

import threading
from datetime import UTC, datetime, timedelta
from typing import Any, cast

from app.domain.presentation_challenge import ChallengeStatus, PresentationChallenge
from app.infrastructure.persistence.holder_wallet_mappers import (
    UNUSED_CHALLENGE_RETENTION,
    PresentationChallengeDocumentMapper,
)
from app.infrastructure.persistence.holder_wallet_repositories import (
    MongoPresentationChallengeRepository,
)
from app.infrastructure.persistence.indexes import PRESENTATION_CHALLENGE_INDEXES
from app.infrastructure.persistence.memory_db import MemoryCollection

NOW = datetime(2026, 12, 8, 12, 0, tzinfo=UTC)
HOLDER = None


def challenge(n: int = 1, *, lifetime: int = 300) -> PresentationChallenge:
    return PresentationChallenge(
        id=f"{n:024x}",
        challenge_id=f"challenge_ttltest{n:012d}",
        challenge=f"challenge_nonce_ttl_{n:08d}",
        domain="verifier.example",
        audience="secure-ssi-verifier",
        requested_holder_did=HOLDER,
        issued_by="usr_local_verifier",
        issued_at=NOW,
        expires_at=NOW + timedelta(seconds=lifetime),
        consumed_at=None,
        status=ChallengeStatus.ISSUED,
    )


def repo() -> tuple[MongoPresentationChallengeRepository, MemoryCollection]:
    collection = MemoryCollection(unique_fields=("challengeId", "challenge"))
    return MongoPresentationChallengeRepository(cast(Any, collection)), collection


def consume(repository: MongoPresentationChallengeRepository, item: PresentationChallenge, at: datetime):
    return repository.consume(
        item.challenge_id,
        consumed_at=at,
        expected_version=1,
        domain=item.domain,
        audience=item.audience,
        requested_holder_did=item.requested_holder_did,
    )


def stored(collection: MemoryCollection, item: PresentationChallenge) -> dict:
    return collection.find_one({"challengeId": item.challenge_id})


def test_the_ttl_index_purges_on_purge_after_not_on_expires_at() -> None:
    ttl = [i.document for i in PRESENTATION_CHALLENGE_INDEXES if "expireAfterSeconds" in i.document]
    assert ttl == [{"key": {"purgeAfter": 1}, "expireAfterSeconds": 0, "name": "ttl_presentation_challenges_unused"}]


def test_a_new_challenge_is_purged_one_day_after_it_expires() -> None:
    repository, collection = repo()
    item = repository.add(challenge())
    assert stored(collection, item)["purgeAfter"] == item.expires_at + timedelta(days=1)
    assert UNUSED_CHALLENGE_RETENTION == timedelta(days=1)


def test_a_consumed_challenge_is_kept_as_evidence() -> None:
    repository, collection = repo()
    item = repository.add(challenge())
    used = consume(repository, item, NOW + timedelta(seconds=10))
    assert used is not None and used.status is ChallengeStatus.CONSUMED
    assert stored(collection, item)["purgeAfter"] is None  # a TTL index ignores a null value


def test_expired_and_cancelled_challenges_keep_their_purge_time() -> None:
    repository, collection = repo()
    expired = repository.add(challenge(1, lifetime=30))
    cancelled = repository.add(challenge(2))
    assert repository.expire(expired.challenge_id, expired_at=NOW + timedelta(seconds=31), expected_version=1)
    assert repository.cancel(cancelled.challenge_id, cancelled_at=NOW, expected_version=1)
    assert stored(collection, expired)["purgeAfter"] == expired.expires_at + timedelta(days=1)
    assert stored(collection, cancelled)["purgeAfter"] == cancelled.expires_at + timedelta(days=1)


def test_an_expired_challenge_cannot_be_consumed() -> None:
    repository, _ = repo()
    item = repository.add(challenge(lifetime=30))
    assert consume(repository, item, NOW + timedelta(seconds=31)) is None


def test_a_challenge_is_consumed_once_under_parallel_use() -> None:
    repository, collection = repo()
    item = repository.add(challenge())
    barrier = threading.Barrier(20)
    results: list[object] = []

    def run() -> None:
        barrier.wait()
        results.append(consume(repository, item, NOW + timedelta(seconds=5)))

    workers = [threading.Thread(target=run) for _ in range(20)]
    for worker in workers:
        worker.start()
    for worker in workers:
        worker.join(10)
    assert sum(result is not None for result in results) == 1
    assert stored(collection, item)["version"] == 2


def test_records_written_before_the_index_have_no_purge_time_and_still_load() -> None:
    document = PresentationChallengeDocumentMapper.to_document(challenge())
    document.pop("purgeAfter")  # as stored before this change
    assert PresentationChallengeDocumentMapper.from_document(document) == challenge()
