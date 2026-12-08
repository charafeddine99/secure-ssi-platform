# Production preparation (not a deployment)

Nothing in this folder starts, changes or deploys anything. It describes what a production deployment needs and
lets the identity service's preflight check it.

| File | Purpose |
|---|---|
| `production.env.example` | Every setting production needs. Secrets and the domain are placeholders; fill a copy **outside** the repository from the owner's secret store. The preflight refuses the template as it is. |
| `RUNBOOK.md` | Order of work for deployment, rollback, key rotation and restore drills; owner steps marked. |
| `docker-compose.production.yml` | Overlay for the root `docker-compose.yml`: no host ports for internal services, memory limits, a web health check; `config` fails while a MongoDB or Redis password is unset. |

## Check a deployment before starting it

```
docker compose --env-file <filled file> -f docker-compose.yml \
  -f infrastructure/production/docker-compose.production.yml config --format json > compose.json
cd services/identity-service
python -m app.tools.production_preflight --env-file <filled file> --compose-json compose.json
```

The preflight prints only check names and outcomes, never a value. Verdict `READY` (exit 0) needs every critical
check to pass; `NOT_READY` (exit 2) lists owner steps still open; `FAIL` (exit 1) lists unsafe settings.
Owner-only facts (KMS/HSM reachability, TLS certificate, sender verification, off-site backup, point-in-time
recovery, restore drill, legacy account migration, secret manager) stay `BLOCKED_NEEDS_OWNER` until recorded
with `--confirm <item>`; they are shown as confirmed by the operator, not as measured.

`compose.json` contains resolved secrets: write it to a private temporary location and delete it afterwards.

## Database and Redis passwords

- The overlay makes `docker compose config` fail while `MONGO_INITDB_ROOT_PASSWORD`, `MONGO_APP_PASSWORD`,
  `MONGO_RECOVERY_PASSWORD`, `MONGO_INTEL_PASSWORD` or `REDIS_PASSWORD` is unset, so docker-compose's development
  defaults (`change-me-*`) never reach production. In a production-like environment identity-service and
  recovery-service also refuse to start with no MongoDB password or a default / placeholder one, and the gateway
  refuses a `GATEWAY_REDIS_URL` without a password.
- MongoDB creates its users only when the data directory is empty. Changing a password in the environment of an
  existing deployment does **not** change the stored user and does not touch any data (checked on a throwaway
  MongoDB 7: every document kept, the new environment password refused, the old one still valid). Rotate a
  password in place, then update the secret store and restart the service that uses it:

  ```
  docker compose exec mongodb mongosh -u <root user> -p --authenticationDatabase admin \
    --eval 'db.getSiblingDB("secure_identity").changeUserPassword("identity_app", passwordPrompt())'
  ```

  Never remove or recreate the `mongodb_data` volume to "reset" credentials.

## Audit checkpoints (P-04)

The audit chain shows edits, but not the removal of the newest events. Outside checkpoints close that gap:

```
python -m app.tools.audit_checkpoint publish --store /anchor/audit-checkpoints.jsonl   # on a schedule
python -m app.tools.audit_checkpoint verify  --store /anchor/audit-checkpoints.jsonl   # after every restore
```

Exit code 2 means truncated, rewritten, tampered checkpoints, a broken chain or an unreadable store: alert on
it; nothing is written then. Set `IDENTITY_AUDIT_CHECKPOINT_PATH` so `GET /api/v1/audit/anchor` reports the
same check. Keep the file outside the MongoDB volume and copy it off the host. A file is append-only by use,
not write-once: someone who controls both the database and that file can still hide a removal. A write-once
store (object lock or an outside timestamping service) is an owner step.


- Public HTTPS domain, certificate and the TLS-terminating reverse proxy (`GATEWAY_TRUSTED_PROXY_HOST`).
- A real KMS/HSM behind `IDENTITY_KMS_REMOTE_BASE_URL`; the development key provider is refused in production.
- SMTP provider and a verified sender domain.
- MongoDB TLS certificates, off-site backups and point-in-time recovery.
- A write-once store for audit checkpoints, and the schedule that publishes them.
- Image digests for `mongo` and `redis` (the web image runs nginx as an unprivileged user since F-04).
- Review of legacy issuer/verifier accounts before production mode enforces organization authorization.
