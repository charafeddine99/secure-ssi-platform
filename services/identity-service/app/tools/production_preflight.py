"""Production preflight: decide whether a deployment's environment file is ready for production mode.

    python -m app.tools.production_preflight --env-file /path/production.env
        [--compose-json compose.json] [--confirm ITEM ...] [--json]

It runs the identity service's own settings loaders against the file (the same code that runs at startup) and
adds checks for the gateway, recovery, fraud and database variables. ``--compose-json`` takes the output of
``docker compose config --format json`` for the container checks. ``--confirm`` records an owner's statement
for something a file cannot prove (see OWNER_ITEMS); it is printed as such, never as a measured PASS.

Every check has a category, an outcome (PASS, FAIL, WARNING, BLOCKED_NEEDS_OWNER, NOT_VERIFIABLE) and says
whether it is critical. The verdict is READY only when every critical check is PASS and nothing FAILs;
NOT_READY when a critical check is blocked or not verifiable; FAIL when any check FAILs. Exit code 0, 2, 1.

It prints only check names, outcomes and fixed notes, never a value from the file, so it is safe to run on a
file that holds secrets. It does not change, start or connect to anything, and it does not deploy.
"""

from __future__ import annotations

import argparse
import base64
import binascii
import json
import sys
from collections.abc import Callable, Mapping
from dataclasses import asdict, dataclass
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlsplit

from app.application.services.platform_backup_service import load_platform_backup_settings
from app.config.audit_outbox_settings import load_audit_outbox_settings
from app.config.auth_settings import load_auth_settings
from app.config.email_settings import load_email_settings
from app.config.environment_policy import is_production_like
from app.config.key_management_settings import load_key_management_settings
from app.config.mongo_settings import load_mongo_settings
from app.config.oid4vci_issuer_settings import load_oid4vci_issuer_settings
from app.config.organization_authorization_settings import organization_authorization_enforced
from app.config.password_reset_settings import load_password_reset_settings
from app.config.public_origin_settings import load_public_origin_settings
from app.config.request_object_settings import load_request_object_signer
from app.config.revocation_ledger_settings import load_revocation_ledger_settings
from app.config.signing_trust_settings import load_signing_trust_settings
from app.config.step_up_settings import load_step_up_settings
from app.infrastructure.auth.login_throttle import load_login_throttle_settings

PASS, FAIL, WARNING, BLOCKED, NOT_VERIFIABLE = "PASS", "FAIL", "WARNING", "BLOCKED_NEEDS_OWNER", "NOT_VERIFIABLE"
CATEGORIES = (
    "Environment", "Secrets", "Authentication", "MFA", "Throttling", "Organization authorization", "HTTPS/TLS",
    "Email", "KMS/HSM", "MongoDB", "Backup/Restore", "Audit", "Docker", "Biometric (face check for recovery)",
    "Deployment configuration",
)

# Things only the owner can establish. ``--confirm <item>`` records the owner's statement.
OWNER_ITEMS = {
    "secret-manager": ("Secrets", "secrets are delivered from a secret manager, separate from development"),
    "kms-reachable": ("KMS/HSM", "the remote KMS/HSM is provisioned, reachable and holds the referenced keys"),
    "tls-certificate": ("HTTPS/TLS", "a public HTTPS domain and certificate terminate in front of the gateway"),
    "smtp-sender-verified": ("Email", "the sender domain is verified (SPF, DKIM, DMARC) at the SMTP provider"),
    "offsite-backup": ("Backup/Restore", "backups are copied off-site with separate access control"),
    "point-in-time-recovery": ("Backup/Restore", "MongoDB point-in-time recovery is available"),
    "restore-drill": ("Backup/Restore", "a restore was verified on an isolated database for this release"),
    "legacy-migration": ("Organization authorization",
                         "legacy issuer/verifier accounts were reviewed and mapped to organizations"),
}

