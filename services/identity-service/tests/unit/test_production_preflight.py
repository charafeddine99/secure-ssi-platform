"""The production preflight: categories, outcomes, verdicts, and never a value in its output."""

import base64
import json
from pathlib import Path

import pytest

from app.tools.production_preflight import (
    BLOCKED,
    CATEGORIES,
    FAIL,
    NOT_VERIFIABLE,
    OWNER_ITEMS,
    PASS,
    WARNING,
    main,
    read_env_file,
    run_checks,
    verdict,
)


def _key(fill: str) -> str:
    return base64.b64encode(fill.encode() * 32).decode()


ISSUER = "did:web:ssi.example.org"
# Synthetic test values only: long random-looking strings, no real credential anywhere.
GOOD = {
    "IDENTITY_ENVIRONMENT": "production",
    "RECOVERY_ENVIRONMENT": "production",
    "GATEWAY_ENVIRONMENT": "production",
    "IDENTITY_AUTH_JWT_SECRET": "J7" * 20,
    "IDENTITY_AUTH_JWT_ISSUER": "ssi-identity-prod",
    "IDENTITY_AUTH_JWT_AUDIENCE": "ssi-identity-prod-api",
    "IDENTITY_AUTH_FIXTURE_USERS_ENABLED": "false",
    "IDENTITY_AUTH_USER_PROVIDER": "mongodb",
    "IDENTITY_RECOVERY_GRANT_SECRET": "G3" * 20,
    "IDENTITY_STEP_UP_SECRET": "S5" * 20,
    "IDENTITY_EMAIL_CODE_SECRET": "E7" * 20,
    "IDENTITY_SIGNUP_CHALLENGE_SECRET": "P3" * 20,
    "RECOVERY_STEP_UP_SECRET": "R9" * 20,
    "FRAUD_INTERNAL_SERVICE_TOKEN": "F4" * 20,
    "SECURITY_EVENT_PSEUDONYM_KEY": "P8" * 20,
    "MONGO_INITDB_ROOT_PASSWORD": "Root" + "q1" * 10,
    "MONGO_APP_PASSWORD": "App" + "w2" * 10,
    "MONGO_RECOVERY_PASSWORD": "Rec" + "e3" * 10,
    "MONGO_INTEL_PASSWORD": "Int" + "r4" * 10,
    "MONGO_LEDGER_PASSWORD": "Led" + "t5" * 10,
    "MONGO_BACKUP_READER_PASSWORD": "Bak" + "y6" * 10,
    "IDENTITY_MFA_FACTOR_KEY_BASE64": _key("m"),
    "IDENTITY_REVOCATION_LEDGER_MAC_KEY_BASE64": _key("l"),
    "RECOVERY_SHARE_ENVELOPE_KEY_BASE64": _key("r"),
    "IDENTITY_MONGO_ENABLED": "true",
    "IDENTITY_MONGO_URI": "mongodb://identity_app:" + "App" + "w2" * 10 + "@db.internal:27017/secure_identity?tls=true",
    "RECOVERY_MONGO_URI": "mongodb://recovery_app:" + "Rec" + "e3" * 10 + "@db.internal:27017/secure_recovery?tls=true",
    "FRAUD_INTEL_MONGO_URI": "mongodb://intel_app:" + "Int" + "r4" * 10 + "@db.internal:27017/secure_security_intel?tls=true",
    "IDENTITY_REVOCATION_LEDGER_URI": "mongodb://ledger_app:" + "Led" + "t5" * 10 + "@db.internal:27017/ledger?tls=true",
    "IDENTITY_REVOCATION_ANCHOR_PATH": "/var/lib/ssi/anchor",
    "IDENTITY_LOGIN_THROTTLE_ENABLED": "true",
    "GATEWAY_LOGIN_SPRAY_GUARD_ENABLED": "true",
    "GATEWAY_RATE_LIMIT_STORE": "redis",
    "REDIS_PASSWORD": "Red" + "u7" * 10,
    "GATEWAY_REDIS_URL": "redis://:" + "Red" + "u7" * 10 + "@redis:6379/0",
    "GATEWAY_LOGIN_SPRAY_KEY_BASE64": _key("g"),
    "IDENTITY_WEBAUTHN_ORIGIN": "https://ssi.example.org",
    "IDENTITY_WEBAUTHN_RP_ID": "ssi.example.org",
    "IDENTITY_WEB_ORIGIN": "https://ssi.example.org",
    "CORS_ORIGINS": "https://ssi.example.org",
    "FRAUD_CORS_ORIGINS": "https://ssi.example.org",
    "IDENTITY_STATUS_LIST_PUBLIC_BASE_URL": "https://ssi.example.org/api/v1/status-lists",
    "IDENTITY_OID4VCI_CREDENTIAL_ISSUER": "https://ssi.example.org",
    "GATEWAY_HSTS_ENABLED": "true",
    "GATEWAY_TRUSTED_PROXY_HOST": "10.0.0.2",
    "IDENTITY_EMAIL_ENABLED": "true",
    "IDENTITY_EMAIL_PROVIDER": "smtp",
    "IDENTITY_EMAIL_FROM_ADDRESS": "security@ssi.example.org",
    "IDENTITY_SMTP_HOST": "smtp.mail.example.org",
    "IDENTITY_SMTP_USERNAME": "ssi-mailer",
    "IDENTITY_SMTP_PASSWORD": "Mail" + "k7" * 10,
    "IDENTITY_SMTP_SECURITY": "starttls",
    "IDENTITY_PASSWORD_RESET_ENABLED": "true",
    "IDENTITY_KMS_ENABLED_PROVIDERS": "remote-kms",
    "IDENTITY_KMS_DEFAULT_PROVIDER": "remote-kms",
    "IDENTITY_KMS_DEVELOPMENT_PROVIDER_ENABLED": "false",
    "IDENTITY_KMS_REMOTE_BASE_URL": "https://kms.internal",
    "IDENTITY_KMS_REMOTE_AUTH_TOKEN_ENV": "IDENTITY_KMS_REMOTE_AUTH_TOKEN",
    "IDENTITY_ISSUER_KEY_PROVIDER": "remote-kms",
    "IDENTITY_ISSUER_DID": ISSUER,
    "IDENTITY_ISSUER_KMS_KEY_REFERENCE": "kms://issuer-key",
    "IDENTITY_ISSUER_KMS_VERIFICATION_METHOD": ISSUER + "#key-1",
    "IDENTITY_STATUS_KMS_KEY_REFERENCE": "kms://status-key",
    "IDENTITY_STATUS_KMS_VERIFICATION_METHOD": ISSUER + "#status-1",
    "IDENTITY_ISSUER_KMS_AUTH_TOKEN_ENV": "IDENTITY_ISSUER_KMS_TOKEN",
    "IDENTITY_STATUS_KMS_AUTH_TOKEN_ENV": "IDENTITY_STATUS_KMS_TOKEN",
    "OID4VP_REQUEST_SIGNING_KEY": base64.urlsafe_b64encode(b"o" * 32).decode().rstrip("="),
    "IDENTITY_PLATFORM_BACKUP_ENABLED": "true",
    "IDENTITY_PLATFORM_BACKUP_DIR": "/var/backups/ssi",
    "IDENTITY_PLATFORM_BACKUP_KMS_KEY_REFERENCE": "kms://backup-key",
    "IDENTITY_PLATFORM_BACKUP_INTERVAL_SECONDS": "86400",
    "IDENTITY_PLATFORM_BACKUP_RETENTION_SECONDS": str(30 * 24 * 3600),
    "IDENTITY_PLATFORM_BACKUP_RECOVERY_URI": "mongodb://backup_reader:" + "Bak" + "y6" * 10 + "@db.internal:27017/?tls=true",
    "IDENTITY_AUDIT_OUTBOX_ENABLED": "true",
}

