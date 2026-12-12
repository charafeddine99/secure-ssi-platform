"""Removing sign-ups that never confirmed their e-mail address (holder plan, owner decision of 2026-12-12).

Only an account that meets every one of these is removed:
- it was registered under required e-mail verification (an ``email_verification_state`` record with
  ``required: true``), has no ``verifiedAt`` and its record is at least ``PENDING_LIFETIME`` old;
- its only role is ``holder`` and it is not already deleted;
- it owns no wallet.
Accounts without a verification record (everything created before verification was switched on) are never
touched: there is no evidence either way, and they are only reported (see ``email_verification_report``).

``plan`` only reads. ``purge`` removes, per account, the confirmation link/code, the agreements record, the
account and the verification record, in that order. Each removal is conditional on the account still being
unconfirmed at that moment, so an address confirmed meanwhile keeps its account. Each removal is audited.
Nothing schedules this: it runs only when an operator runs the tool, and never against a live database
without the owner's approval.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from app.application.services.email_verification_service import (
    EMAIL_VERIFICATION_STATE_COLLECTION,
    EMAIL_VERIFICATION_TOKENS_COLLECTION,
)
from app.domain.legal_documents import ACCOUNT_AGREEMENTS_COLLECTION

PENDING_LIFETIME = timedelta(days=7)
USERS_COLLECTION = "users"
HOLDER_WALLETS_COLLECTION = "holder_wallets"


@dataclass(frozen=True)
class CleanupCandidate:
    account_id: str
    pending_since: datetime


def _aware(value: datetime) -> datetime:
    return value if value.tzinfo else value.replace(tzinfo=UTC)


def plan(database: Any, now: datetime, *, older_than: timedelta = PENDING_LIFETIME) -> list[CleanupCandidate]:
    """The accounts that would be removed now. Reads only."""
    cutoff = now - older_than
    candidates: list[CleanupCandidate] = []
    for state in database[EMAIL_VERIFICATION_STATE_COLLECTION].find({"required": True, "verifiedAt": None}):
        created = state.get("createdAt")
        if not isinstance(created, datetime) or _aware(created) > cutoff:
            continue
        account_id = str(state["_id"])
        user = database[USERS_COLLECTION].find_one({"_id": account_id})
        if user is None or user.get("roles") != ["holder"] or user.get("deletedAt") is not None:
            continue
        if database[HOLDER_WALLETS_COLLECTION].find_one({"ownerUserId": account_id}) is not None:
            continue
        candidates.append(CleanupCandidate(account_id=account_id, pending_since=_aware(created)))
    return candidates


def purge(
    database: Any,
    now: datetime,
    *,
    record_removal: Callable[[str], None],
    older_than: timedelta = PENDING_LIFETIME,
) -> list[str]:
    """Remove the planned accounts that are still unconfirmed. Returns the removed account ids."""
    removed: list[str] = []
    for candidate in plan(database, now, older_than=older_than):
        account_id = candidate.account_id
        # Close the confirmation path first, then re-check: a confirmation that won the race keeps the account.
        database[EMAIL_VERIFICATION_TOKENS_COLLECTION].delete_one({"_id": account_id})
        still_pending = database[EMAIL_VERIFICATION_STATE_COLLECTION].find_one(
            {"_id": account_id, "required": True, "verifiedAt": None}
        )
        if still_pending is None:
            continue
        gone = database[USERS_COLLECTION].delete_one({"_id": account_id, "roles": ["holder"], "deletedAt": None})
        if not getattr(gone, "deleted_count", 0):
            continue
        database[ACCOUNT_AGREEMENTS_COLLECTION].delete_one({"_id": account_id})
        database[EMAIL_VERIFICATION_STATE_COLLECTION].delete_one({"_id": account_id, "verifiedAt": None})
        record_removal(account_id)
        removed.append(account_id)
    return removed