SECRET_NAMES = (
    "IDENTITY_AUTH_JWT_SECRET", "IDENTITY_RECOVERY_GRANT_SECRET", "IDENTITY_STEP_UP_SECRET",
    "RECOVERY_STEP_UP_SECRET", "FRAUD_INTERNAL_SERVICE_TOKEN", "SECURITY_EVENT_PSEUDONYM_KEY",
    "IDENTITY_EMAIL_CODE_SECRET", "IDENTITY_SIGNUP_CHALLENGE_SECRET",
)
DATABASE_PASSWORDS = (
    "MONGO_INITDB_ROOT_PASSWORD", "MONGO_APP_PASSWORD", "MONGO_RECOVERY_PASSWORD", "MONGO_INTEL_PASSWORD",
    "MONGO_LEDGER_PASSWORD", "MONGO_BACKUP_READER_PASSWORD", "REDIS_PASSWORD",
)
KEYS_32_BYTES = (
    "IDENTITY_MFA_FACTOR_KEY_BASE64", "IDENTITY_REVOCATION_LEDGER_MAC_KEY_BASE64", "RECOVERY_SHARE_ENVELOPE_KEY_BASE64",
    "GATEWAY_LOGIN_SPRAY_KEY_BASE64",
)
# Pairs the deployment shares on purpose (docker-compose falls back from one to the other).
SHARED_ON_PURPOSE = {frozenset({"IDENTITY_STEP_UP_SECRET", "RECOVERY_STEP_UP_SECRET"})}
PLACEHOLDER_MARKERS = ("not-for-production", "local-dev", "change-me", "changeme", "placeholder", "example",
                       "replace-me", "<replace", "dev-only", "development")
# docker-compose's own defaults, used when the env file leaves a database URI empty.
COMPOSE_DATABASE_URIS = {
    "IDENTITY_MONGO_URI": ("MONGO_APP_PASSWORD", "change-me-app", "identity_app", "secure_identity"),
    "RECOVERY_MONGO_URI": ("MONGO_RECOVERY_PASSWORD", "change-me-recovery", "recovery_app", "secure_recovery"),
    "FRAUD_INTEL_MONGO_URI": ("MONGO_INTEL_PASSWORD", "change-me-intel", "intel_app", "secure_security_intel"),
}


@dataclass(frozen=True)
class Check:
    category: str
    name: str
    outcome: str
    critical: bool = True
    note: str = ""


def read_env_file(path: Path) -> dict[str, str]:
    values: dict[str, str] = {}
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        values[key.removeprefix("export ").strip()] = value.strip().strip('"').strip("'")
    return values


def _https(url: str) -> bool:
    """An https URL with a real host name; template hosts (*.invalid, "replace") never count."""
    parts = urlsplit(url.strip())
    host = (parts.hostname or "").casefold()
    return parts.scheme == "https" and bool(host) and not host.endswith(".invalid") and "replace" not in host


def _flag(values: Mapping[str, str], name: str, default: str = "false") -> bool:
    return values.get(name, default).strip().casefold() == "true"


def _placeholder(value: str) -> bool:
    lowered = value.casefold()
    return any(marker in lowered for marker in PLACEHOLDER_MARKERS)


def _effective_database_uri(values: Mapping[str, str], name: str) -> str:
    explicit = values.get(name, "").strip()
    if explicit:
        return explicit
    password_name, default, user, database = COMPOSE_DATABASE_URIS[name]
    password = values.get(password_name, "") or default
    return f"mongodb://{user}:{password}@mongodb:27017/{database}?authSource={database}"