SECURE_SERVICE = {
    "read_only": True, "cap_drop": ["ALL"], "restart": "unless-stopped",
    "healthcheck": {"test": ["CMD", "true"]}, "deploy": {"resources": {"limits": {"memory": "512M"}}},
}
COMPOSE = {"services": {
    "api-gateway": {**SECURE_SERVICE, "image": "gw@sha256:" + "a" * 64,
                    "ports": [{"host_ip": "0.0.0.0", "target": 8000, "published": "443"}]},
    "identity-service": {**SECURE_SERVICE, "image": "id@sha256:" + "b" * 64},
    "mongodb": {"image": "mongo@sha256:" + "c" * 64, "restart": "always", "healthcheck": {"test": ["CMD", "true"]},
                "mem_limit": "2g", "volumes": [{"type": "volume", "source": "mongo-data", "target": "/data/db"}]},
}}


def outcomes(values, **kwargs) -> dict[str, str]:
    return {check.name: check.outcome for check in run_checks(values, **kwargs)}


def test_every_category_is_checked_and_every_outcome_is_known() -> None:
    checks = run_checks(GOOD, compose=COMPOSE)
    assert {check.category for check in checks} == set(CATEGORIES)
    assert {check.outcome for check in checks} <= {PASS, FAIL, WARNING, BLOCKED, NOT_VERIFIABLE}


