"""Holder sign-up (owner plan of 2026-12-12), through POST /auth/register with in-memory stores.

Step 1: the name and password rules are enforced by the server, whatever the web form does.
"""

from __future__ import annotations

from collections.abc import Iterator

import pytest

from tests.integration.test_step1_role_registration import SignUp


@pytest.fixture
def signup(monkeypatch: pytest.MonkeyPatch) -> Iterator[SignUp]:
    from app.main import app

    monkeypatch.setenv("IDENTITY_SELF_REGISTRATION_ENABLED", "true")
    state = SignUp()
    yield state
    app.dependency_overrides.clear()


def _register(signup: SignUp, email: str, name: str, password: str):  # noqa: ANN202
    return signup.client.post(
        "/api/v1/auth/register",
        json={"email": email, "displayName": name, "password": password, "role": "holder"},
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
