"""Holder sign-up (owner plan of 2026-12-12), through POST /auth/register with in-memory stores.

Step 1: the name and password rules are enforced by the server, whatever the web form does.
Step 2: the privacy notice (read), the terms (accepted) and explicit consents are recorded separately.
Step 3: a new account stays pending until a 6-digit e-mail code (or the link) confirms the address.
Step 4: anti-automation on top of the gateway's per-IP limit: proof-of-work (ALTCHA format, checked by the
server), a honeypot field and a per-address limit.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import logging
import re
from collections.abc import Iterator
from datetime import timedelta

import pytest

from app.config.sign_up_protection_settings import load_sign_up_protection_settings
from app.domain.exceptions import EmailVerificationRateLimitedError, EmailVerificationTokenInvalidError
from app.domain.persistence import PersistenceConfigurationError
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


# --- step 4: proof-of-work, honeypot, per-address limit --------------------------------------------------

@pytest.fixture
def guarded(monkeypatch: pytest.MonkeyPatch) -> Iterator[SignUp]:
    from app.main import app

    monkeypatch.setenv("IDENTITY_SELF_REGISTRATION_ENABLED", "true")
    state = SignUp(challenge_required=True)
    yield state
    app.dependency_overrides.clear()


def _solve(challenge: dict, *, number_shift: int = 0) -> str:
    """What the browser does: find the number whose hash matches, then send it back."""
    for number in range(challenge["maxnumber"] + 1):
        if hashlib.sha256(f"{challenge['salt']}{number}".encode()).hexdigest() == challenge["challenge"]:
            solution = {key: challenge[key] for key in ("algorithm", "challenge", "salt", "signature")}
            solution["number"] = number + number_shift
            return base64.b64encode(json.dumps(solution).encode()).decode()
    raise AssertionError("no solution in range")


def _challenge(state: SignUp) -> dict:
    response = state.client.get("/api/v1/auth/sign-up-challenge")
    assert response.status_code == 200 and response.headers["cache-control"] == "no-store"
    return response.json()


def _register_with(state: SignUp, email: str, **extra: object):  # noqa: ANN202
    body = {"email": email, "displayName": "Guarded", "password": "correct horse battery staple",
            "role": "holder", **AGREED, **extra}
    return state.client.post("/api/v1/auth/register", json=body)


def test_the_challenge_has_the_altcha_fields(guarded: SignUp) -> None:
    challenge = _challenge(guarded)
    assert challenge["required"] is True and challenge["algorithm"] == "SHA-256"
    assert {"challenge", "salt", "signature", "maxnumber"} <= challenge.keys() and "?expires=" in challenge["salt"]


def test_without_a_solved_challenge_no_account_is_made(guarded: SignUp) -> None:
    response = _register_with(guarded, "bot@example.test")
    assert response.status_code == 400 and response.json()["error"]["code"] == "SIGN_UP_CHALLENGE_INVALID"
    assert guarded.account("bot@example.test") is None


def test_a_solved_challenge_signs_up_once_and_cannot_be_replayed(guarded: SignUp) -> None:
    proof = _solve(_challenge(guarded))
    assert _register_with(guarded, "first@example.test", proofOfWork=proof).status_code == 202
    assert guarded.account("first@example.test") is not None
    replay = _register_with(guarded, "second@example.test", proofOfWork=proof)
    assert replay.status_code == 400 and guarded.account("second@example.test") is None


def test_a_wrong_number_a_forged_signature_or_an_expired_challenge_is_refused(guarded: SignUp) -> None:
    assert _register_with(guarded, "w@example.test", proofOfWork=_solve(_challenge(guarded), number_shift=1)).status_code == 400
    forged = _challenge(guarded)
    forged["signature"] = "0" * 64
    assert _register_with(guarded, "f@example.test", proofOfWork=_solve(forged)).status_code == 400
    late = _challenge(guarded)
    guarded.world.clock.now += timedelta(minutes=11)
    assert _register_with(guarded, "l@example.test", proofOfWork=_solve(late)).status_code == 400
    assert _register_with(guarded, "g@example.test", proofOfWork="not base64 json").status_code == 400


def test_a_filled_honeypot_gets_the_usual_answer_and_creates_nothing(guarded: SignUp) -> None:
    real = _register_with(guarded, "person@example.test", proofOfWork=_solve(_challenge(guarded)))
    bot = _register_with(guarded, "filler@example.test", website="http://spam.example")
    assert bot.status_code == real.status_code == 202 and bot.json()["message"] == real.json()["message"]
    assert guarded.account("filler@example.test") is None
    assert guarded.world.database[ACCOUNT_AGREEMENTS_COLLECTION].count_documents({}) == 1


def test_sign_up_is_limited_per_address_on_top_of_the_ip_limit(signup: SignUp) -> None:
    for _ in range(5):
        assert _register(signup, "busy@example.test", "Busy", "correct horse battery staple").status_code == 202
    limited = _register(signup, "busy@example.test", "Busy", "correct horse battery staple")
    assert limited.status_code == 429 and limited.json()["error"]["code"] == "REGISTRATION_RATE_LIMITED"
    assert "retry-after" in limited.headers
    assert _register(signup, "other@example.test", "Other", "correct horse battery staple").status_code == 202


def test_the_challenge_cannot_be_switched_off_or_unkeyed_in_production() -> None:
    assert load_sign_up_protection_settings({}).challenge.required is True
    assert load_sign_up_protection_settings({"IDENTITY_SIGNUP_CHALLENGE_REQUIRED": "false"}).challenge.required is False
    production = {"IDENTITY_ENVIRONMENT": "production", "IDENTITY_SIGNUP_CHALLENGE_SECRET": "k" * 40}
    assert load_sign_up_protection_settings(production).challenge.required is True
    with pytest.raises(PersistenceConfigurationError):
        load_sign_up_protection_settings({**production, "IDENTITY_SIGNUP_CHALLENGE_REQUIRED": "false"})
    with pytest.raises(PersistenceConfigurationError):
        load_sign_up_protection_settings({"IDENTITY_ENVIRONMENT": "production"})
    assert "k" * 40 not in repr(load_sign_up_protection_settings(production))


# --- step 5: a fresh factor for sensitive wallet operations ----------------------------------------------

def test_resume_and_revoke_need_a_fresh_factor_and_suspend_does_not() -> None:
    from fastapi.testclient import TestClient

    from app.api.v1.dependencies import get_managed_key_service, get_step_up_service
    from app.application.services.step_up_service import StepUpRequiredError
    from app.main import app
    from tests.integration.test_managed_key_api import _headers
    from tests.unit.test_managed_key_service import WALLET_ID, Runtime

    class StrictStepUp:
        """Accepts only the token 'fresh', as if it had just been minted after a passkey or code check."""

        def __init__(self) -> None:
            self.actions: list[tuple[str, str]] = []

        def require(self, principal, token, *, action, resource) -> None:  # noqa: ANN001
            self.actions.append((action, resource))
            if token != "fresh":
                raise StepUpRequiredError("Fresh authentication is required.")

        def require_privileged_factor(self, *args, **kwargs) -> None:  # noqa: ANN002, ANN003
            return None  # holders are not privileged accounts

    runtime, strict = Runtime(), StrictStepUp()
    app.dependency_overrides[get_managed_key_service] = lambda: runtime.service
    app.dependency_overrides[get_step_up_service] = lambda: strict
    try:
        with TestClient(app, raise_server_exceptions=False) as client:
            base = f"/api/v1/wallets/{WALLET_ID}/keys"
            key = client.post(base, json={}, headers={**_headers(client, "holder"), "Idempotency-Key": "step5-key-0001"}).json()["keyId"]
            reason = {"reason": "holder plan step 5 test"}
            suspended = client.post(f"{base}/{key}/suspend", json=reason, headers=_headers(client, "holder"))
            assert suspended.status_code == 200, suspended.text
            for action in ("resume", "revoke"):
                refused = client.post(f"{base}/{key}/{action}", json=reason, headers=_headers(client, "holder"))
                assert refused.status_code == 403, (action, refused.text)
            resumed = client.post(f"{base}/{key}/resume", json=reason,
                                  headers={**_headers(client, "holder"), "X-Step-Up-Token": "fresh"})
            assert resumed.status_code == 200, resumed.text
            revoked = client.post(f"{base}/{key}/revoke", json=reason,
                                  headers={**_headers(client, "holder"), "X-Step-Up-Token": "fresh"})
            assert revoked.status_code == 200, revoked.text
            assert ("wallet.key.resume", key) in strict.actions and ("wallet.key.revoke", key) in strict.actions
            assert not any(action == "wallet.key.suspend" for action, _ in strict.actions)
    finally:
        app.dependency_overrides.clear()


# --- step 6: removing never-confirmed sign-ups after 7 days; report on existing accounts ------------------

def _seeded_database():  # noqa: ANN202
    from datetime import UTC, datetime

    from app.infrastructure.persistence.memory_db import MemoryDatabase

    now = datetime(2026, 12, 20, 12, 0, tzinfo=UTC)
    database = MemoryDatabase()

    def account(account_id: str, *, roles=("holder",), state=None, deleted=False, wallet=False) -> None:  # noqa: ANN001
        database["users"].insert_one({"_id": account_id, "username": f"{account_id}@example.test",
                                      "roles": list(roles), "deletedAt": now if deleted else None})
        if state is not None:
            database["email_verification_state"].insert_one({"_id": account_id, **state})
            database["email_verification_tokens"].insert_one({"_id": account_id, "tokenHash": "h-" + account_id})
            database[ACCOUNT_AGREEMENTS_COLLECTION].insert_one({"_id": account_id})
        if wallet:
            database["holder_wallets"].insert_one({"_id": "w-" + account_id, "ownerUserId": account_id})

    old, recent = now - timedelta(days=8), now - timedelta(days=6)
    account("stale", state={"required": True, "verifiedAt": None, "createdAt": old})
    account("recent", state={"required": True, "verifiedAt": None, "createdAt": recent})
    account("confirmed", state={"required": True, "verifiedAt": old, "createdAt": old})
    account("legacy")  # no verification record at all
    account("staff", roles=("admin",), state={"required": True, "verifiedAt": None, "createdAt": old})
    account("walleted", state={"required": True, "verifiedAt": None, "createdAt": old}, wallet=True)
    account("deleted", state={"required": True, "verifiedAt": None, "createdAt": old}, deleted=True)
    return database, now


def test_only_week_old_unconfirmed_walletless_holder_sign_ups_are_planned() -> None:
    from copy import deepcopy

    from app.application.services import unconfirmed_account_cleanup as cleanup

    database, now = _seeded_database()
    before = {name: deepcopy(database[name].documents) for name in ("users", "email_verification_state")}
    assert [c.account_id for c in cleanup.plan(database, now)] == ["stale"]
    assert {name: database[name].documents for name in before} == before  # the plan writes nothing


def test_purge_removes_only_the_planned_account_with_its_records_and_audits_it() -> None:
    from app.application.services import unconfirmed_account_cleanup as cleanup

    database, now = _seeded_database()
    audited: list[str] = []
    assert cleanup.purge(database, now, record_removal=audited.append) == ["stale"] == audited
    assert database["users"].find_one({"_id": "stale"}) is None
    for name in ("email_verification_state", "email_verification_tokens", ACCOUNT_AGREEMENTS_COLLECTION):
        assert database[name].find_one({"_id": "stale"}) is None
    for kept in ("recent", "confirmed", "legacy", "staff", "walleted", "deleted"):
        assert database["users"].find_one({"_id": kept}) is not None, kept


def test_an_address_confirmed_during_the_purge_keeps_its_account() -> None:
    from app.application.services import unconfirmed_account_cleanup as cleanup

    database, now = _seeded_database()
    tokens = database["email_verification_tokens"]
    original = tokens.delete_one

    def confirm_meanwhile(filters):  # noqa: ANN001, ANN202
        database["email_verification_state"].update_one({"_id": "stale"}, {"$set": {"verifiedAt": now}})
        return original(filters)

    tokens.delete_one = confirm_meanwhile
    assert cleanup.purge(database, now, record_removal=lambda _: None) == []
    assert database["users"].find_one({"_id": "stale"}) is not None


def test_the_report_never_marks_accounts_without_evidence_as_confirmed(capsys: pytest.CaptureFixture) -> None:
    from app.tools.email_verification_report import build_report

    database, _ = _seeded_database()
    report = build_report(database, include_ids=True)
    assert report["totals"] == {"CONFIRMED": 1, "PENDING": 4, "NO_EVIDENCE": 1}
    assert report["accountIds"]["NO_EVIDENCE"] == ["legacy"]
    assert report["deletedAccountsSkipped"] == 1
    assert "@" not in json.dumps(report, default=str)  # no addresses in the output


def test_the_apply_switch_refuses_a_mismatched_database_name(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.tools.unconfirmed_accounts import main

    monkeypatch.setenv("IDENTITY_MONGO_DATABASE", "secure_identity")
    monkeypatch.delenv("IDENTITY_MONGO_URI", raising=False)
    assert main(["--apply", "--database", "something_else"]) == 2


# --- step 7: internal account levels ----------------------------------------------------------------------

@pytest.mark.parametrize(("email", "passkey", "app", "level"), [
    ("PENDING", False, False, 0),
    ("NO_EVIDENCE", True, True, 0),  # no confirmation on record: never counted as confirmed
    ("CONFIRMED", False, False, 1),
    ("CONFIRMED", False, True, 2),
    ("CONFIRMED", True, False, 2),
])
def test_levels_follow_the_evidence_only(email: str, passkey: bool, app: bool, level: int) -> None:
    from app.domain.account_levels import account_level

    result = account_level(email_status=email, passkey=passkey, authenticator_app=app)
    assert result.level == level and result.identity_checked is False


def test_only_a_recorded_confirmation_maps_to_confirmed() -> None:
    from app.domain.account_levels import email_status_from

    assert email_status_from("VERIFIED") == "CONFIRMED"
    assert email_status_from("UNVERIFIED") == "PENDING"
    assert email_status_from("NOT_REQUIRED") == email_status_from("UNKNOWN") == "NO_EVIDENCE"


def test_the_level_route_says_it_is_not_a_standard_level() -> None:
    from fastapi.testclient import TestClient

    from app.main import app
    from tests.integration.test_managed_key_api import _headers

    with TestClient(app, raise_server_exceptions=False) as client:
        response = client.get("/api/v1/auth/account-level", headers=_headers(client, "holder"))
        assert response.status_code == 200, response.text
        body = response.json()
        assert body["level"] in (0, 1, 2) and body["identityChecked"] is False
        assert "not NIST IAL/AAL" in body["note"]
        assert client.get("/api/v1/auth/account-level").status_code == 401
