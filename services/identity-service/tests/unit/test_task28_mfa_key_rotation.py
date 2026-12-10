"""TASK 28: the TOTP sealing key can be rotated without breaking enrolments, and the rotation can be undone."""

from __future__ import annotations

import base64
import json
from dataclasses import replace
from pathlib import Path

import pytest

from app.application.services.step_up_service import FactorCipher
from app.config.step_up_settings import StepUpSettings, load_step_up_settings
from app.domain.persistence import PersistenceConfigurationError, PersistenceUnavailableError
from app.infrastructure.persistence.memory_db import MemoryCollection
from app.tools.mfa_key_rotation import rewrap, rollback, status

OLD, NEW = b"o" * 32, b"n" * 32


def settings(key: bytes = OLD, key_id: str = "1", previous: dict | None = None) -> StepUpSettings:
    return StepUpSettings(environment="test", required=False, dual_control_required=False, token_secret="s" * 40,
                          factor_key=key, factor_key_id=key_id, previous_factor_keys=previous or {})


def legacy_seal(user: str, secret: str, key: bytes) -> str:
    """How values were sealed before key versioning: hex, no prefix."""
    import secrets as s

    from cryptography.hazmat.primitives.ciphers.aead import AESGCM

    nonce = s.token_bytes(12)
    return (nonce + AESGCM(key).encrypt(nonce, secret.encode(), user.encode())).hex()


def test_new_values_name_their_key_and_old_unversioned_values_still_open() -> None:
    cipher = FactorCipher(settings())
    sealed = cipher.seal("u1", "JBSWY3DPEHPK3PXP")
    assert sealed.startswith("k1:") and "JBSWY3DPEHPK3PXP" not in sealed
    assert cipher.open("u1", sealed) == "JBSWY3DPEHPK3PXP"
    assert cipher.open("u1", legacy_seal("u1", "ABC", OLD)) == "ABC"
    with pytest.raises(PersistenceUnavailableError):
        cipher.open("u2", sealed)  # bound to the user id


def test_after_rotation_old_records_open_with_the_previous_key_only_while_it_is_configured() -> None:
    before = FactorCipher(settings()).seal("u1", "S1")
    rotated = FactorCipher(settings(NEW, "2", {"1": OLD}))
    assert rotated.open("u1", before) == "S1" and rotated.seal("u1", "S2").startswith("k2:")
    with pytest.raises(PersistenceUnavailableError):
        FactorCipher(settings(NEW, "2")).open("u1", before)  # old key removed too early: fails closed


def _factors() -> tuple[MemoryCollection, dict[str, str]]:
    old = FactorCipher(settings())
    collection = MemoryCollection()
    plain = {"u1": "SECRETONE", "u2": "SECRETTWO"}
    collection.insert_one({"_id": "u1", "userId": "u1", "secret": old.seal("u1", plain["u1"]), "pendingSecret": None})
    collection.insert_one({"_id": "u2", "userId": "u2", "secret": legacy_seal("u2", plain["u2"], OLD),
                           "pendingSecret": old.seal("u2", "PENDING2")})
    collection.insert_one({"_id": "u3", "userId": "u3", "secret": legacy_seal("u3", "LOST", b"x" * 32)})
    return collection, plain


def test_rewrap_dry_run_changes_nothing_and_status_counts_keys() -> None:
    collection, _ = _factors()
    snapshot = [dict(d) for d in collection.documents]
    rotated = FactorCipher(settings(NEW, "2", {"1": OLD}))
    assert status(collection, rotated) == {"currentKeyId": "2", "sealedValuesByKey": {"1": 2, "unversioned": 2},
                                           "unreadable": 1}
    report = rewrap(collection, rotated, write=False, journal=None)
    assert report["rewrapped"] == 3 and report["unreadable"] == 1 and collection.documents == snapshot


def test_rewrap_then_rollback(tmp_path: Path) -> None:
    collection, plain = _factors()
    original = {d["_id"]: dict(d) for d in collection.documents}
    rotated = FactorCipher(settings(NEW, "2", {"1": OLD}))
    journal = tmp_path / "journal.jsonl"
    report = rewrap(collection, rotated, write=True, journal=journal)
    assert report["rewrapped"] == 3 and report["unreadable"] == 1
    assert status(collection, rotated)["sealedValuesByKey"] == {"2": 3, "unversioned": 1}
    new_only = FactorCipher(settings(NEW, "2"))  # the old key can now go
    for user, secret in plain.items():
        assert new_only.open(user, collection.find_one({"_id": user})["secret"]) == secret
    assert collection.find_one({"_id": "u3"})["secret"] == original["u3"]["secret"]  # unreadable: untouched
    text = journal.read_text()
    assert all(secret not in text for secret in [*plain.values(), "PENDING2"])
    assert rollback(collection, journal, write=True)["restored"] == 3
    assert {d["_id"]: d for d in collection.documents} == original


def test_rewrap_never_overwrites_a_value_changed_meanwhile(tmp_path: Path) -> None:
    collection, _ = _factors()
    rotated = FactorCipher(settings(NEW, "2", {"1": OLD}))
    real_update = collection.update_one

    def enrol_meanwhile(filters, update, upsert=False):
        if filters.get("_id") == "u1":
            real_update({"_id": "u1"}, {"$set": {"secret": rotated.seal("u1", "FRESH")}})
        return real_update(filters, update, upsert)

    collection.update_one = enrol_meanwhile
    report = rewrap(collection, rotated, write=True, journal=tmp_path / "j.jsonl")
    assert report["changedMeanwhile"] == 1
    assert rotated.open("u1", collection.find_one({"_id": "u1"})["secret"]) == "FRESH"
    assert "u1" not in (tmp_path / "j.jsonl").read_text()


def test_settings_parse_previous_keys_and_refuse_mistakes() -> None:
    env = {"IDENTITY_MFA_FACTOR_KEY_BASE64": base64.b64encode(NEW).decode(), "IDENTITY_MFA_FACTOR_KEY_ID": "2",
           "IDENTITY_MFA_FACTOR_PREVIOUS_KEYS": "1:" + base64.b64encode(OLD).decode()}
    loaded = load_step_up_settings(env)
    assert loaded.factor_key_id == "2" and dict(loaded.previous_factor_keys) == {"1": OLD}
    assert "o" * 32 not in repr(loaded)
    for bad in ("2:" + base64.b64encode(OLD).decode(), "1:" + base64.b64encode(NEW).decode(), "1:short",
                "1:" + base64.b64encode(OLD).decode() + ";1:" + base64.b64encode(b"z" * 32).decode()):
        with pytest.raises(PersistenceConfigurationError):
            load_step_up_settings({**env, "IDENTITY_MFA_FACTOR_PREVIOUS_KEYS": bad})
    with pytest.raises(PersistenceConfigurationError):
        load_step_up_settings({**env, "IDENTITY_MFA_FACTOR_KEY_ID": "bad id!"})
    assert replace(loaded, factor_key_id="3").factor_key_id == "3"


def test_the_journal_line_shape_is_stable(tmp_path: Path) -> None:
    collection, _ = _factors()
    journal = tmp_path / "j.jsonl"
    rewrap(collection, FactorCipher(settings(NEW, "2", {"1": OLD})), write=True, journal=journal)
    first = json.loads(journal.read_text().splitlines()[0])
    assert set(first) == {"id", "field", "old", "new"} and first["new"].startswith("k2:")
