"""Production preflight: check a deployment's environment file before switching to production mode.

    python -m app.tools.production_preflight --env-file /path/to/production.env

It runs the identity service's own settings loaders against the file (the same code that runs at startup)
and adds plain checks for the gateway and recovery service variables. It prints only check names and
outcomes, never a value, so it is safe to run on a file that holds secrets. Exit code 1 when any check
FAILs; WARN marks a choice the owner should confirm.

It does not change anything, start anything or connect to anything.
"""

from __future__ import annotations

import argparse
import sys
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit

from app.config.email_settings import load_email_settings
from app.config.environment_policy import is_production_like
from app.config.password_reset_settings import load_password_reset_settings
from app.config.step_up_settings import load_step_up_settings
from app.infrastructure.auth.login_throttle import load_login_throttle_settings


@dataclass(frozen=True)
class Check:
    name: str
    outcome: str  # PASS, WARN or FAIL
    note: str = ""


def read_env_file(path: Path) -> dict[str, str]:
    values: dict[str, str] = {}
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        values[key.strip()] = value.strip().strip('"').strip("'")
    return values


def _loads(name: str, loader: Callable[[Mapping[str, str]], object], values: Mapping[str, str]) -> tuple[Check, object | None]:
    try:
        return Check(name, "PASS"), loader(values)
    except Exception as error:  # noqa: BLE001 - the loader's own message, never a value
        return Check(name, "FAIL", f"{type(error).__name__}: {error}"), None


def _https(origin: str) -> bool:
    parts = urlsplit(origin.strip())
    return parts.scheme == "https" and bool(parts.hostname)


def run_checks(values: Mapping[str, str]) -> list[Check]:
    checks: list[Check] = []
    add = checks.append
    identity_env = values.get("IDENTITY_ENVIRONMENT", "development")
    recovery_env = values.get("RECOVERY_ENVIRONMENT", "development")
    add(Check("IDENTITY_ENVIRONMENT is production-like", "PASS" if is_production_like(identity_env) else "FAIL",
              "development names keep every protection optional"))
    add(Check("RECOVERY_ENVIRONMENT is production-like", "PASS" if is_production_like(recovery_env) else "FAIL"))

    check, step_up = _loads("step-up settings load (secret, MFA factor key)", load_step_up_settings, values)
    add(check)
    if step_up is not None:
        for flag in ("required", "dual_control_required", "factor_binding_step_up_required"):
            add(Check(f"step-up: {flag}", "PASS" if getattr(step_up, flag) else "FAIL"))

    check, throttle = _loads("login throttle settings load", load_login_throttle_settings, values)
    add(check)
    if throttle is not None:
        add(Check("login throttle enabled", "PASS" if throttle.enabled else "WARN",
                  "never forced on; set IDENTITY_LOGIN_THROTTLE_ENABLED=true and review thresholds"))
        add(Check("login throttle store-failure mode", "PASS", throttle.store_failure_mode))

    check, email = _loads("e-mail settings load", load_email_settings, values)
    add(check)
    if email is not None:
        add(Check("e-mail provider configured", "PASS" if email.deliverable else "WARN",
                  "without it there are no security notices and no password reset"))
    check, reset = _loads("password reset settings load", load_password_reset_settings, values)
    add(check)
    if reset is not None and reset.enabled and email is not None and not email.deliverable:
        add(Check("password reset has a working e-mail provider", "FAIL"))

    for name in ("IDENTITY_AUTH_JWT_SECRET", "IDENTITY_RECOVERY_GRANT_SECRET", "RECOVERY_STEP_UP_SECRET",
                 "FRAUD_INTERNAL_SERVICE_TOKEN", "SECURITY_EVENT_PSEUDONYM_KEY"):
        value = values.get(name, "")
        ok = len(value) >= 32 and "not-for-production" not in value and "local-" not in value
        add(Check(f"{name} set, long and not a development value", "PASS" if ok else "FAIL"))

    webauthn = values.get("IDENTITY_WEBAUTHN_ORIGIN", "")
    add(Check("WebAuthn origin uses HTTPS", "PASS" if _https(webauthn) else ("FAIL" if webauthn else "WARN"),
              "" if webauthn else "not set: security keys are unavailable"))
    web_origin = values.get("IDENTITY_WEB_ORIGIN", "") or webauthn
    if web_origin:
        add(Check("web origin uses HTTPS", "PASS" if _https(web_origin) else "FAIL"))
    cors = [item.strip() for item in values.get("CORS_ORIGINS", "").split(",") if item.strip()]
    add(Check("CORS_ORIGINS set and all HTTPS", "PASS" if cors and all(_https(item) for item in cors) else "FAIL",
              "the gateway falls back to localhost origins when unset"))
    add(Check("GATEWAY_HSTS_ENABLED", "PASS" if values.get("GATEWAY_HSTS_ENABLED", "").lower() == "true" else "WARN",
              "turn on once HTTPS terminates in front of the gateway"))
    add(Check("session cookie stays Secure (__Host- prefix)",
              "FAIL" if values.get("GATEWAY_SESSION_COOKIE_SECURE", "true").lower() == "false" else "PASS"))
    add(Check("password-spraying guard enabled",
              "PASS" if values.get("GATEWAY_LOGIN_SPRAY_GUARD_ENABLED", "").lower() == "true" else "WARN"))
    mongo_uri = values.get("IDENTITY_MONGO_URI", "")
    add(Check("IDENTITY_MONGO_URI carries credentials", "PASS" if "@" in mongo_uri.split("//", 1)[-1] else "WARN",
              "an unauthenticated database is only safe on a private network"))
    add(Check("fixture users disabled",
              "PASS" if values.get("IDENTITY_AUTH_FIXTURE_USERS_ENABLED", "true").lower() == "false" else "FAIL"))
    return checks


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--env-file", required=True, type=Path)
    args = parser.parse_args(argv)
    checks = run_checks(read_env_file(args.env_file))
    width = max(len(check.name) for check in checks)
    for check in checks:
        note = f"  ({check.note})" if check.note and check.outcome != "PASS" else ""
        print(f"{check.outcome:4}  {check.name.ljust(width)}{note}")
    failed = sum(check.outcome == "FAIL" for check in checks)
    warned = sum(check.outcome == "WARN" for check in checks)
    print(f"\n{len(checks)} checks: {failed} FAIL, {warned} WARN")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
