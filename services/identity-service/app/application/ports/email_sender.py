from dataclasses import dataclass
from typing import Protocol


class EmailDeliveryError(Exception):
    """The message was not handed to the provider.

    ``reason`` is a short code (for example ``smtp_unavailable``) that is safe to store and log: it never
    contains the address, the message text or provider credentials.
    """

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


@dataclass(frozen=True)
class OutgoingEmail:
    to: str
    subject: str
    # Never stored or logged: a password-reset message carries a single-use link.
    text: str

    def __repr__(self) -> str:
        return f"OutgoingEmail(to=<redacted>, subject={self.subject!r}, text=<redacted>)"


class EmailSender(Protocol):
    provider: str

    def send(self, message: OutgoingEmail) -> None:
        """Hand one message to the provider or raise EmailDeliveryError."""
