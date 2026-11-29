from dataclasses import dataclass

from app.domain.recovery import RecoveryReason


@dataclass(frozen=True)
class ManagedKeyRecoveryOutcome:
    predecessor_key_id: str
    successor_key_id: str
    predecessor_did: str
    successor_did: str
    provider: str


class ManagedKeyRecoveryGateway:
    def verify_wallet_owner(self, *, wallet_id: str, owner_user_id: str) -> None:
        raise NotImplementedError

    def require_unmanaged_did(self, *, did: str, user_id: str) -> None:
        """Refuses a DID whose key the platform itself holds."""
        raise NotImplementedError

    def require_active_session(
        self,
        *,
        user_id: str,
        session_id: str,
        issued_at: int,
    ) -> None:
        """Raises unless the access token survives durable revocation."""
        raise NotImplementedError

    def rotate_for_recovery(
        self,
        *,
        request_id: str,
        wallet_id: str,
        owner_user_id: str,
        reason: RecoveryReason,
    ) -> ManagedKeyRecoveryOutcome:
        raise NotImplementedError

    def notify_owner(
        self,
        *,
        event: str,
        wallet_id: str,
        owner_user_id: str,
        request_id: str,
    ) -> None:
        """Ask the identity service to e-mail the wallet owner. Best effort; never raises."""
        return None
