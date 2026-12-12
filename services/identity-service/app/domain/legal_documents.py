"""The documents a holder sees at sign-up, kept apart (owner decision of 2026-12-12).

- The KVKK privacy notice (aydınlatma metni) informs; the person acknowledges having read it. It is not
  consent and nothing is made conditional on agreeing to it.
- The terms of use are accepted.
- Explicit consent (açık rıza) is a separate, optional record per purpose. No sign-up processing currently
  relies on it, so sign-up asks for none; the record keeps a place for it so it is never mixed into the other two.

All texts are placeholders until legal review: their status is PLACEHOLDER and the web app shows them as
drafts. A version string changes whenever a text changes, and sign-up records the version the person saw.
"""

from dataclasses import dataclass
from typing import Literal

DocumentStatus = Literal["PLACEHOLDER", "APPROVED"]


@dataclass(frozen=True)
class LegalDocument:
    kind: str
    version: str
    status: DocumentStatus


PRIVACY_NOTICE = LegalDocument(kind="privacy-notice", version="draft-2026-12-12", status="PLACEHOLDER")
TERMS_OF_USE = LegalDocument(kind="terms-of-use", version="draft-2026-12-12", status="PLACEHOLDER")
SIGN_UP_DOCUMENTS = (PRIVACY_NOTICE, TERMS_OF_USE)

#: One record per account: {_id: account id, privacyNotice: {...}, termsOfUse: {...}, explicitConsents: []}.
ACCOUNT_AGREEMENTS_COLLECTION = "account_agreements"


def agreement_problem(*, privacy_notice_version: str | None, terms_version: str | None, accepted_terms: bool) -> str | None:
    """Why a holder sign-up cannot record its agreements, or None."""
    if privacy_notice_version != PRIVACY_NOTICE.version:
        return "Read the current privacy notice before creating an account (reload the page if it changed)."
    if terms_version != TERMS_OF_USE.version or not accepted_terms:
        return "Accept the current terms of use to create an account (reload the page if they changed)."
    return None
