# Production preparation (not a deployment)

Nothing in this folder starts, changes or deploys anything. It describes what a production deployment needs and
lets the identity service's preflight check it.

| File | Purpose |
|---|---|
| `production.env.example` | Every setting production needs. Secrets and the domain are placeholders; fill a copy **outside** the repository from the owner's secret store. The preflight refuses the template as it is. |
| `docker-compose.production.yml` | Overlay for the root `docker-compose.yml`: no host ports for internal services, memory limits, a web health check. |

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

## Still owner decisions

- Public HTTPS domain, certificate and the TLS-terminating reverse proxy (`GATEWAY_TRUSTED_PROXY_HOST`).
- A real KMS/HSM behind `IDENTITY_KMS_REMOTE_BASE_URL`; the development key provider is refused in production.
- SMTP provider and a verified sender domain.
- MongoDB TLS certificates, off-site backups and point-in-time recovery.
- Image digests for `mongo` and `redis`, and a non-root web image (nginx currently starts as root).
- Review of legacy issuer/verifier accounts before production mode enforces organization authorization.