class Preflight:
    def __init__(self, values: Mapping[str, str], confirmed: set[str]) -> None:
        self.values = values
        self.confirmed = confirmed
        self.checks: list[Check] = []

    def add(self, category: str, name: str, outcome: str, *, critical: bool = True, note: str = "") -> None:
        self.checks.append(Check(category, name, outcome, critical, note))

    def ok(self, category: str, name: str, condition: bool, *, otherwise: str = FAIL, critical: bool = True,
           note: str = "") -> None:
        self.add(category, name, PASS if condition else otherwise, critical=critical, note="" if condition else note)

    def load(self, category: str, name: str, loader: Callable[[Mapping[str, str]], object]) -> object | None:
        try:
            result = loader(self.values)
        except Exception as error:  # noqa: BLE001 - the loader's own message, never a value
            self.add(category, name, FAIL, note=f"{type(error).__name__}: {error}")
            return None
        self.add(category, name, PASS)
        return result

    def owner(self, item: str, *, blocked: bool = True) -> None:
        category, statement = OWNER_ITEMS[item]
        if item in self.confirmed:
            self.add(category, f"owner confirmed: {statement}", PASS, note="confirmed by the operator, not measured")
        else:
            self.add(category, statement, BLOCKED if blocked else NOT_VERIFIABLE,
                     note=f"owner step; record it with --confirm {item}")

    # ------------------------------------------------------------------ categories
    def environment(self) -> None:
        cat = "Environment"
        for name in ("IDENTITY_ENVIRONMENT", "RECOVERY_ENVIRONMENT"):
            value = self.values.get(name, "")
            self.ok(cat, f"{name} is set and production-like", bool(value) and is_production_like(value),
                    note="unset means development: every protection becomes optional")
        gateway = self.values.get("GATEWAY_ENVIRONMENT", "")
        self.ok(cat, "GATEWAY_ENVIRONMENT is production-like", bool(gateway) and is_production_like(gateway),
                note="a production-like gateway refuses an unauthenticated Redis")

    def secrets(self) -> None:
        cat = "Secrets"
        present: dict[str, str] = {}
        for name in SECRET_NAMES:
            value = self.values.get(name, "")
            if name == "RECOVERY_STEP_UP_SECRET" and not value:
                self.add(cat, f"{name} (falls back to IDENTITY_STEP_UP_SECRET)", PASS, critical=False)
                continue
            self.ok(cat, f"{name} set, at least 32 characters, not a placeholder",
                    len(value) >= 32 and not _placeholder(value), note="missing, short or a development value")
            if value:
                present[name] = value
        for name in DATABASE_PASSWORDS:
            value = self.values.get(name, "")
            self.ok(cat, f"{name} set, at least 20 characters, not a placeholder",
                    len(value) >= 20 and not _placeholder(value), note="docker-compose falls back to a known default")
            if value:
                present[name] = value
        for name in KEYS_32_BYTES:
            raw = self.values.get(name, "").strip()
            try:
                size = len(base64.b64decode(raw, validate=True)) if raw else 0
            except (binascii.Error, ValueError):
                size = -1
            self.ok(cat, f"{name} is 32 bytes of base64", size >= 32, note="missing or not 32 bytes")
            if raw:
                present[name] = raw
        names = sorted(present)
        reused = [
            (a, b) for i, a in enumerate(names) for b in names[i + 1:]
            if present[a] == present[b] and frozenset({a, b}) not in SHARED_ON_PURPOSE
        ]
        self.ok(cat, "no secret value is reused for another purpose", not reused,
                note="reused: " + ", ".join(f"{a}={b}" for a, b in reused))
        self.owner("secret-manager")

    def authentication(self) -> None:
        cat = "Authentication"
        auth = self.load(cat, "auth settings load (JWT secret, issuer, audience)", load_auth_settings)
        if auth is not None:
            self.ok(cat, "synthetic fixture users disabled", not auth.local_fixture_users_enabled)
            self.ok(cat, "accounts come from the MongoDB user provider", auth.user_provider == "mongodb",
                    note="set IDENTITY_AUTH_USER_PROVIDER=mongodb")
            self.ok(cat, "access tokens live at most 15 minutes", auth.access_token_lifetime_seconds <= 900,
                    otherwise=WARNING, critical=False)
        self.ok(cat, "JWT issuer and audience are set explicitly",
                bool(self.values.get("IDENTITY_AUTH_JWT_ISSUER")) and bool(self.values.get("IDENTITY_AUTH_JWT_AUDIENCE")),
                otherwise=WARNING, critical=False, note="the defaults are shared by every deployment")
        self.load(cat, "public origin settings load", load_public_origin_settings)
        email = self._email()
        reset = self.load(cat, "password reset settings load", load_password_reset_settings)
        if reset is not None and getattr(reset, "enabled", False):
            self.ok(cat, "password reset has a working e-mail provider", email is not None and email.deliverable)

    def mfa(self) -> None:
        cat = "MFA"
        step_up = self.load(cat, "step-up settings load (step-up secret, MFA factor key)", load_step_up_settings)
        if step_up is not None:
            for flag in ("required", "dual_control_required", "factor_binding_step_up_required"):
                self.ok(cat, f"step-up: {flag}", bool(getattr(step_up, flag)))
        origin = self.values.get("IDENTITY_WEBAUTHN_ORIGIN", "")
        rp_id = self.values.get("IDENTITY_WEBAUTHN_RP_ID", "")
        self.ok(cat, "WebAuthn origin uses HTTPS", _https(origin), otherwise=FAIL if origin else BLOCKED,
                note="needs the public domain" if not origin else "")
        host = urlsplit(origin).hostname or ""
        self.ok(cat, "WebAuthn RP ID is the origin's host or a parent of it",
                bool(rp_id) and (host == rp_id or host.endswith("." + rp_id)),
                otherwise=FAIL if origin and rp_id else BLOCKED, note="passkeys break if the RP ID changes later")
        self.add(cat, "physical FIDO2 security key tested end to end", BLOCKED, critical=False,
                 note="needs a hardware key; virtual authenticators only so far")

    def throttling(self) -> None:
        cat = "Throttling"
        throttle = self.load(cat, "login throttle settings load", load_login_throttle_settings)
        note = "production-like environments turn it on; IDENTITY_LOGIN_THROTTLE_ENABLED=false stops the service"
        if throttle is not None:
            self.ok(cat, "account-based login throttle enabled", throttle.enabled, note=note)
            self.add(cat, f"throttle store failure mode: {throttle.store_failure_mode}", PASS, critical=False)
        else:
            self.add(cat, "account-based login throttle enabled", FAIL, note=note)
        self.ok(cat, "gateway password-spraying guard enabled", _flag(self.values, "GATEWAY_LOGIN_SPRAY_GUARD_ENABLED"),
                note="set GATEWAY_LOGIN_SPRAY_GUARD_ENABLED=true")
        # COND-A: per-replica memory counts let N gateway replicas allow N times every limit.
        redis_url = self.values.get("GATEWAY_REDIS_URL", "").strip()
        self.ok(cat, "gateway rate limits shared by all replicas (GATEWAY_RATE_LIMIT_STORE=redis)",
                self.values.get("GATEWAY_RATE_LIMIT_STORE", "memory").strip().casefold() == "redis"
                and redis_url.startswith(("redis://", "rediss://")) and not _placeholder(redis_url),
                note="set GATEWAY_RATE_LIMIT_STORE=redis and GATEWAY_REDIS_URL")
        try:
            url_password = unquote(urlsplit(redis_url).password or "")
        except ValueError:
            url_password = ""
        password = self.values.get("REDIS_PASSWORD", "")
        self.ok(cat, "GATEWAY_REDIS_URL authenticates with REDIS_PASSWORD",
                bool(password) and url_password == password, note="Redis must require the password the gateway uses")

    def organization_authorization(self) -> None:
        cat = "Organization authorization"
        self.ok(cat, "issuer and verifier operations authorized through ACTIVE organizations",
                organization_authorization_enforced(self.values),
                note="enforcement follows IDENTITY_ENVIRONMENT; production-like always enforces")
        if self.values.get("IDENTITY_ORGANIZATION_AUTHORIZATION_ENFORCED", "").strip().casefold() == "false":
            self.add(cat, "IDENTITY_ORGANIZATION_AUTHORIZATION_ENFORCED=false is ignored in production", WARNING,
                     critical=False, note="remove it to avoid confusion")
        self.owner("legacy-migration")

    def https(self) -> None:
        cat = "HTTPS/TLS"
        web_origin = self.values.get("IDENTITY_WEB_ORIGIN", "") or self.values.get("IDENTITY_WEBAUTHN_ORIGIN", "")
        self.ok(cat, "web origin uses HTTPS", _https(web_origin), otherwise=FAIL if web_origin else BLOCKED)
        cors = [item.strip() for item in self.values.get("CORS_ORIGINS", "").split(",") if item.strip()]
        self.ok(cat, "CORS_ORIGINS set and all HTTPS", bool(cors) and all(_https(item) for item in cors),
                note="the gateway falls back to localhost origins when unset")
        fraud_cors = [item.strip() for item in self.values.get("FRAUD_CORS_ORIGINS", "").split(",") if item.strip()]
        self.ok(cat, "FRAUD_CORS_ORIGINS set and all HTTPS", bool(fraud_cors) and all(_https(i) for i in fraud_cors),
                note="docker-compose falls back to localhost origins")
        issuer = self.load(cat, "OID4VCI Credential Issuer Identifier settings load", load_oid4vci_issuer_settings)
        self.ok(cat, "OID4VCI Credential Issuer Identifier uses HTTPS with the public domain",
                issuer is not None and _https(issuer.credential_issuer),
                note="wallets bind every key proof (aud / domain) to this identifier")
        status_url = self.values.get("IDENTITY_STATUS_LIST_PUBLIC_BASE_URL", "")
        self.ok(cat, "status-list public URL uses HTTPS", _https(status_url),
                note="verifiers fetch revocation status from this URL")
        self.ok(cat, "HSTS enabled at the gateway", _flag(self.values, "GATEWAY_HSTS_ENABLED"),
                note="turn on once HTTPS terminates in front of the gateway")
        self.ok(cat, "session cookie stays Secure (__Host- prefix, HttpOnly, SameSite=Strict)",
                self.values.get("GATEWAY_SESSION_COOKIE_SECURE", "true").strip().casefold() != "false")
        self.ok(cat, "trusted reverse proxy declared (GATEWAY_TRUSTED_PROXY_HOST)",
                bool(self.values.get("GATEWAY_TRUSTED_PROXY_HOST", "").strip()), otherwise=WARNING, critical=False,
                note="without it forwarded client addresses are ignored and rate limits see the proxy")
        self.owner("tls-certificate")

    def _email(self):
        if not hasattr(self, "_email_settings"):
            try:
                self._email_settings = load_email_settings(self.values)
            except Exception:  # noqa: BLE001 - reported by email()
                self._email_settings = None
        return self._email_settings

    def email(self) -> None:
        cat = "Email"
        email = self.load(cat, "e-mail settings load (provider, TLS)", load_email_settings)
        if email is None:
            return
        if not email.deliverable:
            self.add(cat, "e-mail provider configured", BLOCKED,
                     note="no security notices and no password reset without it; needs SMTP credentials")
            return
        self.add(cat, "e-mail provider configured", PASS)
        self.ok(cat, "SMTP uses STARTTLS or TLS", getattr(email, "smtp_security", "") in {"starttls", "tls", "ssl"})
        password = self.values.get("IDENTITY_SMTP_PASSWORD", "")
        if password:
            self.ok(cat, "SMTP password is not a placeholder", len(password) >= 12 and not _placeholder(password))
        self.owner("smtp-sender-verified")

    def kms(self) -> None:
        cat = "KMS/HSM"
        kms = self.load(cat, "key management settings load (development provider refused in production)",
                        load_key_management_settings)
        if kms is not None:
            self.ok(cat, "development key provider is not enabled", "development" not in kms.enabled_providers)
        self.load(cat, "issuer signing trust settings load (issuer keys in the remote KMS)", load_signing_trust_settings)
        self.load(cat, "revocation ledger settings load (own principal, MAC key, anchor)", load_revocation_ledger_settings)
        signer = self.load(cat, "OID4VP request-object signing key loads", load_request_object_signer)
        if signer is not None:
            self.add(cat, "OID4VP request-object key is one platform key from an environment secret", WARNING,
                     critical=False, note="not held in the KMS and not per organization; see the readiness report")
        self.owner("kms-reachable")

    def mongodb(self) -> None:
        cat = "MongoDB"
        mongo = self.load(cat, "identity MongoDB settings load", load_mongo_settings)
        if mongo is not None:
            self.ok(cat, "identity MongoDB persistence enabled", bool(getattr(mongo, "enabled", False)))
        for name in COMPOSE_DATABASE_URIS:
            uri = _effective_database_uri(self.values, name)
            parts = urlsplit(uri)
            password = unquote(parts.password or "")
            self.ok(cat, f"{name} authenticates with a non-default password",
                    bool(parts.username) and len(password) >= 20 and not _placeholder(password),
                    note="missing credentials or a docker-compose default password")
            query = {key.casefold(): value for key, value in parse_qs(parts.query).items()}
            tls = any(v[-1].casefold() == "true" for k, v in query.items() if k in {"tls", "ssl"})
            self.ok(cat, f"{name} requires TLS", tls or parts.scheme == "mongodb+srv", otherwise=WARNING,
                    critical=False, note="plain connections are only acceptable on an isolated private network")
        ledger = self.values.get("IDENTITY_REVOCATION_LEDGER_URI", "").strip()
        self.ok(cat, "revocation ledger uses its own database principal",
                bool(ledger) and urlsplit(ledger).username != urlsplit(_effective_database_uri(
                    self.values, "IDENTITY_MONGO_URI")).username, note="least privilege: separate ledger user")

    def backup(self) -> None:
        cat = "Backup/Restore"
        settings = self.load(cat, "platform backup settings load", load_platform_backup_settings)
        if settings is not None:
            self.ok(cat, "encrypted platform backup enabled", settings.enabled,
                    note=settings.disabled_reason or "set IDENTITY_PLATFORM_BACKUP_*")
            if settings.enabled:
                self.ok(cat, "backup key held in the KMS (not an environment key)", settings.kms_key_reference is not None,
                        otherwise=WARNING, critical=False, note="an environment key must be stored apart from backups")
                self.ok(cat, "automatic backup interval set", settings.interval_seconds > 0,
                        note="interval 0 means manual backups only")
                self.ok(cat, "retention at least 7 days", settings.retention_seconds >= 7 * 24 * 3600,
                        otherwise=WARNING, critical=False)
                self.ok(cat, "recovery database included in the backup", settings.recovery_uri is not None,
                        otherwise=WARNING, critical=False, note="set IDENTITY_PLATFORM_BACKUP_RECOVERY_URI")
        self.owner("offsite-backup")
        self.owner("point-in-time-recovery")
        self.owner("restore-drill")

    def audit(self) -> None:
        cat = "Audit"
        outbox = self.load(cat, "audit outbox settings load", load_audit_outbox_settings)
        if outbox is not None:
            self.ok(cat, "audit outbox enabled", bool(getattr(outbox, "enabled", False)),
                    note="security events would not leave the identity service")
        self.add(cat, "audit chain integrity (GET /api/v1/identity/audit/integrity) is INTACT", NOT_VERIFIABLE,
                 critical=False, note="a runtime check; run it after start-up")

    def docker(self, compose: Mapping | None) -> None:
        cat = "Docker"
        if compose is None:
            self.add(cat, "container configuration", NOT_VERIFIABLE,
                     note="pass --compose-json (docker compose config --format json)")
            return
        services: Mapping[str, Mapping] = compose.get("services", {})
        public = {"api-gateway", "web"}
        for name, service in sorted(services.items()):
            volumes = service.get("volumes", []) or []
            sources = [str(v.get("source", "")) if isinstance(v, Mapping) else str(v) for v in volumes]
            self.ok(cat, f"{name}: Docker socket not mounted", not any("docker.sock" in s for s in sources))
            ports = service.get("ports", []) or []
            exposed = [p for p in ports if (p.get("host_ip") if isinstance(p, Mapping) else None) not in {"127.0.0.1", "::1"}]
            if name in public:
                self.add(cat, f"{name}: published ports ({len(ports)})", PASS, critical=False)
            else:
                self.ok(cat, f"{name}: no port published to other hosts", not exposed,
                        note="internal services must only be reachable on the internal network")
                self.ok(cat, f"{name}: no host port published at all", not ports, otherwise=WARNING, critical=False,
                        note="loopback ports are convenient in development; drop them in production")
            image = str(service.get("image", ""))
            if image:
                self.ok(cat, f"{name}: image pinned by digest", "@sha256:" in image, otherwise=WARNING, critical=False,
                        note="a moving tag can change what is deployed")
            self.ok(cat, f"{name}: health check defined", bool(service.get("healthcheck")) and
                    not (service.get("healthcheck") or {}).get("disable", False), otherwise=WARNING, critical=False)
            self.ok(cat, f"{name}: restart policy set", bool(service.get("restart")), otherwise=WARNING, critical=False)
            limits = ((service.get("deploy") or {}).get("resources") or {}).get("limits") or {}
            self.ok(cat, f"{name}: memory limit set", bool(limits.get("memory") or service.get("mem_limit")),
                    otherwise=WARNING, critical=False, note="an unbounded container can starve the host")
            if name not in {"mongodb", "redis", "web"}:
                self.ok(cat, f"{name}: read-only root filesystem", bool(service.get("read_only")), otherwise=WARNING,
                        critical=False)
                self.ok(cat, f"{name}: all Linux capabilities dropped", "ALL" in (service.get("cap_drop") or []),
                        otherwise=WARNING, critical=False)
            user = str(service.get("user", ""))
            if user in {"0", "root", "0:0"}:
                self.add(cat, f"{name}: runs as root", FAIL)
        self.add(cat, "service images run as a non-root user (Dockerfile USER)", NOT_VERIFIABLE, critical=False,
                 note="python services set USER 10001; check the web and database images separately")

    def biometric(self) -> None:
        """WP-33 face check for recovery: special-category data, so its release gate is checked here too."""
        cat = "Biometric (face check for recovery)"
        if not _flag(self.values, "BIOMETRIC_ENABLED"):
            self.add(cat, "face check is off (BIOMETRIC_ENABLED is not true)", PASS, critical=False)
            return
        for name, what in (("BIOMETRIC_DPIA_REFERENCE", "KVKK review / DPIA"),
                           ("BIOMETRIC_PAD_EVALUATION_REFERENCE", "independent PAD evaluation")):
            value = self.values.get(name, "").strip()
            self.add(cat, f"{what} recorded ({name})", PASS if value and not _placeholder(value) else BLOCKED,
                     note="" if value else "owner/legal deliverable; the service refuses to start without it")
        raw = self.values.get("BIOMETRIC_TEMPLATE_KEY", "").strip()
        try:
            size = len(base64.b64decode(raw, validate=True)) if raw else 0
        except (binascii.Error, ValueError):
            size = -1
        self.ok(cat, "BIOMETRIC_TEMPLATE_KEY is 32 bytes of base64", size == 32, note="missing or not 32 bytes")
        secret = self.values.get("BIOMETRIC_RESULT_SECRET", "")
        self.ok(cat, "BIOMETRIC_RESULT_SECRET set, at least 32 characters, not a placeholder",
                len(secret) >= 32 and not _placeholder(secret), note="recovery cannot verify face results")
        password = self.values.get("MONGO_BIOMETRIC_PASSWORD", "")
        self.ok(cat, "MONGO_BIOMETRIC_PASSWORD set, at least 20 characters, not a placeholder",
                len(password) >= 20 and not _placeholder(password), note="docker-compose falls back to a known default")
        self.ok(cat, "biometric enrollment requires step-up",
                self.values.get("BIOMETRIC_STEP_UP_REQUIRED", "true").strip().casefold() != "false",
                note="BIOMETRIC_STEP_UP_REQUIRED=false")

    def deployment(self) -> None:
        cat = "Deployment configuration"
        self.ok(cat, "fixture users disabled in the file", self.values.get(
            "IDENTITY_AUTH_FIXTURE_USERS_ENABLED", "true").strip().casefold() == "false",
            note="set IDENTITY_AUTH_FIXTURE_USERS_ENABLED=false")
        self.ok(cat, "recovery service requires step-up", self.values.get("RECOVERY_STEP_UP_REQUIRED", "true")
                .strip().casefold() != "false", note="RECOVERY_STEP_UP_REQUIRED=false")
        self.add(cat, "production infrastructure (hosts, network, deployment access)", BLOCKED,
                 note="owner-provided; nothing here deploys")

    def run(self, compose: Mapping | None) -> list[Check]:
        self.environment()
        self.secrets()
        self.authentication()
        self.mfa()
        self.throttling()
        self.organization_authorization()
        self.https()
        self.email()
        self.kms()
        self.mongodb()
        self.backup()
        self.audit()
        self.docker(compose)
        self.biometric()
        self.deployment()
        return self.checks


