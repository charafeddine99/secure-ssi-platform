"""Holder sign-up (owner plan of 2026-12-12), through POST /auth/register with in-memory stores.

Step 1: the name and password rules are enforced by the server, whatever the web form does.
Step 2: the privacy notice (read), the terms (accepted) and explicit consents are recorded separately.
"""

from __future__ import annotations

from collections.abc import Iterator

import pytest

from app.domain.legal_documents import ACCOUNT_AGREEMENTS_COLLECTION, PRIVACY_NOTICE, TERMS_OF_USE
from tests.integration.test_step1_role_registration import SignUp


@pytest.fixture
def signup(monkeypatch: pytest.MonkeyPatch) -> Iterator[SignUp]:
    from app.main import app

    monkeypatch.setenv("IDENTITY_SELF_REGISTRATION_ENABLED", "true")
    state = SignUp()
    yield state
    app.dependency_overrides.clear()


AGREED = {"privacyNoticeVersion": PRIVACY_NOTICE.version, "termsVersion": TERMS_OF_USE.version, "acceptedTerms": True}


def _register(signup: SignUp, email: str, name: str, password: str, **agreement: object):  # noqa: ANN202
    return signup.client.post(
        "/api/v1/auth/register",
        json={"email": email, "displayName": name, "password": password, "role": "holder", **(agreement or AGREED)},
    )


def test_a_one_word_name_and_a_unicode_passphrase_sign_up(signup: SignUp) -> None:
    response = _register(signup, "cher@example.test", "  Cher ", "çok güzel bir şifre cümlesi")
    assert response.status_code == 202
    assert signup.account("cher@example.test").display_name == "Cher"


@pytest.mark.parametrize("name", ["   ", "A", "Bad\x00Name", "Evil\u202eeman", "x" * 201])
def test_an_unusable_name_creates_no_account(signup: SignUp, name: str) -> None:
    response = _register(signup, "bad-name@example.test", name, "correct horse battery staple")
    assert response.status_code == 422
    assert signup.account("bad-name@example.test") is None


def test_a_short_password_creates_no_account(signup: SignUp) -> None:
    response = _register(signup, "short@example.test", "Short Password", "only14chars!!!")
    assert response.status_code == 422
    assert "15" in response.json()["error"]["message"]
    assert signup.account("short@example.test") is None


# --- step 2: notice, terms and consent are separate records ----------------------------------------------

def test_the_documents_are_published_as_placeholders(signup: SignUp) -> None:
    documents = signup.client.get("/api/v1/auth/sign-up-documents").json()["documents"]
    assert {(d["kind"], d["status"]) for d in documents} == {
        ("privacy-notice", "PLACEHOLDER"), ("terms-of-use", "PLACEHOLDER"),
    }


def test_sign_up_records_the_notice_and_the_terms_apart_and_no_consent(signup: SignUp) -> None:
    assert _register(signup, "agree@example.test", "Agree", "correct horse battery staple").status_code == 202
    account = signup.account("agree@example.test")
    record = signup.world.database[ACCOUNT_AGREEMENTS_COLLECTION].find_one({"_id": account.id})
    assert record["privacyNotice"]["version"] == PRIVACY_NOTICE.version
    assert record["privacyNotice"]["status"] == "PLACEHOLDER"
    assert "acknowledgedAt" in record["privacyNotice"] and "acceptedAt" not in record["privacyNotice"]
    assert record["termsOfUse"]["version"] == TERMS_OF_USE.version and "acceptedAt" in record["termsOfUse"]
    assert record["explicitConsents"] == []


@pytest.mark.parametrize("agreement", [
    {"privacyNoticeVersion": PRIVACY_NOTICE.version, "termsVersion": TERMS_OF_USE.version, "acceptedTerms": False},
    {"privacyNoticeVersion": "old", "termsVersion": TERMS_OF_USE.version, "acceptedTerms": True},
    {"privacyNoticeVersion": PRIVACY_NOTICE.version, "termsVersion": "old", "acceptedTerms": True},
    {"acceptedTerms": True},
])
def test_without_the_current_notice_and_accepted_terms_no_account_is_made(signup: SignUp, agreement: dict) -> None:
    response = _register(signup, "no-terms@example.test", "No Terms", "correct horse battery staple", **agreement)
    assert response.status_code == 422
    assert signup.account("no-terms@example.test") is None
    assert signup.world.database[ACCOUNT_AGREEMENTS_COLLECTION].find_one({}) is None


def test_an_existing_address_gets_the_same_answer_and_no_new_record(signup: SignUp) -> None:
    first = _register(signup, "twice@example.test", "Twice", "correct horse battery staple")
    second = _register(signup, "twice@example.test", "Twice Again", "another long passphrase here")
    assert first.status_code == second.status_code == 202
    assert first.json()["message"] == second.json()["message"]
    assert signup.world.database[ACCOUNT_AGREEMENTS_COLLECTION].count_documents({}) == 1
