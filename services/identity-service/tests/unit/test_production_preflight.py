"""The production preflight reads an env file and never prints a value from it."""

from pathlib import Path

from app.tools.production_preflight import main, read_env_file, run_checks

GOOD = {
    "IDENTITY_ENVIRONMENT": "production",
    "RECOVERY_ENVIRONMENT": "production",
    "IDENTITY_STEP_UP_SECRET": "p" * 40,
    "IDENTITY_MFA_FACTOR_KEY_BASE64": "ZmZmZmZmZmZmZmZmZmZmZmZmZmZmZmZmZmZmZmZmZmY=",
    "IDENTITY_LOGIN_THROTTLE_ENABLED": "true",
    "IDENTITY_AUTH_JWT_SECRET": "j" * 40,
    "IDENTITY_RECOVERY_GRANT_SECRET": "g" * 40,
    "RECOVERY_STEP_UP_SECRET": "r" * 40,
    "FRAUD_INTERNAL_SERVICE_TOKEN": "f" * 40,
    "SECURITY_EVENT_PSEUDONYM_KEY": "k" * 40,
    "IDENTITY_WEBAUTHN_ORIGIN": "https://ssi.example.org",
    "IDENTITY_WEBAUTHN_RP_ID": "ssi.example.org",
    "CORS_ORIGINS": "https://ssi.example.org",
    "GATEWAY_HSTS_ENABLED": "true",
    "GATEWAY_LOGIN_SPRAY_GUARD_ENABLED": "true",
    "IDENTITY_MONGO_URI": "mongodb://svc:placeholder@mongodb:27017/secure_identity",
    "IDENTITY_AUTH_FIXTURE_USERS_ENABLED": "false",
}


def outcomes(values: dict[str, str]) -> dict[str, str]:
    return {check.name: check.outcome for check in run_checks(values)}


def test_a_complete_production_file_has_no_failures() -> None:
    result = outcomes(GOOD)
    assert "FAIL" not in result.values()
    assert result["step-up: factor_binding_step_up_required"] == "PASS"
    assert result["e-mail provider configured"] == "WARN"  # no provider: notices and reset are off


def test_development_mode_and_development_secrets_fail() -> None:
    result = outcomes({**GOOD, "IDENTITY_ENVIRONMENT": "development",
                       "FRAUD_INTERNAL_SERVICE_TOKEN": "local-dev-fraud-service-token-not-for-production"})
    assert result["IDENTITY_ENVIRONMENT is production-like"] == "FAIL"
    assert result["FRAUD_INTERNAL_SERVICE_TOKEN set, long and not a development value"] == "FAIL"


def test_missing_step_up_secret_fails_through_the_real_loader() -> None:
    values = {key: value for key, value in GOOD.items() if key != "IDENTITY_STEP_UP_SECRET"}
    assert outcomes(values)["step-up settings load (secret, MFA factor key)"] == "FAIL"


def test_output_never_contains_values(tmp_path: Path, capsys) -> None:
    env = tmp_path / "production.env"
    env.write_text("\n".join(f"{key}={value}" for key, value in GOOD.items()), encoding="utf-8")
    assert read_env_file(env)["IDENTITY_ENVIRONMENT"] == "production"
    assert main(["--env-file", str(env)]) == 0
    printed = capsys.readouterr().out
    secrets = [value for key, value in GOOD.items() if any(part in key for part in ("SECRET", "KEY", "TOKEN", "URI"))]
    assert len(secrets) >= 7
    for value in secrets:
        assert value not in printed
