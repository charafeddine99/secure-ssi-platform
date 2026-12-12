"""Internal account levels for holders (holder plan, owner decisions of 2026-12-12).

These are this platform's own working labels. They are not NIST SP 800-63 IAL or AAL levels, or eIDAS levels
of assurance, and nothing here claims conformance with any of them.

- 0: no confirmed e-mail address on record. Either the sign-up is pending, or the account has no
  verification record at all (accounts created before verification was switched on are not marked
  confirmed in bulk).
- 1: the e-mail address was confirmed with a link or code. That shows control of the mailbox only.
- 2: level 1 plus a second factor: a passkey (preferred, phishing resistant) or an authenticator app.
- 3: identity checked against an official source. Not available: no such integration exists yet.
"""

from dataclasses import dataclass
from typing import Literal

EmailStatus = Literal["CONFIRMED", "PENDING", "NO_EVIDENCE"]
NOT_A_STANDARD = (
    "Internal levels of this platform. They are not NIST IAL/AAL or eIDAS levels and claim no conformance."
)


@dataclass(frozen=True)
class AccountLevel:
    level: int
    label: str
    email_status: EmailStatus
    passkey: bool
    authenticator_app: bool
    identity_checked: bool = False


def email_status_from(verification_status: str) -> EmailStatus:
    """Maps EmailVerificationService.status(): only a recorded confirmation counts as confirmed."""
    if verification_status == "VERIFIED":
        return "CONFIRMED"
    if verification_status == "UNVERIFIED":
        return "PENDING"
    return "NO_EVIDENCE"


def account_level(*, email_status: EmailStatus, passkey: bool, authenticator_app: bool) -> AccountLevel:
    if email_status != "CONFIRMED":
        label = ("E-mail address not confirmed yet" if email_status == "PENDING"
                 else "No record of a confirmed e-mail address")
        return AccountLevel(0, label, email_status, passkey, authenticator_app)
    if not (passkey or authenticator_app):
        return AccountLevel(1, "E-mail address confirmed (not an identity check)", email_status, passkey,
                            authenticator_app)
    label = "Protected with a passkey" if passkey else "Protected with an authenticator app"
    return AccountLevel(2, label, email_status, passkey, authenticator_app)