def test_a_complete_file_is_not_ready_until_the_owner_items_are_confirmed() -> None:
    checks = run_checks(GOOD, compose=COMPOSE)
    assert not [c.name for c in checks if c.outcome == FAIL]
    assert verdict(checks) == "NOT_READY"
    blocked = {c.name for c in checks if c.outcome == BLOCKED}
    assert any("KMS/HSM" in name for name in blocked)
    assert any("off-site" in name for name in blocked)
    assert any("legacy" in name for name in blocked)


def test_ready_needs_every_owner_confirmation_and_says_they_were_not_measured() -> None:
    checks = run_checks(GOOD, compose=COMPOSE, confirmed=set(OWNER_ITEMS))
    # Production infrastructure access stays an owner blocker: the preflight never deploys.
    assert [c.name for c in checks if c.critical and c.outcome != PASS] == [
        "production infrastructure (hosts, network, deployment access)"]
    assert verdict(checks) == "NOT_READY"
    confirmed = [c for c in checks if c.name.startswith("owner confirmed")]
    assert len(confirmed) == len(OWNER_ITEMS)
    assert all(c.note == "confirmed by the operator, not measured" for c in confirmed)


@pytest.mark.parametrize("change,failing", [
    ({"IDENTITY_ENVIRONMENT": "development"}, "IDENTITY_ENVIRONMENT is set and production-like"),
    ({"GATEWAY_ENVIRONMENT": "development"}, "GATEWAY_ENVIRONMENT is production-like"),
    ({"RECOVERY_ENVIRONMENT": ""}, "RECOVERY_ENVIRONMENT is set and production-like"),
    ({"FRAUD_INTERNAL_SERVICE_TOKEN": "local-dev-fraud-service-token-not-for-production"},
     "FRAUD_INTERNAL_SERVICE_TOKEN set, at least 32 characters, not a placeholder"),
    ({"IDENTITY_AUTH_JWT_SECRET": ""}, "auth settings load (JWT secret, issuer, audience)"),
    ({"MONGO_APP_PASSWORD": "change-me-app"}, "MONGO_APP_PASSWORD set, at least 20 characters, not a placeholder"),
    ({"IDENTITY_MFA_FACTOR_KEY_BASE64": "c2hvcnQ="}, "IDENTITY_MFA_FACTOR_KEY_BASE64 is 32 bytes of base64"),
    ({"IDENTITY_STEP_UP_SECRET": ""}, "step-up settings load (step-up secret, MFA factor key)"),
    ({"IDENTITY_LOGIN_THROTTLE_ENABLED": "false"}, "account-based login throttle enabled"),
    ({"GATEWAY_LOGIN_SPRAY_GUARD_ENABLED": "false"}, "gateway password-spraying guard enabled"),
    ({"GATEWAY_RATE_LIMIT_STORE": "memory"}, "gateway rate limits shared by all replicas (GATEWAY_RATE_LIMIT_STORE=redis)"),
    ({"GATEWAY_REDIS_URL": ""}, "gateway rate limits shared by all replicas (GATEWAY_RATE_LIMIT_STORE=redis)"),
    ({"GATEWAY_REDIS_URL": "redis://redis:6379/0"}, "GATEWAY_REDIS_URL authenticates with REDIS_PASSWORD"),
    ({"REDIS_PASSWORD": "short"}, "REDIS_PASSWORD set, at least 20 characters, not a placeholder"),
    ({"GATEWAY_LOGIN_SPRAY_KEY_BASE64": ""}, "GATEWAY_LOGIN_SPRAY_KEY_BASE64 is 32 bytes of base64"),
    ({"IDENTITY_WEBAUTHN_ORIGIN": "http://ssi.example.org"}, "WebAuthn origin uses HTTPS"),
    ({"IDENTITY_OID4VCI_CREDENTIAL_ISSUER": ""}, "OID4VCI Credential Issuer Identifier settings load"),
    ({"IDENTITY_OID4VCI_CREDENTIAL_ISSUER": "http://ssi.example.org"}, "OID4VCI Credential Issuer Identifier settings load"),
    ({"IDENTITY_OID4VCI_CREDENTIAL_ISSUER": "https://localhost:8001"}, "OID4VCI Credential Issuer Identifier settings load"),
    ({"IDENTITY_OID4VCI_CREDENTIAL_ISSUER": "https://ssi.replace-with-public-domain.invalid"},
     "OID4VCI Credential Issuer Identifier uses HTTPS with the public domain"),
    ({"IDENTITY_WEBAUTHN_RP_ID": "other.example.net"}, "WebAuthn RP ID is the origin's host or a parent of it"),
    ({"CORS_ORIGINS": ""}, "CORS_ORIGINS set and all HTTPS"),
    ({"CORS_ORIGINS": "https://ssi.example.org,http://localhost:3000"}, "CORS_ORIGINS set and all HTTPS"),
    ({"GATEWAY_SESSION_COOKIE_SECURE": "false"},
     "session cookie stays Secure (__Host- prefix, HttpOnly, SameSite=Strict)"),
    ({"IDENTITY_STATUS_LIST_PUBLIC_BASE_URL": "http://localhost:8001/api/v1/status-lists"},
     "status-list public URL uses HTTPS"),
    ({"IDENTITY_SMTP_SECURITY": "none"}, "e-mail settings load (provider, TLS)"),
    ({"IDENTITY_EMAIL_PROVIDER": "file"}, "e-mail settings load (provider, TLS)"),
    ({"IDENTITY_KMS_ENABLED_PROVIDERS": "development,remote-kms"},
     "key management settings load (development provider refused in production)"),
    ({"IDENTITY_ISSUER_KEY_PROVIDER": "local-development"},
     "issuer signing trust settings load (issuer keys in the remote KMS)"),
    ({"OID4VP_REQUEST_SIGNING_KEY": ""}, "OID4VP request-object signing key loads"),
    ({"IDENTITY_REVOCATION_LEDGER_URI": ""}, "revocation ledger settings load (own principal, MAC key, anchor)"),
    ({"IDENTITY_MONGO_URI": "mongodb://db.internal:27017/secure_identity"},
     "IDENTITY_MONGO_URI authenticates with a non-default password"),
    ({"IDENTITY_PLATFORM_BACKUP_ENABLED": "false"}, "encrypted platform backup enabled"),
    ({"IDENTITY_PLATFORM_BACKUP_INTERVAL_SECONDS": "0"}, "automatic backup interval set"),
    ({"IDENTITY_AUDIT_OUTBOX_ENABLED": "false"}, "audit outbox enabled"),
    ({"IDENTITY_AUTH_FIXTURE_USERS_ENABLED": "true"}, "fixture users disabled in the file"),
])
def test_unsafe_production_settings_fail(change, failing) -> None:
    result = outcomes({**GOOD, **change}, compose=COMPOSE, confirmed=set(OWNER_ITEMS))
    assert result[failing] == FAIL
    assert verdict(run_checks({**GOOD, **change}, compose=COMPOSE)) == "FAIL"


