"""Outside checkpoints for the audit hash chain (P-04).

The chain in ``audit_events`` shows edits and gaps, but removing the newest events leaves a shorter chain that
is still intact. A checkpoint records the chain head (sequence and hash) somewhere else; a later check then
proves that every checkpointed event is still there, unchanged.

- Checkpoints form their own chain: each holds the digest of the one before and is sealed with an HMAC key
  derived from the root key, so editing, reordering or dropping a checkpoint is detected too.
- A checkpoint is written only after the audit chain verifies and agrees with the previous checkpoint. A
  failed check is reported and nothing is written; a failure is never treated as "accepted".
- ``CheckpointStore`` is the provider interface. ``FileCheckpointStore`` appends lines to a file that should
  live outside MongoDB (another volume or host). It is append-only by use, not WORM: an operator with access
  to both the database and that file could still rewrite both. A real WORM provider (object lock, external
  timestamping) is an owner step and is not claimed here.

Nothing here writes to, deletes or rebuilds audit events.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import threading
from collections.abc import Callable
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Protocol

CHECKPOINT_GENESIS = "0" * 64


def derive_checkpoint_key(root_key: bytes) -> bytes:
    return hmac.new(root_key, b"secure-ssi/audit-checkpoint/v1", hashlib.sha256).digest()


@dataclass(frozen=True)
class Checkpoint:
    number: int
    chain_sequence: int
    chain_hash: str
    created_at: str
    previous: str
    digest: str
    seal: str


class CheckpointStore(Protocol):
    name: str
    #: True only for storage the platform's own operators cannot rewrite (WORM). Never true for files.
    write_once: bool

    def append(self, checkpoint: Checkpoint) -> None: ...

    def read_all(self) -> list[Checkpoint]: ...


class CheckpointStoreError(Exception):
    """The checkpoint store could not be read or written."""


class MemoryCheckpointStore:
    name = "memory"
    write_once = False

    def __init__(self) -> None:
        self.items: list[Checkpoint] = []

    def append(self, checkpoint: Checkpoint) -> None:
        self.items.append(checkpoint)

    def read_all(self) -> list[Checkpoint]:
        return list(self.items)


class FileCheckpointStore:
    """One JSON line per checkpoint, opened only for appending. Put the file outside the database volume."""

    name = "file"
    write_once = False

    def __init__(self, path: str | os.PathLike[str]) -> None:
        self._path = Path(path)
        self._lock = threading.Lock()

    def append(self, checkpoint: Checkpoint) -> None:
        line = json.dumps(asdict(checkpoint), sort_keys=True, separators=(",", ":")) + "\n"
        try:
            with self._lock:
                self._path.parent.mkdir(parents=True, exist_ok=True)
                descriptor = os.open(self._path, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
                try:
                    os.write(descriptor, line.encode())
                    os.fsync(descriptor)
                finally:
                    os.close(descriptor)
        except OSError as error:
            raise CheckpointStoreError(f"Checkpoint not written ({type(error).__name__}).") from error

    def read_all(self) -> list[Checkpoint]:
        if not self._path.exists():
            return []
        try:
            lines = self._path.read_text(encoding="utf-8").splitlines()
            return [Checkpoint(**json.loads(line)) for line in lines if line.strip()]
        except (OSError, ValueError, TypeError) as error:
            raise CheckpointStoreError(f"Checkpoints not readable ({type(error).__name__}).") from error


@dataclass(frozen=True)
class AnchorReport:
    """``status`` is one of INTACT, NO_CHECKPOINT, CHAIN_BROKEN, TRUNCATED, REWRITTEN, CHECKPOINTS_TAMPERED,
    STORE_UNAVAILABLE. Only INTACT (and NO_CHECKPOINT before the first one) is healthy."""

    status: str
    checkpoints: int
    chain_head: int
    anchored_sequence: int
    store: str
    write_once: bool
    detail: str = ""

    @property
    def healthy(self) -> bool:
        return self.status in {"INTACT", "NO_CHECKPOINT"}


class AuditCheckpointService:
    def __init__(self, chain: Any, store: CheckpointStore, key: bytes, clock: Callable[[], datetime]) -> None:
        self._chain = chain
        self._store = store
        self._key = key
        self._clock = clock

    def verify(self) -> AnchorReport:
        """Check the checkpoints' own chain, the audit chain, and that every checkpointed event is unchanged."""
        try:
            checkpoints = self._store.read_all()
        except CheckpointStoreError as error:
            return self._report("STORE_UNAVAILABLE", [], 0, str(error))
        problem = self._checkpoint_problem(checkpoints)
        if problem:
            return self._report("CHECKPOINTS_TAMPERED", checkpoints, 0, problem)
        chain = self._chain.verify()
        head = self._chain.head()
        head_sequence = head[0] if head else 0
        if chain.status != "INTACT":
            return self._report("CHAIN_BROKEN", checkpoints, head_sequence,
                                f"audit chain {chain.status} at sequence {chain.first_broken_sequence}")
        if not checkpoints:
            return self._report("NO_CHECKPOINT", checkpoints, head_sequence)
        last = checkpoints[-1]
        if head_sequence < last.chain_sequence:
            return self._report("TRUNCATED", checkpoints, head_sequence,
                                f"{last.chain_sequence - head_sequence} checkpointed event(s) missing at the end")
        for checkpoint in checkpoints:
            stored = self._chain.hash_at(checkpoint.chain_sequence)
            if stored is None:
                return self._report("TRUNCATED", checkpoints, head_sequence,
                                    f"event {checkpoint.chain_sequence} is gone")
            if not hmac.compare_digest(stored, checkpoint.chain_hash):
                return self._report("REWRITTEN", checkpoints, head_sequence,
                                    f"event {checkpoint.chain_sequence} differs from checkpoint {checkpoint.number}")
        return self._report("INTACT", checkpoints, head_sequence)

    def publish(self) -> tuple[AnchorReport, Checkpoint | None]:
        """Write a checkpoint of the current head, only when everything verifies. Never raises for a failed
        check: the report says why nothing was written, and the caller must alert on it."""
        report = self.verify()
        if not report.healthy:
            return report, None
        head = self._chain.head()
        if head is None:
            return report, None
        checkpoints = self._store.read_all()
        if checkpoints and checkpoints[-1].chain_sequence == head[0]:
            return report, checkpoints[-1]  # nothing new since the last checkpoint
        previous = checkpoints[-1].digest if checkpoints else CHECKPOINT_GENESIS
        number = len(checkpoints) + 1
        created_at = self._clock().astimezone(UTC).isoformat()
        digest = _digest(number, head[0], head[1], created_at, previous)
        checkpoint = Checkpoint(number=number, chain_sequence=head[0], chain_hash=head[1], created_at=created_at,
                                previous=previous, digest=digest, seal=self._seal(digest))
        try:
            self._store.append(checkpoint)
        except CheckpointStoreError as error:
            return self._report("STORE_UNAVAILABLE", checkpoints, head[0], str(error)), None
        return self.verify(), checkpoint

    def _checkpoint_problem(self, checkpoints: list[Checkpoint]) -> str:
        previous, last_sequence = CHECKPOINT_GENESIS, 0
        for index, checkpoint in enumerate(checkpoints, start=1):
            expected = _digest(checkpoint.number, checkpoint.chain_sequence, checkpoint.chain_hash,
                               checkpoint.created_at, checkpoint.previous)
            if checkpoint.number != index:
                return f"checkpoint {index} is missing or out of order"
            if checkpoint.previous != previous or not hmac.compare_digest(expected, checkpoint.digest):
                return f"checkpoint {index} does not follow the one before"
            if not hmac.compare_digest(self._seal(checkpoint.digest), checkpoint.seal):
                return f"checkpoint {index} has an invalid seal"
            if checkpoint.chain_sequence < last_sequence:
                return f"checkpoint {index} goes backwards"
            previous, last_sequence = checkpoint.digest, checkpoint.chain_sequence
        return ""

    def _seal(self, digest: str) -> str:
        return hmac.new(self._key, digest.encode(), hashlib.sha256).hexdigest()

    def _report(self, status: str, checkpoints: list[Checkpoint], head: int, detail: str = "") -> AnchorReport:
        return AnchorReport(status=status, checkpoints=len(checkpoints), chain_head=head,
                            anchored_sequence=checkpoints[-1].chain_sequence if checkpoints else 0,
                            store=self._store.name, write_once=self._store.write_once, detail=detail)


def _digest(number: int, sequence: int, chain_hash: str, created_at: str, previous: str) -> str:
    payload = json.dumps([number, sequence, chain_hash, created_at, previous], separators=(",", ":"))
    return hashlib.sha256(payload.encode()).hexdigest()
