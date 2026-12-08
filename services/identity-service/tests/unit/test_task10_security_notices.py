"""TASK 10: every change to how an account signs in tells its owner.

Adding an authenticator app and replacing one are different events: a replacement means the codes from the
old app stopped working, so it gets its own notice. Covers the HTTP route end to end with a recording notifier.
"""

from __future__ import annotations

import time
from typing import Any

import pyotp
import pytest
from fastapi.testclient import TestClient

from app.api.v1.dependencies import (
    get_current_principal,
    get_notification_dispatcher,
    get_security_notifier,
    get_step_up_service,
    get_webauthn_service,
)
from app.application.services.security_notifications import TEMPLATES, InlineDispatcher, NoticeKind
from app.main import app
from tests.unit.test_advisor_security_controls import (  # noqa: F401 - pytest fixtures
    HOLDER_PASSWORD,
    FakeWebAuthn,
    api,
    audit,
    holder,
    step_up,
)


class RecordingNotifier:
    def __init__(self) -> None:
        self.sent: list[tuple[str, NoticeKind]] = []

    def notify(self, user_id: str, kind: NoticeKind, *, link: str | None = None) -> str:
        self.sent.append((user_id, kind))
        return "sent"


@pytest.fixture
def notices(api: TestClient):  # noqa: F811
    notifier = RecordingNotifier()
    who = holder()
    service = step_up(binding=False)
    app.dependency_overrides.update({
        get_current_principal: lambda: who,
        get_step_up_service: lambda: service,
        get_webauthn_service: lambda: FakeWebAuthn(enrolled=False),
        get_security_notifier: lambda: notifier,
        get_notification_dispatcher: InlineDispatcher,
    })
    return api, notifier, who


def _next_code(secret: str) -> str:
    """The code of the next 30 s step: still accepted, and not the one just used (replay protection)."""
    return pyotp.TOTP(secret).at(time.time() + 30)


def _enroll(client: TestClient, current_code: str | None = None) -> str:
    body: dict[str, Any] = {"password": HOLDER_PASSWORD}
    if current_code:
        body["currentCode"] = current_code
    response = client.post("/api/v1/auth/mfa/totp", json=body)
    assert response.status_code == 200, response.text
    secret = response.json()["secret"]
    assert client.post("/api/v1/auth/mfa/totp/confirm", json={"code": pyotp.TOTP(secret).now()}).status_code == 200
    return secret


def test_first_authenticator_app_sends_the_added_notice(notices) -> None:
    client, notifier, who = notices
    _enroll(client)
    assert notifier.sent == [(who.id, NoticeKind.TOTP_ADDED)]


def test_replacing_the_authenticator_app_sends_the_replaced_notice(notices) -> None:
    client, notifier, who = notices
    first = _enroll(client)
    _enroll(client, current_code=_next_code(first))
    assert notifier.sent == [(who.id, NoticeKind.TOTP_ADDED), (who.id, NoticeKind.TOTP_REPLACED)]


def test_a_replacement_that_is_not_confirmed_sends_nothing(notices) -> None:
    client, notifier, who = notices
    first = _enroll(client)
    started = client.post("/api/v1/auth/mfa/totp", json={"password": HOLDER_PASSWORD, "currentCode": _next_code(first)})
    assert started.status_code == 200
    wrong = client.post("/api/v1/auth/mfa/totp/confirm", json={"code": "000000"})
    assert wrong.status_code != 200
    assert notifier.sent == [(who.id, NoticeKind.TOTP_ADDED)]


def test_every_notice_kind_has_a_complete_template() -> None:
    assert set(TEMPLATES) == set(NoticeKind)
    subject, body = TEMPLATES[NoticeKind.TOTP_REPLACED]
    assert "replaced" in subject and "{" not in body
    assert "previous app no longer work" in body