def test_unset_database_uris_fall_back_to_the_compose_default_password_and_fail() -> None:
    values = {k: v for k, v in GOOD.items() if k not in {"RECOVERY_MONGO_URI", "MONGO_RECOVERY_PASSWORD"}}
    assert outcomes(values)["RECOVERY_MONGO_URI authenticates with a non-default password"] == FAIL


def test_a_secret_reused_for_another_purpose_fails_but_the_shared_step_up_pair_does_not() -> None:
    reused = outcomes({**GOOD, "FRAUD_INTERNAL_SERVICE_TOKEN": GOOD["IDENTITY_AUTH_JWT_SECRET"]})
    assert reused["no secret value is reused for another purpose"] == FAIL
    shared = outcomes({**GOOD, "RECOVERY_STEP_UP_SECRET": GOOD["IDENTITY_STEP_UP_SECRET"]})
    assert shared["no secret value is reused for another purpose"] == PASS


def test_missing_email_provider_is_an_owner_blocker_and_reset_without_it_fails() -> None:
    no_email = {k: v for k, v in GOOD.items() if not k.startswith(("IDENTITY_EMAIL", "IDENTITY_SMTP"))}
    result = outcomes({**no_email, "IDENTITY_PASSWORD_RESET_ENABLED": "false"})
    assert result["e-mail provider configured"] == BLOCKED
    assert outcomes(no_email)["password reset has a working e-mail provider"] == FAIL


