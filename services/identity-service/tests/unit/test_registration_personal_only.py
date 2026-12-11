"""Public sign-up gives no organization or platform power; issuer/verifier come from organizations."""

import pytest
from pydantic import ValidationError

from app.api.v1 import registration
from app.api.v1.registration import RegisterRequest


@pytest.mark.parametrize("role", ["issuer", "verifier", "trust_reviewer", "platform_auditor"])
def test_sign_up_accepts_no_role_but_holder_and_invited_admin(role: str) -> None:
    # Refused by the schema in every environment, so the request never reaches account creation.
    with pytest.raises(ValidationError):
        RegisterRequest(email="new@example.test", display_name="New Person",
                        password="long-enough-passphrase-2026", role=role)


def test_the_old_organization_fields_are_gone() -> None:
    with pytest.raises(ValidationError):
        RegisterRequest(email="new@example.test", display_name="New Person", password="long-enough-passphrase-2026",
                        organization="Example Org", purpose="Issue things")


def test_the_legacy_switch_and_onboarding_queue_are_gone() -> None:
    assert not hasattr(registration, "_legacy_role_applications_enabled")
    assert not hasattr(registration, "ONBOARDING_COLLECTION")
    assert set(registration._MESSAGES) == set(registration._CONFIRM_MESSAGES) == {"holder", "admin"}


def test_admin_still_needs_an_invitation() -> None:
    assert registration._MESSAGES["admin"].startswith("If the invitation is valid")