def run_checks(values: Mapping[str, str], *, compose: Mapping | None = None,
               confirmed: set[str] | None = None) -> list[Check]:
    return Preflight(values, confirmed or set()).run(compose)


def verdict(checks: list[Check]) -> str:
    if any(check.outcome == FAIL for check in checks):
        return "FAIL"
    if any(check.critical and check.outcome != PASS for check in checks):
        return "NOT_READY"
    return "READY"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--env-file", required=True, type=Path)
    parser.add_argument("--compose-json", type=Path, help="output of: docker compose config --format json")
    parser.add_argument("--confirm", action="append", default=[], choices=sorted(OWNER_ITEMS),
                        help="record an owner's statement for an item a file cannot prove")
    parser.add_argument("--json", action="store_true", help="print the result as JSON")
    args = parser.parse_args(argv)
    compose = json.loads(args.compose_json.read_text(encoding="utf-8")) if args.compose_json else None
    checks = run_checks(read_env_file(args.env_file), compose=compose, confirmed=set(args.confirm))
    result = verdict(checks)
    counts = {outcome: sum(c.outcome == outcome for c in checks) for outcome in (PASS, FAIL, WARNING, BLOCKED,
                                                                                 NOT_VERIFIABLE)}
    if args.json:
        print(json.dumps({"verdict": result, "counts": counts, "checks": [asdict(c) for c in checks]}, indent=2))
    else:
        for category in CATEGORIES:
            rows = [c for c in checks if c.category == category]
            if not rows:
                continue
            print(f"\n[{category}]")
            for check in rows:
                note = f"  ({check.note})" if check.note else ""
                mark = "*" if check.critical else " "
                print(f"  {check.outcome:19} {mark} {check.name}{note}")
        print(f"\n{len(checks)} checks: " + ", ".join(f"{v} {k}" for k, v in counts.items()))
        print("* critical. Verdict: " + result + " (READY needs every critical check PASS and no FAIL)")
    return {"READY": 0, "FAIL": 1, "NOT_READY": 2}[result]


if __name__ == "__main__":
    sys.exit(main())