def test_organization_authorization_is_enforced_in_production_whatever_the_flag_says() -> None:
    result = outcomes({**GOOD, "IDENTITY_ORGANIZATION_AUTHORIZATION_ENFORCED": "false"})
    assert result["issuer and verifier operations authorized through ACTIVE organizations"] == PASS
    assert result["IDENTITY_ORGANIZATION_AUTHORIZATION_ENFORCED=false is ignored in production"] == WARNING
    assert result["legacy issuer/verifier accounts were reviewed and mapped to organizations"] == BLOCKED


def test_docker_checks_need_the_compose_file_and_catch_unsafe_containers() -> None:
    assert outcomes(GOOD)["container configuration"] == NOT_VERIFIABLE
    unsafe = {"services": {
        "identity-service": {"image": "identity:latest", "user": "root",
                             "ports": [{"host_ip": "0.0.0.0", "target": 8000, "published": "8001"}],
                             "volumes": [{"type": "bind", "source": "/var/run/docker.sock", "target": "/s"}]},
    }}
    result = outcomes(GOOD, compose=unsafe)
    assert result["identity-service: Docker socket not mounted"] == FAIL
    assert result["identity-service: no port published to other hosts"] == FAIL
    assert result["identity-service: runs as root"] == FAIL
    assert result["identity-service: image pinned by digest"] == WARNING
    assert result["identity-service: memory limit set"] == WARNING
    loopback = {"services": {"mongodb": {"ports": [{"host_ip": "127.0.0.1", "target": 27017, "published": "27017"}]}}}
    result = outcomes(GOOD, compose=loopback)
    assert result["mongodb: no port published to other hosts"] == PASS
    assert result["mongodb: no host port published at all"] == WARNING


def test_the_repository_example_file_is_never_ready() -> None:
    example = Path(__file__).resolve().parents[4] / ".env.example"
    if not example.exists():
        pytest.skip("repository root not mounted")
    checks = run_checks(read_env_file(example))
    assert verdict(checks) == "FAIL"


