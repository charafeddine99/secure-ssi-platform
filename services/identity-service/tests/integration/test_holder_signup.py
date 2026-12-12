"""Holder sign-up (owner plan of 2026-12-12), through POST /auth/register with in-memory stores.

Step 1: the name and password rules are enforced by the server, whatever the web form does.
Step 2: the privacy notice (read), the terms (accepted) and explicit consents are recorded separately.
Step 3: a new account stays pending until a 6-digit e-mail code (or the link) confirms the address.
"""

from __future__ import annotations

import hashlib
import hmac
import logging
import re
from collections.abc import Iterator
from datetime import timedelta

import pytest

from app.domain.exceptions import EmailVerificationRateLimitedError, EmailVerificationTokenInvalidError
from app.domain.legal_documents import ACCOUNT_AGREEMENTS_COLLECTION, PRIVACY_NOTICE, TERMS_OF_USE
from tests.integration.test_step1_role_registration import SignUp
from tests.unit.test_p01_email_verification import World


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


# --- step 3: pending account, 6-digit e-mail code -------------------------------------------------------

ADDRESS = "new.person@example.test"


def _code(world: World) -> str:
    match = re.search(r"\n {4}([0-9]{6})\n", world.sender.sent[-1].text)
    assert match, "the e-mail carries a 6-digit code"
    return match.group(1)


def _wrong(code: str) -> str:
    return f"{(int(code) + 1) % 1_000_000:06d}"


def _account(world: World) -> str:
    return world.users.get_by_username(ADDRESS).id


def test_a_new_account_is_pending_and_the_code_confirms_it() -> None:
    world = World()
    world.register()
    account = _account(world)
    assert world.service.blocks_sign_in(account) and world.service.status(account) == "UNVERIFIED"
    assert world.service.confirm_code(ADDRESS, _code(world)) == account
    assert not world.service.blocks_sign_in(account) and world.service.status(account) == "VERIFIED"


def test_only_an_hmac_of_the_code_under_the_server_secret_is_stored() -> None:
    world = World()
    world.register()
    code = _code(world)
    record = world.tokens.find_one({"_id": _account(world)})
    assert code not in repr(record)
    assert record["codeMac"] != hashlib.sha256(code.encode()).hexdigest()
    secret = world.service._settings.code_secret.encode()
    expected = hmac.new(secret, f"email-code:{_account(world)}:{code}".encode(), hashlib.sha256).hexdigest()
    assert record["codeMac"] == expected


def test_five_wrong_attempts_use_the_code_up() -> None:
    world = World()
    world.register()
    code = _code(world)
    for _ in range(5):
        with pytest.raises(EmailVerificationTokenInvalidError):
            world.service.confirm_code(ADDRESS, _wrong(code))
    with pytest.raises(EmailVerificationTokenInvalidError):
        world.service.confirm_code(ADDRESS, code)
    assert world.service.blocks_sign_in(_account(world))


def test_the_code_expires_after_fifteen_minutes() -> None:
    world = World()
    world.register()
    code = _code(world)
    world.clock.now += timedelta(minutes=15, seconds=1)
    with pytest.raises(EmailVerificationTokenInvalidError):
        world.service.confirm_code(ADDRESS, code)


def test_the_code_works_once_and_the_link_is_used_up_with_it() -> None:
    world = World()
    world.register()
    code, link_token = _code(world), world.token()
    world.service.confirm_code(ADDRESS, code)
    with pytest.raises(EmailVerificationTokenInvalidError):
        world.service.confirm_code(ADDRESS, code)
    with pytest.raises(EmailVerificationTokenInvalidError):
        world.service.confirm(link_token)


def test_using_the_link_uses_the_code_up() -> None:
    world = World()
    world.register()
    code = _code(world)
    world.service.confirm(world.token())
    with pytest.raises(EmailVerificationTokenInvalidError):
        world.service.confirm_code(ADDRESS, code)


def test_a_new_e_mail_cancels_the_old_code_and_waits_a_minute() -> None:
    world = World()
    world.register()
    old = _code(world)
    assert world.service.resend(ADDRESS) is None  # within 60 seconds: nothing new is sent
    world.clock.now += timedelta(seconds=61)
    pending = world.service.resend(ADDRESS)
    assert pending is not None and pending.code != ""
    if pending.code != old:
        with pytest.raises(EmailVerificationTokenInvalidError):
            world.service.confirm_code(ADDRESS, old)
    world.service.confirm_code(ADDRESS, pending.code)


def test_at_most_three_e_mails_an_hour_counting_the_first() -> None:
    world = World()
    world.register()  # 1
    for _ in range(2):  # 2 and 3
        world.clock.now += timedelta(seconds=61)
        assert world.service.resend(ADDRESS) is not None
    world.clock.now += timedelta(seconds=61)
    with pytest.raises(EmailVerificationRateLimitedError):
        world.service.resend(ADDRESS)


def test_an_unknown_address_fails_the_same_way() -> None:
    world = World()
    world.register()
    with pytest.raises(EmailVerificationTokenInvalidError):
        world.service.confirm_code("nobody@example.test", _code(world))


def test_codes_are_never_logged_audited_or_shown_in_repr(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG)
    world = World()
    world.register()
    code = _code(world)
    world.clock.now += timedelta(seconds=61)
    pending = world.service.resend(ADDRESS)
    assert pending.code not in repr(pending) and "redacted" in repr(pending)
    world.service.confirm_code(ADDRESS, pending.code)
    assert code not in caplog.text and pending.code not in caplog.text
    assert code not in repr(world.audit.__dict__) and pending.code not in repr(world.audit.__dict__)


def test_the_confirm_code_route_answers_without_signing_in(monkeypatch: pytest.MonkeyPatch) -> None:
    from fastapi.testclient import TestClient

    from app.api.v1.dependencies import get_audit_event_repository, get_email_verification_service
    from app.main import app

    world = World()
    world.register()
    app.dependency_overrides.update({
        get_email_verification_service: lambda: world.service,
        get_audit_event_repository: lambda: world.audit,
    })
    try:
        client = TestClient(app, raise_server_exceptions=False)
        url = "/api/v1/auth/email-verification/confirm-code"
        wrong = client.post(url, json={"email": ADDRESS, "code": _wrong(_code(world))})
        unknown = client.post(url, json={"email": "nobody@example.test", "code": _code(world)})
        assert wrong.status_code == unknown.status_code and wrong.status_code >= 400
        assert wrong.json()["error"]["code"] == unknown.json()["error"]["code"]
        assert client.post(url, json={"email": ADDRESS, "code": "12345"}).status_code == 422
        ok = client.post(url, json={"email": ADDRESS, "code": _code(world)})
        assert ok.status_code == 204 and ok.content == b""
        assert "set-cookie" not in ok.headers
    finally:
        app.dependency_overrides.clear()
