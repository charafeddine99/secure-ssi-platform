# Deployment and rollback runbook (prepared, not executed)

Nobody has deployed this platform to production. This runbook is the order of work for the owner once a real
domain, certificate, secret manager, KMS/HSM, e-mail provider and off-site backup exist. Every step that needs
one of those is marked **owner**. Commands run from the repository root unless stated otherwise.

## 0. What must exist first (owner)

| Item | Why | Checked by |
|---|---|---|
| Public domain and TLS certificate, terminated by a reverse proxy in front of the gateway | Every public URL (web origin, OID4VCI issuer identifier, status lists, OID4VP response URI, WebAuthn origin) is HTTPS on this domain | preflight `HTTPS/TLS`, `--confirm tls-certificate` |
| Secret manager | Secrets never live in the repository or on a developer machine | `--confirm secret-manager` |
| Remote KMS/HSM holding the issuer, status-list, request-object and backup keys | Private signing keys never enter the containers | preflight `KMS/HSM`, `--confirm kms-reachable` |
| SMTP provider with a verified sender | E-mail verification, password reset, security notices | preflight `Email`, `--confirm smtp-sender-verified` |
| Off-site encrypted backup target with separate credentials, and MongoDB point-in-time recovery | A lost machine must not mean lost data | `--confirm offsite-backup`, `--confirm point-in-time-recovery` |
| Reviewed legacy account migration | Issuer/verifier access comes from organizations | `--confirm legacy-migration` (see `app.tools.organization_migration_apply`) |

## 1. Prepare the configuration

1. Copy `production.env.example` to a private location **outside** the repository. Fill every value from the
   secret manager; generate each key separately (`openssl rand -base64 32`); never reuse a value.
2. Set the public addresses, all HTTPS on the owner's domain:
   `IDENTITY_WEB_ORIGIN`, `CORS_ORIGINS`, `FRAUD_CORS_ORIGINS` (exact origins, no wildcards),
   `IDENTITY_OID4VCI_CREDENTIAL_ISSUER` (the public issuer identifier), `IDENTITY_STATUS_LIST_PUBLIC_BASE_URL`,
   `IDENTITY_WEBAUTHN_ORIGIN` and `IDENTITY_WEBAUTHN_RP_ID` (the origin's host or a parent of it).
   Organization verifiers register their own exact redirect URIs in the workspace; trust review approves them.
3. Gateway behind the proxy: `GATEWAY_TRUSTED_PROXY_HOST` = the proxy's address only (forwarded headers from
   anyone else are ignored), `GATEWAY_HSTS_ENABLED=true`, `GATEWAY_SESSION_COOKIE_SECURE=true` (the session
   cookie is `__Host-`, `HttpOnly`, `SameSite=Strict`). The gateway already sends CSP, `X-Frame-Options: DENY`
   and HSTS; the proxy must not strip them.
4. Pin the MongoDB and Redis images by digest in a private overlay (`image: mongo:7@sha256:…`) after checking the
   digest from the vendor; the preflight warns until this is done.
5. Render and check:
   ```
   docker compose --env-file <filled file> -f docker-compose.yml \
     -f infrastructure/production/docker-compose.production.yml config --format json > <private dir>/compose.json
   cd services/identity-service
   python -m app.tools.production_preflight --env-file <filled file> --compose-json <private dir>/compose.json
   ```
   Go on only with verdict `READY`. Delete `compose.json` afterwards (it holds resolved secrets).

## 2. Deploy

1. Take a snapshot of every database and copy it off-site; note its id. (No snapshot, no deployment.)
2. Run the restore drill into a separate `restore_drill_*` database:
   `python -m app.tools.platform_restore_drill <backup-id>` (connection strings and the second administrator's
   approval come from the environment; see the tool's docstring). It exits 0 only when the backup restored,
   verified and the live source stayed unchanged. Record the time it took (RTO) and the age of the newest
   restorable point (RPO).
3. Record the current image tags/digests and the git commit that is running now (needed for rollback).
4. Start the new images with the production overlay. Watch the health checks of every service until healthy.
5. Smoke checks (read-only): sign-in page loads over HTTPS; `GET /api/v1/identity/audit/anchor` and
   `/audit/integrity` say `INTACT`; the issuer metadata at `/.well-known/openid-credential-issuer` names the
   public issuer identifier; one status list URL answers over HTTPS.
6. Publish an audit checkpoint: `python -m app.tools.audit_checkpoint publish --store <path outside the DB volume>`.

## 3. Roll back

Use when a smoke check fails or errors rise after a release.

1. Stop the new containers (do **not** remove volumes; never `down -v`).
2. Start the previous images recorded in step 2.3 with the same configuration.
3. Data written by the new release stays. Migrations in this repository are additive, so the previous release
   reads the data. If a release ever needs a destructive change, it must ship its own rollback tool and this
   step names it.
4. Only if data is damaged: restore the snapshot from step 2.1 on an isolated database first, compare, then
   decide with the owner. Restoring over production loses everything after the snapshot.
5. Verify the audit chain against the checkpoints: `python -m app.tools.audit_checkpoint verify --store …`.
   A `TRUNCATED` or `REWRITTEN` result after a restore is expected only for events after the snapshot; report it.

## 4. Key rotation

- **MFA factor key** (seals TOTP secrets): new key with a new `IDENTITY_MFA_FACTOR_KEY_ID`, old key to
  `IDENTITY_MFA_FACTOR_PREVIOUS_KEYS` (`id:base64`), restart, then
  `python -m app.tools.mfa_key_rotation status|rewrap|rollback` (dry-run unless `--write`; journal kept like a
  backup). Remove the previous key only when `status` shows no value under it; keep it in escrow while the
  journal exists. Records no configured key opens are reported and left; those users re-enrol via recovery.
- **Issuer and status-list keys** live in the KMS: rotate there and publish the new verification method in the
  DID document before switching (`docs/external-kms-key-lifecycle.md`). Old methods stay for verification of
  credentials already issued (historical verification keys).
- **JWT / step-up secrets**: replacing them signs everyone out; plan a window.

## 5. Backup and restore drills (periodic)

- Automatic encrypted backups (`IDENTITY_PLATFORM_BACKUP_*`, key in the KMS, retention at least 7 days), copied
  off-site with credentials the application does not hold (owner).
- Monthly: restore the newest backup to an isolated database and run the restore drill; record RPO/RTO.
- Corruption check: the drill refuses a backup whose authentication tag or manifest does not verify; keep that
  test in the drill.
- Never delete or move existing backup files as part of a drill.