def test_output_never_contains_values_and_exit_codes_follow_the_verdict(tmp_path: Path, capsys) -> None:
    env = tmp_path / "production.env"
    env.write_text("\n".join(f"{key}={value}" for key, value in GOOD.items()), encoding="utf-8")
    compose = tmp_path / "compose.json"
    compose.write_text(json.dumps(COMPOSE), encoding="utf-8")
    assert read_env_file(env)["IDENTITY_ENVIRONMENT"] == "production"
    assert main(["--env-file", str(env), "--compose-json", str(compose)]) == 2
    assert main(["--env-file", str(env), "--json"]) == 2
    bad = tmp_path / "bad.env"
    bad.write_text(env.read_text(encoding="utf-8") + "\nIDENTITY_LOGIN_THROTTLE_ENABLED=false\n", encoding="utf-8")
    assert main(["--env-file", str(bad)]) == 1
    printed = capsys.readouterr().out
    secret_like = [v for k, v in GOOD.items()
                   if any(p in k for p in ("SECRET", "KEY", "TOKEN", "PASSWORD", "URI")) and not k.endswith("_ENV") and len(v) >= 12]
    assert len(secret_like) >= 20
    for value in secret_like:
        assert value not in printed
    assert '"verdict": "NOT_READY"' in printed


def _production_template() -> Path:
    template = Path(__file__).resolve().parents[4] / "infrastructure" / "production" / "production.env.example"
    if not template.exists():
        pytest.skip("repository root not mounted")
    return template


def test_the_production_template_names_every_setting_the_preflight_needs_and_is_refused_as_it_is() -> None:
    template = read_env_file(_production_template())
    missing = sorted(set(GOOD) - set(template))
    assert missing == []
    checks = run_checks(template)
    assert verdict(checks) == "FAIL"
    failed = {c.name for c in checks if c.outcome == FAIL}
    assert "IDENTITY_AUTH_JWT_SECRET set, at least 32 characters, not a placeholder" in failed
    assert "MONGO_APP_PASSWORD set, at least 20 characters, not a placeholder" in failed
    assert "WebAuthn origin uses HTTPS" in failed  # the .invalid template domain never counts as a real origin
    passed = {c.name for c in checks if c.outcome == PASS}
    assert "account-based login throttle enabled" in passed
    assert "development key provider is not enabled" in passed


def test_template_domains_never_count_as_https_origins() -> None:
    for origin in ("https://ssi.replace-with-public-domain.invalid", "https://replace.me.example.org"):
        result = outcomes({**GOOD, "IDENTITY_WEBAUTHN_ORIGIN": origin, "IDENTITY_WEB_ORIGIN": origin})
        assert result["WebAuthn origin uses HTTPS"] == FAIL
        assert result["web origin uses HTTPS"] == FAIL


def test_biometric_face_check_is_reported_off_by_default_and_gated_when_on() -> None:
    off = outcomes(GOOD)
    assert off["face check is off (BIOMETRIC_ENABLED is not true)"] == PASS
    on = outcomes({**GOOD, "BIOMETRIC_ENABLED": "true"})
    assert on["KVKK review / DPIA recorded (BIOMETRIC_DPIA_REFERENCE)"] == BLOCKED
    assert on["independent PAD evaluation recorded (BIOMETRIC_PAD_EVALUATION_REFERENCE)"] == BLOCKED
    assert on["BIOMETRIC_TEMPLATE_KEY is 32 bytes of base64"] == FAIL
    assert on["BIOMETRIC_RESULT_SECRET set, at least 32 characters, not a placeholder"] == FAIL
    assert on["MONGO_BIOMETRIC_PASSWORD set, at least 20 characters, not a placeholder"] == FAIL
    ready = outcomes({
        **GOOD, "BIOMETRIC_ENABLED": "true", "BIOMETRIC_DPIA_REFERENCE": "DPIA-2027-01",
        "BIOMETRIC_PAD_EVALUATION_REFERENCE": "PAD-LAB-REPORT-7", "BIOMETRIC_TEMPLATE_KEY": "QUFB" * 10 + "QUE=",
        "BIOMETRIC_RESULT_SECRET": "Res" + "q7" * 20, "MONGO_BIOMETRIC_PASSWORD": "Bio" + "w3" * 10,
    })
    assert all(v == PASS for k, v in ready.items() if "BIOMETRIC" in k or "biometric" in k or "DPIA" in k or "PAD" in k)
    assert outcomes({**GOOD, "BIOMETRIC_ENABLED": "true", "BIOMETRIC_STEP_UP_REQUIRED": "false"})[
        "biometric enrollment requires step-up"] == FAIL
